"""Windows local development service without changing recognition preferences."""

import argparse
import sys
from pathlib import Path

import uvicorn

from stream_filter.config import REPO_ROOT, load_config, load_user_env
from stream_filter.server.app import create_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8301)
    parser.add_argument(
        "--data-dir", type=Path, default=REPO_ROOT / ".local/platforms/windows/data"
    )
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("此入口用于 Windows；其他平台使用其对应启动方式")
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1 到 65535 之间")
    load_user_env()
    config = load_config()
    data = args.data_dir.expanduser().resolve()
    config["meetings_directory"] = str(data / "Meetings")
    config["asr"]["recording_directory"] = str(data / "Recordings")
    config["subtitle_workdir"] = str(data / "Subtitles")
    print(f"SOURCE_ROOT={REPO_ROOT}", flush=True)
    print(f"DATA_ROOT={data}", flush=True)
    uvicorn.run(create_app(config), host="127.0.0.1", port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
