import runpy
import sys
from types import SimpleNamespace

import pytest

from stream_filter.config import REPO_ROOT
from stream_filter.platforms.windows import models as windows_models
from stream_filter.server.model_store import CATALOG, ModelStore, assert_public_http_url


@pytest.mark.parametrize("selection", ["default", "config", "command"])
def test_windows_launcher_selects_model_directory_without_changing_asr(
    monkeypatch, tmp_path, selection
):
    namespace = runpy.run_path(str(REPO_ROOT / "scripts/windows/serve.py"))
    config = {"asr": {"live_backend": "qwen3"}}
    args = ["serve.py", "--data-dir", str(tmp_path / "data")]
    expected = REPO_ROOT / "models"
    if selection in {"config", "command"}:
        config["models_directory"] = str(tmp_path / "configured")
        expected = tmp_path / "configured"
    if selection == "command":
        args.extend(["--models-dir", str(tmp_path / "chosen with spaces")])
        expected = tmp_path / "chosen with spaces"
    monkeypatch.setattr(sys, "argv", args)
    captured = {}
    selected_store = object()
    entry = namespace["main"]
    entry.__globals__.update(
        load_user_env=lambda: None,
        load_config=lambda: config,
        create_model_store=lambda directory: captured.update(directory=directory) or selected_store,
        create_app=lambda value, *, model_store: (
            captured.update(config=value, model_store=model_store) or object()
        ),
        uvicorn=SimpleNamespace(run=lambda *args, **kwargs: None),
        sys=SimpleNamespace(platform="win32"),
    )
    entry()
    assert captured["config"]["models_directory"] == str(expected.resolve())
    assert config["asr"]["live_backend"] == "qwen3"
    assert captured["directory"] == expected.resolve()
    assert captured["model_store"] is selected_store


def fake_dns(monkeypatch, address):
    monkeypatch.setattr(
        "stream_filter.server.model_store.socket.getaddrinfo",
        lambda *args, **kwargs: [(2, 1, 6, "", (address, 443))],
    )


@pytest.mark.parametrize("model_id", ["campplus", "qwen3", "sensevoice"])
def test_only_windows_policy_accepts_catalog_proxy(monkeypatch, model_id):
    fake_dns(monkeypatch, "198.18.0.41")
    url = CATALOG[model_id]["url"]
    with pytest.raises(ValueError, match="不是公网地址"):
        assert_public_http_url(url)
    windows_models.validate_model_url(url)


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "192.168.1.4", "10.0.0.1", "169.254.1.1", "::1", "198.19.0.1"]
)
def test_windows_policy_rejects_other_private_addresses(monkeypatch, address):
    fake_dns(monkeypatch, address)
    with pytest.raises(ValueError, match="不是公网地址"):
        windows_models.validate_model_url(CATALOG["campplus"]["url"])


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/model.onnx",
        "https://github.com/another/repository/model.onnx",
        CATALOG["campplus"]["url"] + "?untrusted=1",
        CATALOG["campplus"]["url"].replace("https:", "http:"),
    ],
)
def test_windows_policy_requires_exact_catalog_url(monkeypatch, url):
    fake_dns(monkeypatch, "198.18.0.41")
    with pytest.raises(ValueError, match="不是公网地址"):
        windows_models.validate_model_url(url)


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("model_id", ["campplus", "qwen3"])
def test_download_entry_preserves_default_policy(monkeypatch, tmp_path, windows, model_id):
    monkeypatch.setattr(windows_models, "sys", SimpleNamespace(platform="win32"))
    store = (
        windows_models.create_model_store(tmp_path) if windows else ModelStore([tmp_path], tmp_path)
    )
    fake_dns(monkeypatch, "198.18.0.41")

    def network_boundary(*args, **kwargs):
        raise RuntimeError("reached mocked network boundary")

    monkeypatch.setattr("stream_filter.server.model_store.httpx.stream", network_boundary)
    entry = CATALOG[model_id]
    download = store._download_file if model_id == "campplus" else store._download_tar
    error_type = RuntimeError if windows else ValueError
    message = "mocked network boundary" if windows else "不是公网地址"
    with pytest.raises(error_type, match=message):
        download(entry, tmp_path / "target")


@pytest.mark.parametrize("windows", [False, True])
def test_preflight_is_only_enabled_by_windows_entry(monkeypatch, tmp_path, windows):
    monkeypatch.setattr(windows_models, "sys", SimpleNamespace(platform="win32"))
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"not a directory")
    store = (
        windows_models.create_model_store(blocked) if windows else ModelStore([tmp_path], blocked)
    )

    def downloader(*args):
        raise RuntimeError("reached legacy downloader without preflight")

    monkeypatch.setattr(store, "_download_huggingface", downloader)
    message = "模型下载目录不可写" if windows else "legacy downloader without preflight"
    with pytest.raises(RuntimeError, match=message):
        store._install("qwen3-recheck")


def test_windows_store_rejects_macos_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(windows_models, "sys", SimpleNamespace(platform="darwin"))
    with pytest.raises(RuntimeError, match="仅供 Windows"):
        windows_models.create_model_store(tmp_path)
