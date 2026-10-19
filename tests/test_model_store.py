import tarfile
from pathlib import Path

import pytest

from stream_filter.server.model_store import CATALOG, ModelStore, assert_public_http_url


def test_public_url_check_accepts_public_http_and_https():
    assert_public_http_url("http://8.8.8.8/file.tar.bz2")
    assert_public_http_url("https://8.8.8.8/file.tar.bz2")


def test_public_url_check_rejects_non_http_scheme():
    with pytest.raises(ValueError, match="http/https"):
        assert_public_http_url("ftp://8.8.8.8/file.tar.bz2")


def test_public_url_check_rejects_loopback_and_private_hosts():
    for url in (
        "http://localhost/file",
        "http://127.0.0.1/file",
        "http://[::1]/file",
        "http://192.168.1.4/file",
        "http://10.1.2.3/file",
        "http://172.16.0.9/file",
        "http://169.254.1.1/file",
    ):
        with pytest.raises(ValueError, match="公网"):
            assert_public_http_url(url)


def build_archive(path: Path, files: dict[str, str], top: str = "wrapped-1.0"):
    with tarfile.open(path, "w:bz2") as tar:
        for name, content in files.items():
            member = tarfile.TarInfo(f"{top}/{name}")
            payload = content.encode()
            member.size = len(payload)
            tar.addfile(member, __import__("io").BytesIO(payload))


def test_tar_install_unpacks_stripping_top_level(tmp_path: Path):
    archive = tmp_path / "pkg.tar.bz2"
    build_archive(archive, {"model.int8.onnx": "weights", "tokens.txt": "a\nb"})
    store = ModelStore(search_roots=[tmp_path], download_root=tmp_path)
    entry = dict(
        CATALOG["sensevoice"],
        url="",
        target="custom",
        required_files=["model.int8.onnx", "tokens.txt"],
    )
    CATALOG["custom"] = entry
    try:
        store._extract_tar(archive, tmp_path / "custom", strip_levels=1)
        assert (tmp_path / "custom/model.int8.onnx").read_text() == "weights"
        assert store.installed("custom") is True
    finally:
        del CATALOG["custom"]


def test_installed_false_when_required_file_missing(tmp_path: Path):
    store = ModelStore(search_roots=[tmp_path], download_root=tmp_path)
    assert store.installed("sensevoice") is False
    assert (
        next(entry for entry in store.catalog() if entry["id"] == "sensevoice")["installed"]
        is False
    )


async def test_download_rejects_unknown_and_installed(tmp_path: Path):
    store = ModelStore(search_roots=[tmp_path], download_root=tmp_path)
    with pytest.raises(KeyError):
        await store.download("sensevoice-nope")
    (tmp_path / "models/asr/sensevoice").mkdir(parents=True)
    for name in CATALOG["sensevoice"]["required_files"]:
        (tmp_path / "models/asr/sensevoice" / name).write_bytes(b"x")
    assert await store.download("sensevoice") == {
        "model": "sensevoice",
        "state": "already_installed",
    }


def test_custom_download_directory_retains_existing_model_search(tmp_path):
    original = tmp_path / "repository"
    selected = tmp_path / "chosen model folder"
    store = ModelStore([original], original, models_directory=selected)
    whisper = original / CATALOG["faster-whisper-small"]["target"]
    whisper.mkdir(parents=True)
    for name in CATALOG["faster-whisper-small"]["required_files"]:
        (whisper / name).write_bytes(b"existing")
    assert store.target_for("qwen3") == selected / "asr/qwen3"
    assert store.installed("faster-whisper-small")
    assert store.target_for("faster-whisper-small") == whisper
    chosen_whisper = selected / "asr/whisper-small"
    chosen_whisper.mkdir(parents=True)
    for name in CATALOG["faster-whisper-small"]["required_files"]:
        (chosen_whisper / name).write_bytes(b"chosen")
    assert store.target_for("faster-whisper-small") == chosen_whisper


def test_legacy_download_layout_is_unchanged(tmp_path):
    store = ModelStore([tmp_path], tmp_path)
    assert store.models_directory == tmp_path / "models"
    assert store.target_for("qwen3") == tmp_path / "models/asr/qwen3"


async def test_download_writes_to_selected_directory_without_network(monkeypatch, tmp_path):
    selected = tmp_path / "chosen"
    store = ModelStore([tmp_path / "old"], tmp_path / "old", models_directory=selected)

    def local_download(entry, target):
        assert target == selected / "asr/qwen3-1.7b"
        for name in entry["required_files"]:
            output = target / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"local-test-fixture")

    monkeypatch.setattr(store, "_download_huggingface", local_download)
    await store.download("qwen3-recheck")
    await store.wait()
    assert store.progress["state"] == "done"
    assert store.installed("qwen3-recheck")
    assert not (tmp_path / "old").exists()
