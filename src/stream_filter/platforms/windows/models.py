"""Windows model download directory and local proxy compatibility."""

import ipaddress
import sys
import tempfile
from pathlib import Path

from stream_filter.config import REPO_ROOT, data_root
from stream_filter.server.model_store import CATALOG, ModelStore, assert_public_http_url

_DOWNLOAD_URLS = frozenset(entry["url"] for entry in CATALOG.values() if "url" in entry)
_PROXY_NETWORK = ipaddress.ip_network("198.18.0.0/16")


def validate_model_url(url: str) -> None:
    trusted = url.startswith("https://") and url in _DOWNLOAD_URLS
    assert_public_http_url(
        url, allow_address=(lambda address: address in _PROXY_NETWORK) if trusted else None
    )


def check_download_directory(directory: Path) -> None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory):
            pass
    except OSError as error:
        raise RuntimeError(
            f"模型下载目录不可写：{directory}。请更换下载目录。原因：{error}"
        ) from error


def create_model_store(directory: Path) -> ModelStore:
    if sys.platform != "win32":
        raise RuntimeError("此模型下载策略仅供 Windows 入口使用")
    legacy_root = data_root("Models")
    return ModelStore(
        [legacy_root, REPO_ROOT],
        legacy_root,
        models_directory=directory,
        url_validator=validate_model_url,
        download_preflight=check_download_directory,
    )
