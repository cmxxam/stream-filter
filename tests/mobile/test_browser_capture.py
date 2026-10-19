"""Control/archival contracts only; synthetic PCM is not ASR quality evidence."""

import asyncio
import copy

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.server import app as server_app

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (REPO_ROOT / "models/fp16/model.onnx").is_file(), reason="需要已有 Laya"
    ),
]


@pytest.fixture
def browser_app(monkeypatch, tmp_path):
    config = load_config()
    config["models_directory"] = str(REPO_ROOT / "models")
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    config["asr"]["online_provider"] = "local"
    config["asr"]["live_backend"] = "qwen3"
    config["auto_structure"] = False
    app = server_app.create_app(config, enable_summary=False)
    live = app.state.live

    async def consume(journal, offset):
        async for _ in journal.chunks(8192):
            live.publish(lag_seconds=1)

    monkeypatch.setattr(live, "_consume", consume)
    return app, config


@pytest.mark.parametrize("legacy", [False, True])
def test_browser_second_page_stop_preserves_native_status(browser_app, monkeypatch, legacy):
    app, config = browser_app
    if legacy:
        config["asr"]["live_backend"] = "whisper"

        class Processor:
            def __init__(self):
                self.done = asyncio.Event()

            async def create_tasks(self):
                async def results():
                    await self.done.wait()
                    if False:
                        yield None

                return results()

            async def process_audio(self, chunk):
                if chunk is None:
                    self.done.set()

            async def cleanup(self):
                pass

        monkeypatch.setattr(app.state.live.asr, "new_processor", Processor)
    native = copy.deepcopy(app.state.live.status)
    with TestClient(app, base_url="http://127.0.0.1:8301", client=("127.0.0.1", 123)) as client:
        with client.websocket_connect("ws://127.0.0.1:8301/ws/audio?name=browser-contract") as ws:
            started = ws.receive_json()
            target = {key: started[key] for key in ("meeting_id", "capture_id")}
            ws.send_bytes(b"\0" * 8192)
            snapshot = client.get("/api/mobile/snapshot").json()
            assert snapshot["meeting"]["in_progress"]
            assert snapshot["input"]["kind"] == "browser_microphone"
            assert snapshot["input"]["can_pause"] is False
            with client.websocket_connect("ws://127.0.0.1:8301/ws/audio") as rejected:
                with pytest.raises(WebSocketDisconnect) as failure:
                    rejected.receive_json()
                assert failure.value.code == 1008
            assert (
                client.get("/api/mobile/snapshot").json()["input"]["capture_id"]
                == target["capture_id"]
            )
            assert (
                client.post("/api/audio/stop", json={**target, "capture_id": "old"}).status_code
                == 409
            )
            response = client.post("/api/audio/stop", json=target)
            assert response.status_code == 200
            assert response.json()["state"] == "stopping"
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        snapshot = client.get("/api/mobile/snapshot").json()
        assert not snapshot["meeting"]["in_progress"] and snapshot["saved"]["ended"]
        assert snapshot["input"] is None
        assert app.state.live.status == native
        assert client.post("/api/audio/stop", json={}).json() == {"stopped": True, "state": "idle"}
        with client.websocket_connect(
            "ws://127.0.0.1:8301/ws/audio?name=next-browser-contract"
        ) as ws:
            next_capture = ws.receive_json()
            assert next_capture["capture_id"] != started["capture_id"]
            assert client.post("/api/audio/stop", json=target).status_code == 409
            ws.send_text("finish")
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_browser_save_failure_keeps_pcm_and_retries(browser_app, monkeypatch):
    app, config = browser_app
    original = server_app.MeetingStore.save_session
    failed = False

    def save(store, meeting_id, payload):
        nonlocal failed
        if payload.get("ended_at") and not failed:
            failed = True
            raise OSError("test save failure")
        return original(store, meeting_id, payload)

    monkeypatch.setattr(server_app.MeetingStore, "save_session", save)
    with TestClient(app, base_url="http://127.0.0.1:8301", client=("127.0.0.1", 123)) as client:
        with client.websocket_connect("ws://127.0.0.1:8301/ws/audio?name=save-retry") as ws:
            started = ws.receive_json()
            ws.send_bytes(b"\0" * 8192)
            ws.send_text("finish")
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()
        snapshot = client.get("/api/mobile/snapshot").json()
        assert snapshot["meeting"]["in_progress"]
        assert snapshot["input"]["state"] == "error"
        assert "test save failure" in snapshot["input"]["error"]
        assert client.post("/api/audio/live", json={"source": "system"}).status_code == 409
        target = {key: started[key] for key in ("meeting_id", "capture_id")}
        assert client.post("/api/audio/stop", json=target).status_code == 200
        snapshot = client.get("/api/mobile/snapshot").json()
        assert snapshot["saved"]["ended"] and snapshot["input"] is None
        from pathlib import Path

        assert len(list(Path(config["meetings_directory"]).rglob("*.wav"))) == 1
