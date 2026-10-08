import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import PositiveInt

from stream_filter.asr.engine import AsrEvent
from stream_filter.asr.file_transcriber import FileTranscriber
from stream_filter.asr.whisper_live import WhisperLiveSession
from stream_filter.config import load_config
from stream_filter.decision.cascade_router import ACTION_INSTRUCTIONS, LEARNING_ACTION_INSTRUCTIONS
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.llm.summarizer import Summarizer
from stream_filter.pipeline import FilterPipeline
from stream_filter.server.auth import PairingMiddleware, connection_authorized
from stream_filter.server.events import create_event_router
from stream_filter.server.pairing import PairingManager, create_pairing_router
from stream_filter.state.topic_tracker import TopicTracker

STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def create_app(config: dict | None = None, *, enable_summary: bool = True) -> FastAPI:
    config = config or load_config()
    summarizer = Summarizer(config) if enable_summary else None
    engine = LayaEngine.from_config(config)
    engine.load()

    pipeline = FilterPipeline(config, engine, summarizer)
    asr = WhisperLiveSession(config["asr"])
    file_asr = FileTranscriber(config["asr"])
    file_tasks: set[asyncio.Task] = set()
    audio_lock = asyncio.Lock()
    media_path: Path | None = None
    media_files: dict[str, Path] = {}
    current_media_id: str | None = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pipeline.start()
        try:
            yield
        finally:
            tasks = list(file_tasks)
            for task in tasks:
                task.cancel()
            try:
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, BaseException) and not isinstance(
                        result, asyncio.CancelledError
                    ):
                        raise result
            finally:
                try:
                    await pipeline.stop()
                finally:
                    engine.unload()

    app = FastAPI(lifespan=lifespan, title="stream-filter")
    pairing_config = config.get("pairing", {})
    pairing = PairingManager(
        token_ttl_s=pairing_config.get("token_ttl_s", 300),
        session_ttl_s=pairing_config.get("session_ttl_s", 43200),
    )
    app.state.pairing = pairing
    app.state.pipeline = pipeline
    app.add_middleware(PairingMiddleware, manager=pairing)
    app.include_router(create_pairing_router(pairing, STATIC_DIR))
    app.include_router(create_event_router(pipeline.bus, pairing))

    async def forward_results(results):
        async for front in results:
            for event in asr.events(front):
                await pipeline.push_asr_event(event)

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.websocket("/ws/audio")
    async def ws_audio(ws: WebSocket):
        await ws.accept()
        if audio_lock.locked() or file_tasks:
            await ws.close(code=1008, reason="已有音频正在转写")
            return
        await audio_lock.acquire()
        processor = asr.new_processor()
        pump = None
        try:
            results = await processor.create_tasks()
            pump = asyncio.create_task(forward_results(results))
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    await processor.process_audio(None)
                    break
                if not connection_authorized(ws, pairing):
                    await ws.close(code=1008, reason="设备配对已失效")
                    await processor.process_audio(None)
                    break
                if "bytes" in message and message["bytes"]:
                    await processor.process_audio(message["bytes"])
                elif message.get("text") == "finish":
                    await processor.process_audio(None)
                    break
        except WebSocketDisconnect:
            await processor.process_audio(None)
        finally:
            try:
                if pump is not None:
                    await pump
            finally:
                try:
                    await processor.cleanup()
                finally:
                    audio_lock.release()

    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket):
        await ws.accept()
        queue = pipeline.bus.subscribe(ws.query_params.get("last_event_id"))

        async def send_events():
            while True:
                event = await queue.get()
                if not connection_authorized(ws, pairing):
                    await ws.close(code=1008, reason="设备配对已失效")
                    return
                await ws.send_text(json.dumps(event, ensure_ascii=False))

        async def wait_disconnect():
            while True:
                if (await ws.receive())["type"] == "websocket.disconnect":
                    return

        sender = asyncio.create_task(send_events())
        receiver = asyncio.create_task(wait_disconnect())
        try:
            done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                await task
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            receiver.cancel()
            await asyncio.gather(sender, receiver, return_exceptions=True)
            pipeline.bus.unsubscribe(queue)

    @app.post("/api/file")
    async def play_file(body: dict):
        nonlocal media_path, current_media_id
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="正在处理音频，请等待完成或停止当前转写")
        path = Path(body["path"])
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.exists():
            raise HTTPException(status_code=404, detail="音频文件不存在")
        media_path = path
        current_media_id = uuid.uuid4().hex
        media_id = current_media_id
        media_files[media_id] = path

        async def run():
            pipeline.bus.publish({"type": "file_started", "name": path.name, "media_id": media_id})
            async for segments, offset, processed, duration in file_asr.chunks(str(path)):
                for segment in segments:
                    await pipeline.push_asr_event(
                        AsrEvent(
                            kind="line",
                            text=segment["text"],
                            start=offset + segment["start"],
                            end=offset + segment["end"],
                            final_sentence=True,
                            media_id=media_id,
                        )
                    )
                await pipeline.finish_input()
                pipeline.bus.publish(
                    {
                        "type": "file_progress",
                        "name": path.name,
                        "processed": processed,
                        "duration": duration,
                        "stats": pipeline.session.stats(),
                    }
                )
            pipeline.bus.publish(
                {"type": "file_done", "name": path.name, "stats": pipeline.session.stats()}
            )

        task = asyncio.create_task(run())
        file_tasks.add(task)

        def completed(task):
            file_tasks.discard(task)
            if task.cancelled():
                pipeline.bus.publish({"type": "audio_stopped"})
            elif task.exception() is not None:
                pipeline.bus.publish({"type": "audio_error", "error": str(task.exception())})
                task.result()

        task.add_done_callback(completed)
        return {"started": True, "path": str(path)}

    @app.post("/api/audio/stop")
    async def stop_audio():
        tasks = list(file_tasks)
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                raise result
        return {"stopped": True}

    @app.get("/api/state")
    async def state():
        return pipeline.state()

    @app.get("/api/transcript")
    async def transcript():
        return {
            "session_id": pipeline.session.session_id,
            "sentences": pipeline.transcript(),
            "media_id": current_media_id,
            "name": media_path.name if media_path else None,
        }

    @app.get("/api/audio/media")
    async def media(media_id: str | None = None):
        path = media_files.get(media_id or current_media_id)
        if path is None:
            raise HTTPException(status_code=404, detail="尚未导入录音")
        return FileResponse(path)

    @app.get("/api/export")
    async def export():
        lines = ["# 转写与过滤记录", "", "## 保留原文", ""]
        for record in pipeline.session.segments:
            if record.decision.label != "filtered":
                action = " · 任务" if record.decision.action_item else ""
                lines.append(f"- [{record.seq}{action}] {record.text}")
        lines.extend(["", "## 完整转写", ""])
        for sentence in pipeline.transcript():
            start = sentence["start"]
            timestamp = f"{int(start // 60):02}:{start % 60:05.2f}" if start is not None else "直播"
            lines.append(f"- [{sentence['source_id']} · {timestamp}] {sentence['text']}")
        return Response(
            "\n".join(lines),
            media_type="text/markdown",
            headers={"Content-Disposition": 'attachment; filename="stream-filter.md"'},
        )

    @app.post("/api/profile")
    async def profile(body: dict):
        if file_tasks or audio_lock.locked():
            raise HTTPException(status_code=409, detail="请先停止音频，再修改阅读场景")
        profiles = {
            "learning": {
                "课程内容": "课程知识、概念定义、原理解释、例题、复习、学习要求和课堂讨论"
            },
            "meeting": config["session"].get("meeting_topics", config["session"]["topics"]),
        }
        if body.get("profile") not in profiles:
            raise HTTPException(status_code=422, detail="阅读场景无效")
        pipeline.tracker = TopicTracker(profiles[body["profile"]])
        pipeline.router.action_instructions = (
            LEARNING_ACTION_INSTRUCTIONS if body["profile"] == "learning" else ACTION_INSTRUCTIONS
        )
        pipeline.bus.publish({"type": "topics", "topics": pipeline.tracker.topics})
        pipeline.bus.publish({"type": "topic_switch", "to": pipeline.tracker.current})
        return pipeline.state()

    @app.get("/api/sessions/{session_id}/segments")
    async def sources(
        session_id: str,
        seq: Annotated[list[PositiveInt], Query(min_length=1, max_length=100)],
    ):
        records = pipeline.sources(session_id, seq)
        if records is None:
            raise HTTPException(status_code=404, detail="会话或来源编号不存在")
        return {"session_id": session_id, "segments": records}

    @app.post("/api/strength")
    async def set_strength(body: dict):
        event = pipeline.set_strength(int(body["strength"]))
        pipeline.bus.publish(event)
        return {"strength": event["strength"]}

    @app.post("/api/topics")
    async def add_topic(body: dict):
        event = pipeline.add_topic(body["name"], body.get("description", ""))
        pipeline.bus.publish(event)
        return {"topics": event["topics"]}

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def main():
    import uvicorn

    config = load_config()
    uvicorn.run(
        create_app(config),
        host=config["service"]["host"],
        port=config["service"]["port"],
        log_level="info",
        proxy_headers=False,
    )
