from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.platforms import factory
from stream_filter.server import app as server_app

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (REPO_ROOT / "models/fp16/model.onnx").is_file(), reason="需要已有 Laya"
    ),
]


@pytest.mark.parametrize("platform", ["darwin", "win32"])
async def test_live_start_and_scope_preserve_mac_and_use_windows_device_fields(
    monkeypatch, tmp_path, platform
):
    config = load_config()
    config["models_directory"] = str(REPO_ROOT / "models")
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    app = server_app.create_app(config, enable_summary=False)
    monkeypatch.setattr(factory, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(
        server_app, "audio_applications", AsyncMock(return_value=[{"pid": 123, "name": "Browser"}])
    )
    outputs = AsyncMock(return_value={"index": 18, "name": "Headphones"})
    monkeypatch.setattr(server_app, "system_output", outputs)
    live = app.state.live
    live.start = AsyncMock()
    live.switch = Mock()
    body = {"source": "system"} if platform == "win32" else {"pid": 123}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        response = await client.post("/api/audio/live", json=body)
        assert response.status_code == 202, response.text
        expected = {"device_index": 18, "device_name": "Headphones"} if platform == "win32" else {}
        live.start.assert_awaited_once_with(
            0 if platform == "win32" else 123,
            "Headphones" if platform == "win32" else "Browser",
            "system" if platform == "win32" else "application",
            offset=0,
            **expected,
        )
        live.status["state"] = "listening"
        switched = await client.post("/api/audio/scope", json=body)
        assert switched.status_code == 202, switched.text
        live.switch.assert_called_once_with(
            0 if platform == "win32" else 123,
            "Headphones" if platform == "win32" else "Browser",
            "system" if platform == "win32" else "application",
            **expected,
        )
        if platform == "darwin":
            outputs.assert_not_awaited()
        else:
            assert outputs.await_args.args == (None,)
        invalid = await client.post(
            "/api/audio/live", json={"source": "system", "device_index": True}
        )
        assert invalid.status_code == 422
