import sys
from pathlib import Path

import yaml

REPO_ROOT = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent.parent
)


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(root: Path | None = None) -> dict:
    """加载 default.yaml，再叠加 config/platform/<平台名>.yaml（存在时）。"""
    root = root or REPO_ROOT
    config = load_yaml(root / "config" / "default.yaml")
    platform_file = root / "config" / "platform" / f"{_platform_name()}.yaml"
    if platform_file.exists():
        config = deep_merge(config, load_yaml(platform_file))
    return config


def load_thresholds(root: Path | None = None) -> dict:
    root = root or REPO_ROOT
    return load_yaml(root / "config" / "thresholds.yaml")


def resolve(path: str, root: Path | None = None) -> Path:
    """配置里的相对路径一律相对仓库根目录解析。"""
    p = Path(path)
    return p if p.is_absolute() else (root or REPO_ROOT) / p


def _platform_name() -> str:
    import sys

    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
