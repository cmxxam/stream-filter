import argparse
import asyncio
import json
import os
import socket
import sys
from pathlib import Path

import uvicorn

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.server.app import create_app


async def serve(args):
    frozen = getattr(sys, "frozen", False)
    root = Path(sys._MEIPASS) if frozen else REPO_ROOT
    config = load_config(root)
    if frozen:
        for name in ("model_path", "tokenizer_path", "config_path"):
            config["decision"][name] = str(root / config["decision"][name])
        config["asr"]["backend"] = "faster-whisper"
        config["asr"]["encoder_model_path"] = str(root / "models/asr/encoder")
        config["asr"]["decoder_model_path"] = str(root / "models/asr/small.pt")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    if args.mode != "off":
        config["llm"]["provider"] = args.mode
    if args.model:
        config["llm"][args.mode]["model"] = args.model
    if args.ollama_url:
        config["llm"]["ollama"]["host"] = args.ollama_url
    app = create_app(config, enable_summary=args.mode != "off")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_level="info",
            proxy_headers=False,
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(120):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("应用服务启动失败")
                await asyncio.sleep(0.05)
        print("STREAM_FILTER_READY " + json.dumps({"url": f"http://127.0.0.1:{port}"}), flush=True)
        await task
    finally:
        server.should_exit = True
        await task
        listener.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("off", "api", "ollama"), default="off")
    parser.add_argument("--model")
    parser.add_argument("--ollama-url")
    args = parser.parse_args()
    if args.mode == "off" and args.model:
        parser.error("关闭摘要时不能指定摘要模型")
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
