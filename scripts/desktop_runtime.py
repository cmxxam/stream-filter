import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import socket
import sys
from pathlib import Path

import uvicorn

from stream_filter.asr.contextual import contextual_model_id
from stream_filter.config import REPO_ROOT, load_config, load_user_env
from stream_filter.decision.cascade_router import LEARNING_ACTION_INSTRUCTIONS
from stream_filter.server.app import create_app, user_writable_models_root
from stream_filter.server.model_store import ModelStore
from stream_filter.server.pairing import PairingConnection


async def serve(args):
    load_user_env()
    frozen = getattr(sys, "frozen", False)
    root = Path(sys._MEIPASS) if frozen else REPO_ROOT
    config = load_config(root)
    if args.data_dir is not None:
        data_directory = args.data_dir.expanduser().resolve()
        config["meetings_directory"] = str(data_directory / "Meetings")
        config["asr"]["recording_directory"] = str(data_directory / "Recordings")
        config["preferences_directory"] = str(data_directory / "Preferences")
    config["asr"]["backend"] = "faster-whisper"
    config["asr"]["backend_policy"] = "localagreement"
    config["session"]["meeting_topics"] = dict(config["session"]["topics"])
    config["session"]["action_instructions"] = LEARNING_ACTION_INSTRUCTIONS
    config["session"]["profile"] = "learning"
    config["session"]["topics"] = {
        "课程内容": "当前视频中的知识讲解、实际操作步骤、制作方法、原理、示范、例题和学习要求"
    }
    config["asr"]["init_prompt"] = ""
    config["asr"]["live_backend"] = "zipformer"
    config["asr"]["live_chunk_s"] = 0.1
    download_root = user_writable_models_root() or REPO_ROOT
    models = ModelStore([download_root, root], download_root)
    model_id = contextual_model_id()
    config["asr"]["qwen3_model_dir"] = str(models.target_for(model_id))
    config["asr"]["qwen3_runtime"] = "mlx" if model_id == "qwen3-mlx" else "onnx"
    config["asr"]["zipformer_model_dir"] = str(models.target_for("zipformer"))
    if frozen:
        config["asr"]["backend"] = "faster-whisper"
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    if args.mode != "off":
        config["llm"]["provider"] = args.mode
    if args.model:
        config["llm"][args.mode]["model"] = args.model
    if args.ollama_url:
        config["llm"]["ollama"]["host"] = args.ollama_url
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    listener.bind((host, args.port))
    listener.listen()
    port = listener.getsockname()[1]
    app = create_app(
        config,
        enable_summary=args.mode != "off",
        pairing_connection=PairingConnection(host, port, "macos", "desktop", True),
    )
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
    logging.basicConfig(level=logging.INFO)
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("off", "api", "ollama"), default="off")
    parser.add_argument("--model")
    parser.add_argument("--ollama-url")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--lan", action="store_true", help="允许同一局域网的手机通过配对访问")
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    if args.mode == "off" and args.model:
        parser.error("关闭摘要时不能指定摘要模型")
    if not 0 <= args.port <= 65535:
        parser.error("端口必须在0到65535之间")
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
