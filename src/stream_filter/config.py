import os
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv, set_key

REPO_ROOT = (
    Path(sys._MEIPASS)
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent.parent
)


def load_user_env(path: Path | None = None) -> None:
    """读取 ~/.stream-filter.env（KEY=VALUE 每行一条）注入环境变量，已有变量不覆盖。

    桌面应用与开发服务共用这一个入口，密钥不进代码与配置文件。
    """
    env_file = path or Path.home() / ".stream-filter.env"
    if not env_file.is_file():
        return
    load_dotenv(env_file, override=False, interpolate=False)


def save_user_env_value(key: str, value: str, path: Path | None = None) -> None:
    """把单个键值写回 ~/.stream-filter.env，保留其余行；同时更新当前进程环境。"""
    env_file = path or Path.home() / ".stream-filter.env"
    if "\n" in value or "\r" in value:
        raise ValueError("密钥不能包含换行")
    env_file.touch(mode=0o600, exist_ok=True)
    env_file.chmod(0o600)
    set_key(env_file, key, value, quote_mode="always")
    os.environ[key] = value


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


def data_root(sub: str = "") -> Path:
    """用户可见数据根目录：Models、Meetings、Recordings、Subtitles 都在其下。

    各平台均落在用户主目录的 Documents 下（Windows 同样是 %USERPROFILE%/Documents），
    全部用户数据路径统一从这里派生，避免散落多处后只改一处。
    """
    root = Path.home() / "Documents" / "Stream Filter"
    return root / sub if sub else root


def _platform_name() -> str:
    import sys

    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
