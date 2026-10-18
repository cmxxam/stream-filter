from types import SimpleNamespace

import httpx
import pytest

from stream_filter.config import REPO_ROOT, data_root, load_config
from stream_filter.platforms.windows import models as windows_models
from stream_filter.server.app import create_app

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (REPO_ROOT / "models/fp16/model.onnx").is_file(), reason="需要已有 Laya 权重构造服务"
    ),
]


@pytest.mark.parametrize("windows", [False, True])
async def test_model_roots_preserve_legacy_contract_and_windows_override(
    monkeypatch, tmp_path, windows
):
    config = load_config()
    config.pop("models_directory", None)
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    options = {}
    if windows:
        monkeypatch.setattr(windows_models, "sys", SimpleNamespace(platform="win32"))
        config["models_directory"] = str(tmp_path / "selected")
        options["model_store"] = windows_models.create_model_store(tmp_path / "selected")
    app = create_app(config, enable_summary=False, **options)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        roots_response = await client.get("/api/data-roots")
        catalog_response = await client.get("/api/models")
    assert roots_response.status_code == catalog_response.status_code == 200
    roots = roots_response.json()
    catalog = catalog_response.json()
    expected_root = tmp_path / "selected" if windows else data_root("Models")
    expected_download = tmp_path / "selected" if windows else data_root("Models") / "models"
    assert roots["models"] == str(expected_root)
    assert catalog["download_directory"] == str(expected_download)
    assert roots["meetings"] == str(tmp_path / "meetings")
    assert config["asr"]["live_backend"] == "qwen3"
    assert config["decision"]["model_path"] == str(REPO_ROOT / "models/fp16/model.onnx")
