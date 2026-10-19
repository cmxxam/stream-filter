from unittest.mock import AsyncMock

import httpx
import pytest

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.server import app as server_app

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (REPO_ROOT / "models/fp16/model.onnx").is_file(), reason="需要已有 Laya"
    ),
]


@pytest.mark.asyncio
async def test_mobile_current_meeting_controls_and_original_contract(monkeypatch, tmp_path):
    config = load_config()
    config["models_directory"] = str(REPO_ROOT / "models")
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    app = server_app.create_app(config, enable_summary=False)
    live = app.state.live
    monkeypatch.setattr(
        server_app, "system_output", AsyncMock(return_value={"index": 18, "name": "Headphones"})
    )
    monkeypatch.setattr(server_app, "validate_audio_source", lambda source: None)
    # Control contract check only: no fake audio or recognition is claimed as real acceptance.
    calls = []

    async def start(pid, name, source, offset=0, **options):
        calls.append((pid, source, options))
        live.selection = (pid, name, source)
        live.capture_options = options
        live.status.update(state="listening", run_id=str(len(calls)))

    async def stop(*, wait=True):
        live.status["state"] = "stopped"

    live.start = start
    live.stop = stop
    local = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8301"
    )
    phone = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.137.8", 2)),
        base_url="http://127.0.0.1:8301",
    )
    async with local, phone:
        assert (await phone.post("/api/mobile/control", json={})).status_code == 401
        token = (
            await local.post("/api/pairing/token", json={"base_url": "http://127.0.0.1:8301"})
        ).json()["token"]
        assert (await phone.post("/api/pairing/redeem", json={"token": token})).status_code == 200
        assert (await phone.get("/api/audio/response-policy")).status_code == 403
        assert (await phone.post("/api/audio/live", json={})).status_code == 403
        started = await local.post("/api/audio/live", json={"source": "system"})
        assert started.status_code == 202, started.text
        current = (await phone.get("/api/mobile/settings")).json()
        target = {key: current[key] for key in ("session_id", "meeting_id")}
        control = {**target, "run_id": current["run_id"], "action": "pause"}
        assert (
            await phone.post("/api/mobile/control", json={**control, "meeting_id": "old"})
        ).status_code == 409
        assert (
            await phone.post("/api/mobile/control", json={**control, "device_index": 19})
        ).status_code == 422
        assert (
            await phone.post(
                "/api/mobile/settings",
                json={**target, "group": "response", "value": {"preset": "fast"}},
            )
        ).status_code == 409
        assert (
            await phone.post(
                "/api/mobile/settings",
                json={**target, "group": "strength", "value": {"strength": 101}},
            )
        ).status_code == 422
        applied = await phone.post(
            "/api/mobile/settings", json={**target, "group": "strength", "value": {"strength": 60}}
        )
        assert applied.status_code == 200, applied.text
        assert applied.json()["strength"] == 60
        assert (await phone.post("/api/mobile/control", json=control)).status_code == 200
        changed = await phone.post(
            "/api/mobile/settings",
            json={
                **target,
                "group": "response",
                "value": {"preset": "custom", "max_wait_s": 30, "rolling_summary_s": 120},
            },
        )
        assert changed.status_code == 200, changed.text
        server_app.system_output.return_value = {"index": 18, "name": "Other output"}
        assert (
            await phone.post("/api/mobile/control", json={**control, "action": "resume"})
        ).status_code == 409
        assert len(calls) == 1
        server_app.system_output.return_value = {"index": 18, "name": "Headphones"}
        resumed = await phone.post("/api/mobile/control", json={**control, "action": "resume"})
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["meeting_id"] == target["meeting_id"]
        assert calls == [(0, "system", {"device_index": 18, "device_name": "Headphones"})] * 2
        assert (await phone.post("/api/mobile/control", json=control)).status_code == 409
        assert (
            await phone.put(
                "/api/mobile/transcript/99", json={**target, "text": "test", "expected_revision": 0}
            )
        ).status_code == 409
        app.state.pipeline._transcript.append(
            {"source_id": 1, "meeting_id": target["meeting_id"], "text": "original", "revision": 1}
        )
        result = await phone.put(
            "/api/mobile/transcript/1", json={**target, "text": "corrected", "expected_revision": 0}
        )
        assert result.status_code == 409, result.text
        assert app.state.pipeline.transcript()[-1]["text"] == "original"


@pytest.mark.asyncio
async def test_phone_archived_current_revision_persists_completed_analysis(monkeypatch, tmp_path):
    # Contract regression using supplied text and the real queue/store, not audio acceptance.
    import json

    from stream_filter.asr.engine import AsrEvent

    config = load_config()
    config["models_directory"] = str(REPO_ROOT / "models")
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    app = server_app.create_app(config, enable_summary=False)
    live, pipeline = app.state.live, app.state.pipeline
    monkeypatch.setattr(
        server_app, "system_output", AsyncMock(return_value={"index": 18, "name": "Headphones"})
    )
    monkeypatch.setattr(server_app, "validate_audio_source", lambda source: None)

    async def start(pid, name, source, offset=0, **options):
        live.selection = (pid, name, source)
        live.capture_options = options
        live.status.update(state="listening", run_id="test-text-only")

    async def stop(*, wait=True):
        live.status["state"] = "stopped"
        await live.on_finished()

    live.start, live.stop = start, stop
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8301"
        ) as local,
    ):
        assert (await local.post("/api/audio/live", json={"source": "system"})).status_code == 202
        await pipeline.push_asr_event(
            AsrEvent(kind="line", text="原句测试。", start=0, end=3, final_sentence=True)
        )
        await pipeline.finish_input()
        assert (await local.post("/api/audio/stop", json={})).status_code == 200
        mid = pipeline.current_meeting_id
        revised = "修订后的测试句子。"
        response = await local.put(
            f"/api/mobile/history/{mid}/transcript/1",
            json={"text": revised, "expected_revision": 0},
        )
        assert response.status_code == 200, response.text
        path = next((tmp_path / "meetings").rglob("transcript.json"))
        row = json.loads(path.read_text(encoding="utf-8"))["sentences"][0]
        assert row["text"] == "原句测试。" and row["revised"] == revised and row["revision"] == 1
        current = [
            item for item in row["decisions"] if item.get("source_revisions", {}).get("1") == 1
        ]
        assert current and current[-1]["text"] == revised
        exported = (await local.post(f"/api/mobile/history/{mid}/export", json={})).text
        assert str(current[-1]["density"]) in exported and "原稿已变化" in exported
