import argparse
import shutil
from pathlib import Path

from huggingface_hub import hf_hub_download

VARIANTS = {
    "fp16": {
        "repo": "mizchi/laya-multilingual-onnx",
        "dir": "fp16",
    },
    "int8": {
        "repo": "Sharjeelbaig/laya-multilingual-onnx-int8",
        "dir": "int8",
    },
}
FILES = [
    ("model.onnx", "model.onnx"),
    ("rl_agent_config.json", "rl_agent_config.json"),
    ("tokenizer/tokenizer.json", "tokenizer.json"),
    ("tokenizer/tokenizer_config.json", "tokenizer_config.json"),
]


def main():
    parser = argparse.ArgumentParser(description="下载 Laya 决策模型到 models/<变体>/ 目录")
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="fp16")
    args = parser.parse_args()

    variant = VARIANTS[args.variant]
    models_dir = Path(__file__).resolve().parent.parent / "models" / variant["dir"]
    models_dir.mkdir(parents=True, exist_ok=True)

    for remote, local in FILES:
        target = models_dir / local
        if target.exists():
            print(f"已存在，跳过: {target}")
            continue
        downloaded = hf_hub_download(repo_id=variant["repo"], filename=remote)
        shutil.copyfile(downloaded, target)
        print(f"{remote} -> {target}")


if __name__ == "__main__":
    main()
