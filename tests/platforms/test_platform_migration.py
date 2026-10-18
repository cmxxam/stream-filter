import runpy
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest

from stream_filter.config import REPO_ROOT
from stream_filter.platforms import factory
from stream_filter.platforms.base import CaptureError


async def test_unsupported_platform_keeps_sources_contract(monkeypatch):
    monkeypatch.setattr(factory, "sys", SimpleNamespace(platform="linux"))
    assert await factory.audio_sources() == {
        "supported": False,
        "permission": "unavailable",
        "applications": [],
    }
    with pytest.raises(CaptureError, match="仅支持 macOS"):
        factory.create_audio_source(123)
    with pytest.raises(CaptureError, match="仅支持 macOS"):
        await factory.request_audio_permission()


async def test_mac_dispatch_preserves_source_and_permission_contract(monkeypatch):
    monkeypatch.setattr(factory, "sys", SimpleNamespace(platform="darwin"))
    from stream_filter.platforms.macos import audio

    calls = []
    native_source = object()
    monkeypatch.setattr(audio, "capture_helper", lambda: calls.append("helper"))
    monkeypatch.setattr(
        audio, "helper_command", AsyncMock(side_effect=["on-start", "granted", "ok"])
    )
    monkeypatch.setattr(
        audio, "applications", AsyncMock(return_value=[{"pid": 123, "name": "Video"}])
    )
    monkeypatch.setattr(
        audio,
        "SystemAudioSource",
        lambda pid, *, microphone: calls.append((pid, microphone)) or native_source,
    )
    assert factory.create_audio_source(123, microphone=True) is native_source
    assert await factory.audio_sources() == {
        "supported": True,
        "permission": "on-start",
        "microphone_permission": "granted",
        "applications": [{"pid": 123, "name": "Video"}],
    }
    assert await factory.request_audio_permission() == "ok"
    assert calls == [(123, True), "helper"]
    assert [call.args[0] for call in audio.helper_command.await_args_list] == [
        "--permission",
        "--microphone-permission",
        "--request-permission",
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="核对 Windows 不加载原生 MLX")
def test_common_service_import_does_not_load_native_mlx_on_windows():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import stream_filter.server.app; "
            "assert not any(n == 'mlx' or n.startswith('mlx.') or n == 'mlx_audio' "
            "or n.startswith('mlx_audio.') for n in sys.modules)",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stderr


def test_moved_build_scripts_still_locate_repository(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts/macos"))
    capture = runpy.run_path(str(REPO_ROOT / "scripts/macos/build_capture.py"))
    app = runpy.run_path(str(REPO_ROOT / "scripts/macos/build_app.py"))
    assert capture["ROOT"] == app["ROOT"] == REPO_ROOT
    assert app["BUILD"] == REPO_ROOT / "build/macos/desktop"


def test_moved_capture_helper_resolves_new_build_path(monkeypatch, tmp_path):
    from stream_filter.platforms.macos import audio

    helper = tmp_path / "build/macos/audio/capture"
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"helper-path-fixture")
    helper.chmod(0o755)
    monkeypatch.setattr(audio, "sys", SimpleNamespace(platform="darwin", frozen=False))
    monkeypatch.setattr(audio, "REPO_ROOT", tmp_path)
    assert audio.capture_helper() == helper


def test_extracted_qwen_retains_input_and_token_limit():
    from stream_filter.platforms.macos.qwen3 import generate

    seen = {}

    def decode(samples, **kwargs):
        seen.update(samples=samples, **kwargs)
        return SimpleNamespace(generation_tokens=4, text="测试")

    model = SimpleNamespace(generate=decode)
    result = generate(model, [0, 1], language="zh", hint="背景")
    assert result.text == "测试"
    assert seen["samples"].dtype == np.float32
    assert {k: v for k, v in seen.items() if k != "samples"} == {
        "language": "zh",
        "system_prompt": "背景",
        "max_tokens": 512,
        "temperature": 0.0,
    }
    model.generate = lambda *args, **kwargs: SimpleNamespace(generation_tokens=512)
    with pytest.raises(RuntimeError, match="长度上限"):
        generate(model, [], language=None, hint="")
