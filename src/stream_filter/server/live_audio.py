import asyncio
import time
import uuid
from pathlib import Path

import numpy as np

from stream_filter.asr.audio_journal import AudioJournal
from stream_filter.asr.contextual import RecognitionResult
from stream_filter.asr.engine import AsrEvent
from stream_filter.asr.hybrid_verify import texts_agree
from stream_filter.asr.online import FunAsrStream, GroqTranscriber
from stream_filter.asr.streaming import create_recognizer
from stream_filter.config import data_root
from stream_filter.llm.terminology import effective_recognition_context
from stream_filter.platforms.base import CaptureError, CaptureInterrupted
from stream_filter.platforms.factory import create_audio_source


class LiveAudioSession:
    def __init__(self, pipeline, asr, lock, speaker_labeler=None, verifier=None):
        self.pipeline = pipeline
        self.asr = asr
        self.lock = lock
        self.speaker_labeler = speaker_labeler
        self.verifier = verifier
        self.task = None
        self.source = None
        self.recognizer = None
        self.stop_requested = False
        self.stop_event = asyncio.Event()
        self.journal = None
        self.selection = None
        self.capture_options = {}
        self.processed_seconds = 0
        self.audio_offset = 0
        self.verify_tasks: set[asyncio.Task] = set()
        self.verify_lock = asyncio.Lock()
        self.verify_billed = 0.0
        self.verify_stats = {"checked": 0, "agree": 0, "corrected": 0, "errors": 0}
        self.status = {"state": "idle", "name": None, "seconds": 0, "level": 0, "error": None}
        self.on_finished = None  # 监听会话结束时由服务层回调（保存会议记录）
        self.status_sink = None  # Browser capture uses its own status, under the audio lock.

    def publish(self, **fields):
        if self.status_sink is not None:
            self.status_sink(**fields)
            return
        self.status.update(fields)
        self.pipeline.bus.publish({"type": "live_audio", **self.status})

    async def start(
        self,
        pid: int,
        name: str,
        source: str = "application",
        *,
        offset: float = 0,
        device_index: int | None = None,
        device_name: str | None = None,
    ):
        if self.lock.locked():
            raise RuntimeError("已有音频正在处理")
        await self.lock.acquire()
        self.stop_requested = False
        self.stop_event.clear()
        self.selection = (pid, name, source)
        self.capture_options = (
            {"device_index": device_index, "device_name": device_name} if source == "system" else {}
        )
        self.processed_seconds = 0
        self.audio_offset = offset
        self.reset_verification()
        self.publish(
            state="starting",
            name=name,
            pid=pid,
            source=source,
            seconds=0,
            level=0,
            error=None,
            lag_seconds=0,
            run_id=uuid.uuid4().hex,
            capture_round=0,
            interruptions=0,
            max_session_seconds=None,
            saved_seconds=0,
            processed_seconds=0,
            capture_stopped=False,
            capture_error=None,
            capture_stats={},
            processing_phase="capturing",
            failure_phase=None,
            pause_requested=False,
            ready=False,
            **self.capture_options,
        )
        self.task = asyncio.create_task(self._run(pid, source))
        self.task.add_done_callback(self._completed)

    def switch(self, pid, name, source, *, device_index=None, device_name=None):
        if self.status["state"] not in {"starting", "listening", "reconnecting", "switching"}:
            raise RuntimeError("当前没有正在监听的声音")
        self.selection = (pid, name, source)
        self.capture_options = (
            {"device_index": device_index, "device_name": device_name} if source == "system" else {}
        )
        self.publish(state="switching")
        if self.source is not None:
            self.source.request_stop()

    def _completed(self, task):
        if task.cancelled():
            error = "监听任务被终止"
        elif task.exception() is not None:
            error = str(task.exception())
        else:
            self.pipeline.bus.publish({"type": "mobile_settings_changed"})
            return
        self.publish(
            state="error",
            error=error,
            level=0,
            ready=False,
            capture_stopped=True,
            failure_phase=self.status.get("failure_phase") or self.status.get("processing_phase"),
            processing_phase="error",
        )
        self.pipeline.bus.publish({"type": "mobile_settings_changed"})

    async def _events(self, front, offset, asr_batch_ms=None):
        events = (
            front.events
            if isinstance(front, RecognitionResult)
            else self.asr.sentence_events(front)
        )
        speaker_labels = {}
        for event in events:
            event.asr_batch_ms = asr_batch_ms
            event.audio_ref = {"id": self.journal.directory.name, "offset": offset, "kind": "pcm"}
            if event.start is not None:
                event.start += offset
            if event.end is not None:
                event.end += offset
            if event.kind == "line" and event.final_sentence and self.speaker_labeler is not None:
                span = (event.start, event.end)
                if span not in speaker_labels:
                    speaker_labels[span] = await self._worker(self._label_speaker, event, offset)
                event.speaker = speaker_labels[span]
            await self.pipeline.push_asr_event(event)
            if event.kind != "partial" and self.journal is not None:
                self.journal.record("transcript", text=event.text, start=event.start, end=event.end)
            if (
                event.kind == "line"
                and event.final_sentence
                and self.verifier is not None
                and (event.recognition or {}).get("runtime") != "online"
            ):
                self._schedule_verify(event, offset)
            # Publishing to an asyncio queue alone does not yield to capture/SSE consumers.
            await asyncio.sleep(0)

    def _schedule_verify(self, event, offset):
        source_id = len(self.pipeline.transcript())
        terms = effective_recognition_context(self.asr.config).get("terms", [])
        if not self.verifier.should_verify(source_id, event.text, terms):
            return
        task = asyncio.create_task(self._verify_sentence(source_id, event, offset))
        self.verify_tasks.add(task)
        task.add_done_callback(self._verification_completed)

    def reset_verification(self):
        self.verify_billed = 0.0
        self.verify_stats = {"checked": 0, "agree": 0, "corrected": 0, "errors": 0}
        fields = dict(
            verify_error=None, verify_stats=dict(self.verify_stats), verify_billed_seconds=0
        )
        if self.status_sink is not None:
            self.publish(**fields)
        else:
            self.status.update(fields)

    def _verification_completed(self, task):
        self.verify_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.verify_stats["errors"] += 1
            self.journal.record("hybrid_verify_error", error=str(task.exception()))
            self.publish(verify_error=str(task.exception()), verify_stats=dict(self.verify_stats))

    def _sentence_pcm(self, event, offset):
        start, end = event.start, event.end
        if start is None or end is None:
            return b""
        byte_start = round(max(0.0, start - offset - 0.15) * 32000)
        byte_end = round(max(0.0, end - offset + 0.35) * 32000)
        if byte_end > self.journal.written:
            byte_end = self.journal.written - self.journal.written % 2
        if byte_end - byte_start < 3200:
            return b""
        return self.journal.read_pcm(byte_start, byte_end)

    async def _verify_sentence(self, source_id, event, offset):
        pcm = await self._worker(self._sentence_pcm, event, offset)
        if not pcm:
            return
        scene = effective_recognition_context(self.asr.config)
        started = time.monotonic()
        try:
            cloud = self.verifier.cloud
            async with self.verify_lock:
                cloud_text, billed = await cloud.transcribe(pcm, scene)
        except Exception as error:
            # 复核失败可见且不自动重试；本地识别与原句保存不受影响
            self.verify_stats["errors"] += 1
            message = (
                f"{type(error).__name__}: {error}"
                if str(error)
                else f"{type(error).__name__}: 云端请求超时或连接未完成"
            )
            self.journal.record("hybrid_verify_error", source_id=source_id, error=message)
            self.publish(verify_error=message, verify_stats=dict(self.verify_stats))
            return
        self.verify_billed += billed
        self.verify_stats["checked"] += 1
        agree = texts_agree(event.text, cloud_text)
        self.verify_stats["agree"] += int(agree)
        row = self.pipeline.record_asr_verification(
            source_id,
            {
                "mode": self.verifier.mode,
                "engine": cloud.engine,
                "local_text": event.text,
                "cloud_text": cloud_text,
                "agree": agree,
                "billed_seconds": round(billed, 1),
                "latency_ms": round((time.monotonic() - started) * 1000, 1),
            },
        )
        self.publish(
            verify_billed_seconds=round(self.verify_billed, 1),
            verify_stats=dict(self.verify_stats),
            verify_error=None,
        )
        if agree or self.verifier.mode != "verify" or not cloud_text.strip():
            return
        if row.get("revised") is not None:
            # 人工修订优先：云端结果已记录在 asr_verify，不覆盖人工文字
            return
        await self.pipeline.revise(source_id, cloud_text.strip(), row["revision"])
        self.verify_stats["corrected"] += 1
        self.publish(verify_stats=dict(self.verify_stats))

    def _label_speaker(self, event, offset):
        start, end = event.start, event.end
        if start is None or end is None or end - start < 1.0:
            return None
        byte_start = round(max(0.0, start - offset) * 32000)
        byte_end = round(max(0.0, end - offset) * 32000)
        if byte_end > self.journal.written:
            byte_end = self.journal.written - self.journal.written % 2
        if byte_end - byte_start < 32000:
            return None
        pcm = self.journal.read_pcm(byte_start, byte_end)
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        return self.speaker_labeler.label(samples)

    async def _worker(self, operation, *args):
        job = asyncio.create_task(asyncio.to_thread(operation, *args))
        try:
            return await asyncio.shield(job)
        finally:
            await job

    async def prepare(self):
        if self.recognizer is None:
            self.recognizer = await self._worker(create_recognizer, self.asr.config)

    async def _consume(self, journal, offset):
        if self.asr.config.get("online_provider", "local") != "local":
            await self.consume_online(journal, offset)
            return
        await self.prepare()
        await self._worker(self.recognizer.reset)
        self.asr.reset_sentences()
        default_chunk = (
            0.1
            if self.asr.config.get("live_backend") == "zipformer"
            else 2
            if self.asr.config.get("live_backend") == "qwen3"
            else 4
            if self.asr.config.get("live_backend") == "sensevoice"
            else 6
        )
        batch_bytes = round(32000 * self.asr.config.get("live_chunk_s", default_chunk))
        async for chunk in journal.chunks(batch_bytes):
            if self.asr.config.get("live_backend") == "qwen3":
                pending_seconds = journal.written / 32000 - self.processed_seconds
                self.recognizer.preview_allowed = (
                    not self.stop_requested
                    and not journal.finished
                    and pending_seconds <= max(4, batch_bytes / 16000)
                )
            decode_started = time.monotonic()
            front, processed = await self._worker(self.recognizer.decode, chunk)
            self.processed_seconds = processed
            await self._events(front, offset, (time.monotonic() - decode_started) * 1000)
            self.publish(
                processed_seconds=round(processed, 1),
                lag_seconds=round(max(0, journal.written / 32000 - processed), 1),
            )
        self.publish(processing_phase="finalizing")
        decode_started = time.monotonic()
        final = await self._worker(self.recognizer.finish)
        await self._events(final, offset, (time.monotonic() - decode_started) * 1000)
        await self._events(RecognitionResult(list(self.asr.finish_sentence())), offset)
        self.publish(processing_phase="analysis")
        await self.pipeline.finish_input()
        if self.verify_tasks:
            # 停止前等在途复核完成，保证归档原稿带上云端对照与修订结果
            await asyncio.gather(*self.verify_tasks)
            await self.pipeline.finish_input()

    async def consume_online(self, journal, offset):
        provider = self.asr.config["online_provider"]

        def context():
            return effective_recognition_context(self.asr.config)

        async def sentence(value, extra_offset=0):
            event = AsrEvent(
                kind="line" if value.final else "partial",
                text=value.text,
                start=value.start + extra_offset,
                end=None if value.end is None else value.end + extra_offset,
                final_sentence=value.final,
                recognition=value.recognition,
            )
            if value.final and event.end is not None:
                self.processed_seconds = max(self.processed_seconds, event.end)
            await self._events(RecognitionResult([event]), offset)
            self.publish(
                lag_seconds=round(max(0, journal.written / 32000 - self.processed_seconds), 1),
                asr_provider=provider,
            )

        async def sent(seconds):
            self.publish(
                sent_seconds=seconds,
                lag_seconds=round(max(0, journal.written / 32000 - self.processed_seconds), 1),
            )

        if provider == "fun-asr":
            stream = FunAsrStream(self.asr.config["fun_asr"])
            await stream.run(journal.chunks(3200), context, sentence, sent)
            self.processed_seconds = stream.sent_bytes / 32000
            self.publish(billed_seconds=stream.billed_seconds, asr_provider=provider)
        elif provider == "groq":
            transcriber = GroqTranscriber(**self.asr.config.get("groq", {}))
            consumed = 0
            async for chunk in journal.chunks(
                round(32000 * self.asr.config.get("live_max_utterance_s", 12))
            ):
                for value in await transcriber.transcribe(chunk, context()):
                    await sentence(value, consumed / 32000)
                consumed += len(chunk)
                self.processed_seconds = consumed / 32000
                await sent(self.processed_seconds)
        else:
            raise ValueError("未知在线语音识别服务")
        self.publish(lag_seconds=0, processing_phase="analysis")
        await self.pipeline.finish_input()

    async def _run(self, pid, source):
        try:
            await self._record(pid, source)
        finally:
            self.lock.release()

    async def _record(self, pid, source):
        consumer = None
        root = Path(self.asr.config.get("recording_directory", data_root("Recordings")))
        journal = AudioJournal(root / self.status["run_id"])
        self.journal = journal
        offset = self.audio_offset
        consumer = asyncio.create_task(self._consume(journal, offset))
        completion_started = False
        try:
            failures = 0
            while not self.stop_requested:
                selection = self.selection
                capture_options = dict(self.capture_options)
                pid, name, source = selection
                if source == "system":
                    self.source = create_audio_source(pid, source=source, **capture_options)
                else:
                    self.source = create_audio_source(pid, microphone=source == "microphone")
                opened = time.monotonic()
                self.publish(capture_round=self.status["capture_round"] + 1)
                try:
                    await self.source.start()
                    if self.stop_requested:
                        self.source.request_stop()
                    journal.record("capture_started", pid=pid, name=name, source=source)
                    if source == "system":
                        journal.record("capture_format", **self.source.device_info)
                    self.publish(
                        state="stopping" if self.stop_requested else "listening",
                        error=None,
                        pid=pid,
                        name=name,
                        source=source,
                        **capture_options,
                    )
                    last_update = time.monotonic()
                    async for chunk in self.source.chunks():
                        if consumer.done():
                            await consumer
                            raise RuntimeError("语音识别任务提前结束，原始录音已保留")
                        journal.append(chunk)
                        samples = np.frombuffer(chunk, dtype="<i2").astype(np.float32) / 32768
                        self.status.update(
                            level=round(float(np.sqrt(np.mean(samples * samples))), 4),
                            seconds=round(journal.written / 32000, 1),
                            saved_seconds=round(journal.written / 32000, 1),
                            lag_seconds=round(
                                max(0, journal.written / 32000 - self.processed_seconds), 1
                            ),
                        )
                        if time.monotonic() - last_update >= 1:
                            self.publish()
                            last_update = time.monotonic()
                except CaptureInterrupted as error:
                    if self.stop_requested:
                        break
                    journal.record("capture_interrupted", error=str(error))
                finally:
                    await self.source.close()
                if self.stop_requested:
                    break
                if self.selection != selection or self.capture_options != capture_options:
                    journal.record(
                        "scope_changed", name=self.selection[1], source=self.selection[2]
                    )
                    failures = 0
                    continue
                if time.monotonic() - opened >= 60:
                    failures = 0
                failures += 1
                journal.record("capture_reconnecting", attempt=failures)
                self.publish(
                    state="reconnecting",
                    interruptions=self.status["interruptions"] + 1,
                    error="声音连接中断，正在自动恢复；中断期间可能缺失声音",
                )
                if failures > 3:
                    raise CaptureInterrupted("声音来源连续无法保持连接，已保存录音继续处理")
                stopping = asyncio.create_task(self.stop_event.wait())
                try:
                    done, _ = await asyncio.wait(
                        {consumer, stopping},
                        timeout=min(2 ** (failures - 1), 4),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    stopping.cancel()
                    await asyncio.gather(stopping, return_exceptions=True)
                if consumer in done:
                    await consumer
                    raise RuntimeError("语音识别任务提前结束")
            self.publish(
                state="stopping", level=0, capture_stopped=True, processing_phase="recognizing"
            )
            journal.finish()
            await consumer
            self.publish(processing_phase="saving")
            if self.on_finished is not None:
                completion_started = True
                await self.on_finished()
        except Exception as error:
            # Report capture failure before waiting for the saved audio to finish decoding.
            self.publish(
                state="stopping",
                level=0,
                error=str(error),
                capture_error=str(error) if isinstance(error, CaptureError) else None,
                capture_stats=dict(getattr(self.source, "stats", {})),
                capture_stopped=True,
                failure_phase=self.status.get("processing_phase"),
                processing_phase=self.status.get("processing_phase", "recognizing"),
            )
            journal.record(
                "processing_error",
                error=str(error),
                phase=self.status.get("processing_phase"),
                capture_stats=getattr(self.source, "stats", {}),
            )
            raise
        finally:
            try:
                if self.source is not None:
                    await self.source.close()
            finally:
                try:
                    journal.finish()
                    await consumer
                finally:
                    try:
                        if self.verify_tasks:
                            await asyncio.gather(*self.verify_tasks, return_exceptions=True)
                        if not completion_started and self.on_finished is not None:
                            self.publish(processing_phase="saving")
                            await self.on_finished()
                    finally:
                        journal.close()
                        self.source = None
        self.publish(state="stopped", level=0, lag_seconds=0, ready=True, processing_phase="done")

    async def stop(self, *, wait=True):
        if self.task is None or self.task.done():
            return
        self.stop_requested = True
        self.stop_event.set()
        self.publish(state="stopping")
        if self.source is not None:
            self.source.request_stop()
        if wait:
            await self.task
