import argparse
import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build/desktop"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse-runtime", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise RuntimeError("macOS 应用构建需要 macOS")
    BUILD.mkdir(parents=True, exist_ok=True)
    encoder = Path(
        snapshot_download(
            "Systran/faster-whisper-small",
            local_files_only=True,
            allow_patterns=["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"],
        )
    )
    decoder = Path.home() / ".cache/whisper/small.pt"
    if not decoder.is_file():
        raise FileNotFoundError("缺少 Whisper small.pt 模型")
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "StreamFilterRuntime",
        "--distpath",
        str(BUILD / "runtime"),
        "--workpath",
        str(BUILD / "work"),
        "--specpath",
        str(BUILD),
        "--paths",
        str(ROOT / "src"),
        "--add-data",
        f"{ROOT / 'config'}:config",
        "--add-data",
        f"{ROOT / 'src/stream_filter/server/static'}:stream_filter/server/static",
        "--add-data",
        f"{ROOT / 'models/fp16'}:models/fp16",
        "--add-data",
        f"{encoder}:models/asr/encoder",
        "--add-data",
        f"{decoder}:models/asr",
        "--hidden-import",
        "tiktoken_ext.openai_public",
    ]
    for package in (
        "whisperlivekit",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "tokenizers",
        "opencc",
        "uvicorn",
        "qrcode",
        "soundfile",
    ):
        command.extend(["--collect-all", package])
    command.append(str(ROOT / "scripts/desktop_runtime.py"))
    if args.reuse_runtime:
        if not (BUILD / "runtime/StreamFilterRuntime/StreamFilterRuntime").is_file():
            raise FileNotFoundError("尚未构建应用运行环境")
    else:
        subprocess.run(command, cwd=ROOT, check=True)
    app = BUILD / "Stream Filter.app"
    if app.exists():
        shutil.rmtree(app)
    executable = app / "Contents/MacOS/StreamFilter"
    executable.parent.mkdir(parents=True, exist_ok=True)
    resources = app / "Contents/Resources"
    resources.mkdir(exist_ok=True)
    shutil.copytree(
        BUILD / "runtime/StreamFilterRuntime", resources / "Runtime", dirs_exist_ok=True
    )
    shutil.copytree(
        ROOT / "src/stream_filter/server/static",
        resources / "Runtime/_internal/stream_filter/server/static",
        dirs_exist_ok=True,
    )
    temp = BUILD / "compiler-temp"
    temp.mkdir(exist_ok=True)
    environment = {
        **os.environ,
        "TMPDIR": str(temp),
        "CLANG_MODULE_CACHE_PATH": str(temp / "modules"),
    }
    sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-parse-as-library",
            "-O",
            "-sdk",
            sdk,
            "-target",
            f"{platform.machine()}-apple-macosx13.0",
            "-module-cache-path",
            str(temp / "modules"),
            str(ROOT / "desktop/macos/App.swift"),
            "-o",
            str(executable),
        ],
        env=environment,
        check=True,
    )
    info = {
        "CFBundleExecutable": "StreamFilter",
        "CFBundleIdentifier": "org.streamfilter.desktop",
        "CFBundleName": "Stream Filter",
        "CFBundleDisplayName": "Stream Filter",
        "CFBundleVersion": "2",
        "CFBundleShortVersionString": "0.2.0",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "13.0",
        "NSMicrophoneUsageDescription": "用于实时转写会议音频。",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    with (app / "Contents/Info.plist").open("wb") as handle:
        plistlib.dump(info, handle)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    print(app)


if __name__ == "__main__":
    main()
