"""Windows local development service without changing recognition preferences."""

import argparse
import sys
from pathlib import Path

import uvicorn

from stream_filter.config import REPO_ROOT, load_config, load_user_env
from stream_filter.platforms.windows.meeting_map import WindowsMeetingMap
from stream_filter.platforms.windows.models import create_model_store
from stream_filter.server.app import create_app
from stream_filter.server.pairing import PairingConnection


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8301)
    parser.add_argument("--lan", action="store_true", help="显式启用局域网手机连接；默认仅本机")
    parser.add_argument(
        "--data-dir", type=Path, default=REPO_ROOT / ".local/platforms/windows/data"
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=None,
        help="模型下载目录，默认使用配置中的 models_directory 或仓库 models/",
    )
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("此入口用于 Windows；其他平台使用其对应启动方式")
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")
    load_user_env()
    config = load_config()
    data = args.data_dir.expanduser().resolve()
    models = args.models_dir or Path(config.get("models_directory", REPO_ROOT / "models"))
    config["models_directory"] = str(models.expanduser().resolve())
    config["meetings_directory"] = str(data / "Meetings")
    config["asr"]["recording_directory"] = str(data / "Recordings")
    config["subtitle_workdir"] = str(data / "Subtitles")
    config["preferences_directory"] = str(data / "Preferences")
    print(f"SOURCE_ROOT={REPO_ROOT}", flush=True)
    print(f"DATA_ROOT={data}", flush=True)
    print(f"MODELS_ROOT={config['models_directory']}", flush=True)
    model_store = create_model_store(Path(config["models_directory"]))
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    uvicorn.run(
        create_app(
            config,
            model_store=model_store,
            wait_for_pause=False,
            meeting_map=WindowsMeetingMap(config),
            pairing_connection=PairingConnection(
                host, args.port, "windows", "windows-source", guard_invitations=True
            ),
        ),
        host=host,
        port=args.port,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
