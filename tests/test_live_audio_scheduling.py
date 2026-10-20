import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from stream_filter.asr.audio_journal import AudioJournal
from stream_filter.asr.contextual import RecognitionResult
from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.pipeline import EventBus
from stream_filter.platforms.base import CaptureError
from stream_filter.server import app as server_app
from stream_filter.server import live_audio
from stream_filter.server.live_audio import LiveAudioSession


class Pipeline:
    def __init__(self):
        self.bus = EventBus()
        self.rows = []

    async def push_asr_event(self, event):
        self.rows.append(event)
        self.bus.publish({"type": "transcript", "speaker": event.speaker})


def make_session(tmp_path, labeler=None):
    session = LiveAudioSession(Pipeline(), SimpleNamespace(config={}), asyncio.Lock(), labeler)
    session.journal = AudioJournal(tmp_path / "journal")
    session.journal.append(b"\x01\x00" * (4 * 16000))
    return session


def sentence(start=0, end=2):
    return AsrEvent(kind="line", text="Synthetic!", start=start, end=end, final_sentence=True)


async def test_speaker_runs_off_loop_and_identical_spans_are_computed_once(tmp_path):
    started, release = threading.Event(), threading.Event()
    calls = []
    loop_thread = threading.get_ident()

    def label(samples):
        calls.append(threading.get_ident())
        started.set()
        assert release.wait(2), "speaker blocked the event loop"
        return 7

    session = make_session(tmp_path, SimpleNamespace(label=label))
    try:
        events = session.pipeline.bus.subscribe()
        task = asyncio.create_task(
            session._events(RecognitionResult([sentence() for _ in range(12)]), offset=0)
        )
        assert await asyncio.wait_for(asyncio.to_thread(started.wait, 1), 2)
        assert not task.done()
        release.set()
        first = await asyncio.wait_for(events.get(), 2)
        assert first["speaker"] == 7
        await task
        assert len(calls) == 1 and calls[0] != loop_thread
        assert len(session.pipeline.rows) == 12
        assert all(row.speaker == 7 for row in session.pipeline.rows)
        assert session.journal.reader.tell() == session.journal.read == 0
    finally:
        release.set()
        session.journal.close()


async def test_different_spans_are_not_merged_and_verification_read_preserves_cursor(tmp_path):
    lengths = []
    session = make_session(tmp_path, SimpleNamespace(label=lambda pcm: lengths.append(len(pcm))))
    try:
        stream = session.journal.chunks(64000)
        await anext(stream)
        await session._events(RecognitionResult([sentence(0, 1.5), sentence(2, 4)]), 0)
        session._sentence_pcm(sentence(0, 2), 0)
        assert lengths == [24000, 32000]
        assert session.journal.reader.tell() == session.journal.read == 64000
        session.journal.finish()
        assert len(b"".join([block async for block in stream])) == 64000
    finally:
        session.journal.close()


async def test_unlabelled_batches_yield_to_event_subscribers(tmp_path):
    session = make_session(tmp_path)
    try:
        queue = session.pipeline.bus.subscribe()
        task = asyncio.create_task(
            session._events(RecognitionResult([sentence() for _ in range(50)]), 0)
        )
        await queue.get()
        assert not task.done()
        await task
        assert len(session.pipeline.rows) == 50
    finally:
        session.journal.close()


async def test_cancelled_speaker_worker_finishes_before_session_can_be_closed(tmp_path):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def label(samples):
        started.set()
        assert release.wait(2)
        finished.set()
        return 1

    session = make_session(tmp_path, SimpleNamespace(label=label))
    task = asyncio.create_task(session._events(RecognitionResult([sentence()]), 0))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(started.wait, 1), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and not session.journal.reader.closed
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()
    finally:
        release.set()
        session.journal.close()


class Source:
    def __init__(self, fail=False):
        self.stop = asyncio.Event()
        self.fail = fail
        self.closed = False
        self.device_info = {"rate": 16000, "channels": 1}

    async def start(self):
        pass

    async def chunks(self):
        yield b"\x01\x00" * 1600
        if self.fail:
            raise CaptureError("injected capture failure")
        await self.stop.wait()

    def request_stop(self):
        self.stop.set()

    async def close(self):
        self.closed = True


class DrainingSession(LiveAudioSession):
    def __init__(self, tmp_path):
        super().__init__(
            Pipeline(), SimpleNamespace(config={"recording_directory": tmp_path}), asyncio.Lock()
        )
        self.draining = asyncio.Event()
        self.release = asyncio.Event()
        self.received = b""

    async def _consume(self, journal, offset):
        async for block in journal.chunks(3200):
            self.received += block
        self.draining.set()
        await self.release.wait()


async def test_stop_acknowledges_before_drain_but_ready_waits_for_saved_checkpoint(
    monkeypatch, tmp_path
):
    source = Source()
    session = DrainingSession(tmp_path)
    saving, finish_save = asyncio.Event(), asyncio.Event()

    async def save():
        saving.set()
        await finish_save.wait()

    session.on_finished = save
    monkeypatch.setattr(live_audio, "create_audio_source", lambda *args, **kwargs: source)
    await session.start(0, "Synthetic", source="system")
    while session.journal is None or not session.journal.written:
        await asyncio.sleep(0)
    await session.stop(wait=False)
    await asyncio.wait_for(session.draining.wait(), 2)
    assert source.closed and session.status["capture_stopped"]
    assert session.status["state"] == "stopping" and not session.status["ready"]
    assert session.lock.locked()
    with pytest.raises(RuntimeError, match="已有音频"):
        await session.start(0, "Duplicate", source="system")
    session.release.set()
    await asyncio.wait_for(saving.wait(), 2)
    assert session.status["processing_phase"] == "saving" and not session.status["ready"]
    finish_save.set()
    await session.task
    assert session.status["state"] == "stopped" and session.status["ready"]
    assert not session.lock.locked()
    assert session.received == b"\x01\x00" * 1600
    assert session.journal.reader.closed


async def test_capture_error_visible_while_saved_audio_still_draining(monkeypatch, tmp_path):
    source = Source(fail=True)
    session = DrainingSession(tmp_path)
    saving, saved = asyncio.Event(), asyncio.Event()

    async def save():
        saving.set()
        await saved.wait()

    session.on_finished = save
    monkeypatch.setattr(live_audio, "create_audio_source", lambda *args, **kwargs: source)
    await session.start(0, "Synthetic", source="system")
    await asyncio.wait_for(session.draining.wait(), 2)
    assert session.status["capture_error"] == "injected capture failure"
    assert session.status["capture_stopped"] and not session.task.done()
    session.release.set()
    await asyncio.wait_for(saving.wait(), 2)
    assert session.lock.locked() and not session.status["ready"]
    saved.set()
    with pytest.raises(CaptureError, match="injected capture failure"):
        await session.task
    await asyncio.sleep(0)
    assert session.status["state"] == "error" and not session.status["ready"]
    assert session.received == b"\x01\x00" * 1600
    assert session.journal.reader.closed and not session.lock.locked()


@pytest.mark.parametrize("wait_for_pause", [True, False])
async def test_pause_api_default_waits_and_windows_opt_in_acknowledges_pending_drain(
    monkeypatch, tmp_path, wait_for_pause
):
    config = load_config()
    config["speaker"]["enabled"] = False
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["preferences_directory"] = str(tmp_path / "preferences")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    options = {} if wait_for_pause else {"wait_for_pause": False}
    app = server_app.create_app(config, enable_summary=False, **options)
    live = app.state.live
    source = Source()
    draining, release = asyncio.Event(), asyncio.Event()

    async def consume(journal, offset):
        async for _ in journal.chunks(3200):
            pass
        draining.set()
        await release.wait()

    live._consume = consume
    monkeypatch.setattr(live_audio, "create_audio_source", lambda *args, **kwargs: source)
    monkeypatch.setattr(server_app, "validate_audio_source", lambda source: None)
    monkeypatch.setattr(
        server_app, "system_output", AsyncMock(return_value={"index": 1, "name": "Synthetic"})
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        assert (await client.post("/api/audio/live", json={"source": "system"})).status_code == 202
        async with asyncio.timeout(2):
            while live.journal is None or not live.journal.written:
                if live.task.done():
                    await live.task
                    pytest.fail("capture completed before accepting PCM")
                await asyncio.sleep(0)
        pause = asyncio.create_task(client.post("/api/audio/pause", json={}))
        try:
            await asyncio.wait_for(draining.wait(), 2)
            if wait_for_pause:
                assert not pause.done()
            else:
                assert (await asyncio.wait_for(asyncio.shield(pause), 2)).status_code == 202
            snapshot = (await client.get("/api/mobile/snapshot")).json()
            assert snapshot["input"]["state"] == "stopping"
            assert snapshot["input"]["capture_stopped"]
            assert not snapshot["capabilities"]["resume"]
            assert (await client.post("/api/audio/pause", json={})).status_code == 409
            assert (
                await client.post("/api/audio/live", json={"source": "system"})
            ).status_code == 409
            settings = (await client.get("/api/mobile/settings")).json()
            target = {key: settings[key] for key in ("session_id", "meeting_id", "run_id")}
            assert (
                await client.post("/api/mobile/control", json={**target, "action": "resume"})
            ).status_code == 409
        finally:
            release.set()
            await live.stop(wait=False)
            await asyncio.wait_for(live.task, 5)
            await pause
        ready = (await client.get("/api/mobile/snapshot")).json()
        assert ready["input"]["state"] == "paused"
        assert ready["capabilities"]["resume"]
        assert ready["input"]["ready"]


async def test_save_failure_is_not_retried_or_reported_ready(monkeypatch, tmp_path):
    source = Source()
    session = DrainingSession(tmp_path)
    session.release.set()
    session.on_finished = AsyncMock(side_effect=OSError("injected checkpoint failure"))
    monkeypatch.setattr(live_audio, "create_audio_source", lambda *args, **kwargs: source)
    await session.start(0, "Synthetic", source="system")
    while session.journal is None or not session.journal.written:
        await asyncio.sleep(0)
    await session.stop(wait=False)
    with pytest.raises(OSError, match="checkpoint failure"):
        await session.task
    await asyncio.sleep(0)
    session.on_finished.assert_awaited_once()
    assert session.status["state"] == "error" and not session.status["ready"]
    assert session.journal.reader.closed and not session.lock.locked()
