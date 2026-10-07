import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from stream_filter.asr.file_source import FileAudioSource
from stream_filter.asr.whisper_live import WhisperLiveSession
from stream_filter.config import load_config
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.llm.summarizer import Summarizer
from stream_filter.pipeline import FilterPipeline

STATIC_DIR = Path(__file__).resolve().parent / "static"
REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent


def create_app(config: dict | None = None) -> FastAPI:
    config = config or load_config()
    engine = LayaEngine.from_config(config)
    engine.load()

    summarizer = None
    summary_note = ""
    try:
        summarizer = Summarizer(config)
    except RuntimeError as exc:
        # 摘要属于增值层，缺凭据时主链路照常工作，错误显式推给 UI
        summary_note = str(exc)

    pipeline = FilterPipeline(config, engine, summarizer)
    asr = WhisperLiveSession(config["asr"])
    file_tasks: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pipeline.start()
        if summary_note:
            pipeline.bus.publish({"type": "summary_error", "error": summary_note})
        yield
        for task in file_tasks:
            task.cancel()
        await pipeline.stop()
        engine.unload()

    app = FastAPI(lifespan=lifespan, title="stream-filter")

    async def forward_results(results):
        async for front in results:
            for event in asr.events(front):
                await pipeline.push_asr_event(event)

    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/pet")
    async def pet_page():
        return FileResponse(STATIC_DIR / "pet.html")

    @app.websocket("/ws/audio")
    async def ws_audio(ws: WebSocket):
        await ws.accept()
        processor = asr.new_processor()
        results = await processor.create_tasks()
        pump = asyncio.create_task(forward_results(results))
        try:
            while True:
                message = await ws.receive()
                if "bytes" in message and message["bytes"]:
                    await processor.process_audio(message["bytes"])
                elif message.get("text") == "finish":
                    await processor.process_audio(None)
                    break
        except WebSocketDisconnect:
            await processor.process_audio(None)
        finally:
            await pump
            await processor.cleanup()

    @app.websocket("/ws/events")
    async def ws_events(ws: WebSocket):
        await ws.accept()
        queue = pipeline.bus.subscribe()
        try:
            while True:
                event = await queue.get()
                await ws.send_text(json.dumps(event, ensure_ascii=False))
        except WebSocketDisconnect:
            pass
        finally:
            pipeline.bus.unsubscribe(queue)

    @app.get("/events")
    async def sse_events(request: Request):
        queue = pipeline.bus.subscribe()

        async def stream():
            try:
                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                pipeline.bus.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/api/file")
    async def play_file(body: dict):
        path = Path(body["path"])
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.exists():
            return {"error": f"音频文件不存在: {path}"}
        realtime = bool(body.get("realtime", False))

        async def run():
            source = FileAudioSource(
                str(path),
                chunk_ms=config["asr"].get("chunk_ms", 100),
                realtime=realtime,
            )
            processor = asr.new_processor()
            results = await processor.create_tasks()
            pump = asyncio.create_task(forward_results(results))
            async for chunk in source.chunks_async():
                await processor.process_audio(chunk)
            await processor.process_audio(None)
            await pump
            await processor.cleanup()
            source.close()
            await pipeline.drain()
            pipeline.bus.publish({"type": "file_done", "path": str(path)})

        task = asyncio.create_task(run())
        file_tasks.add(task)
        task.add_done_callback(file_tasks.discard)
        return {"started": True, "path": str(path)}

    @app.get("/api/state")
    async def state():
        return {
            "topics": pipeline.tracker.topics,
            "current_topic": pipeline.tracker.current,
            "strength": pipeline.policy.strength,
            "effective": pipeline.policy.effective(),
            "stats": pipeline.session.stats(),
            "summary_ready": summarizer is not None,
        }

    @app.post("/api/strength")
    async def set_strength(body: dict):
        pipeline.set_strength(int(body["strength"]))
        pipeline.bus.publish(
            {
                "type": "strength",
                "strength": pipeline.policy.strength,
                "effective": pipeline.policy.effective(),
            }
        )
        return {"strength": pipeline.policy.strength}

    @app.post("/api/topics")
    async def add_topic(body: dict):
        event = pipeline.add_topic(body["name"], body.get("description", ""))
        pipeline.bus.publish(event)
        return {"topics": pipeline.tracker.topics}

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
    )
