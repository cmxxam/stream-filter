import argparse
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from build_capture import build_capture
from huggingface_hub import snapshot_download

from stream_filter.config import load_yaml

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "build/macos/desktop"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse-runtime", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=BUILD)
    parser.add_argument("--laya-model-dir", type=Path, default=ROOT / "models/fp16")
    parser.add_argument(
        "--bundle-models",
        action="store_true",
        help="额外捆绑识别与录音对照模型（默认不捆绑，运行后由软件内模型管理下载）",
    )
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise RuntimeError("macOS 应用构建需要 macOS")
    release = load_yaml(ROOT / "config/release.yaml")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if release["version"] != project["version"]:
        raise ValueError("发布版本与项目版本不一致")
    capture = build_capture()
    BUILD.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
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
        "--additional-hooks-dir",
        str(ROOT / "scripts/pyinstaller_hooks"),
        "--add-data",
        f"{ROOT / 'config'}:config",
        "--add-data",
        f"{ROOT / 'src/stream_filter/server/static'}:stream_filter/server/static",
        "--add-data",
        f"{ROOT / 'docs/user-guide.md'}:help",
        "--add-data",
        f"{ROOT / 'docs/components.md'}:help",
        "--add-data",
        f"{ROOT / 'docs/user-changes.md'}:help",
        "--add-data",
        f"{args.laya_model_dir.resolve()}:models/fp16",
        "--hidden-import",
        "tiktoken_ext.openai_public",
        # WhisperLiveKit 在模块初始化时依赖 torch。
    ]
    if args.bundle_models:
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
        command.extend(
            [
                "--add-data",
                f"{encoder}:models/asr/encoder",
                "--add-data",
                f"{decoder}:models/asr",
                "--add-data",
                f"{ROOT / 'models/asr/sensevoice'}:models/asr/sensevoice",
                "--add-data",
                f"{ROOT / 'models/asr/campplus/campplus.onnx'}:models/asr/campplus",
            ]
        )
    for package in (
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "tokenizers",
        "opencc",
        "uvicorn",
        "qrcode",
        "soundfile",
        "sherpa_onnx",
        "yt_dlp",
        "srt",
    ):
        command.extend(["--collect-all", package])
    if platform.machine() == "arm64":
        if args.bundle_models:
            mlx_model = snapshot_download(
                "mlx-community/whisper-small-mlx",
                local_files_only=True,
                allow_patterns=["config.json", "weights.safetensors", "weights.npz"],
            )
            command.extend(["--add-data", f"{mlx_model}:models/asr/mlx"])
        for package in ("mlx", "mlx_whisper"):
            command.extend(["--collect-all", package])
        command.extend(
            [
                "--collect-all",
                "mlx_audio",
                "--copy-metadata",
                "mlx-audio",
                "--copy-metadata",
                "transformers",
            ]
        )
        command.extend(
            [
                "--hidden-import",
                "mlx_audio.stt.models.qwen3_asr",
                "--hidden-import",
                "transformers.models.qwen2.tokenization_qwen2",
                "--hidden-import",
                "transformers.models.whisper.feature_extraction_whisper",
            ]
        )
    command.append(str(ROOT / "scripts/desktop_runtime.py"))
    if args.reuse_runtime:
        if not (BUILD / "runtime/StreamFilterRuntime/StreamFilterRuntime").is_file():
            raise FileNotFoundError("尚未构建应用运行环境")
    else:
        subprocess.run(command, cwd=ROOT, check=True)
    app = args.output_dir.expanduser().resolve() / "Stream Filter.app"
    if app.exists():
        shutil.rmtree(app)
    executable = app / "Contents/MacOS/StreamFilter"
    executable.parent.mkdir(parents=True, exist_ok=True)
    resources = app / "Contents/Resources"
    resources.mkdir(exist_ok=True)
    shutil.copytree(
        BUILD / "runtime/StreamFilterRuntime",
        resources / "Runtime",
        dirs_exist_ok=True,
        symlinks=True,
    )
    shutil.copy2(capture, resources / "Runtime/capture")
    shutil.copytree(
        ROOT / "src/stream_filter/server/static",
        resources / "Runtime/_internal/stream_filter/server/static",
        dirs_exist_ok=True,
    )
    help_directory = resources / "Runtime/_internal/help"
    if help_directory.exists():
        shutil.rmtree(help_directory)
    help_directory.mkdir()
    for filename in ("user-guide.md", "components.md", "user-changes.md"):
        shutil.copy2(ROOT / "docs" / filename, help_directory / filename)
    temp = Path(os.environ.get("STREAM_FILTER_COMPILER_TEMP", str(BUILD / "compiler-temp")))
    temp.mkdir(exist_ok=True)
    environment = {
        **os.environ,
        "CLANG_MODULE_CACHE_PATH": str(temp / "modules"),
    }
    sdk = subprocess.check_output(["xcrun", "--show-sdk-path"], text=True).strip()
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-parse-as-library",
            "-O",
            "-file-prefix-map",
            f"{ROOT}=.",
            "-debug-prefix-map",
            f"{ROOT}=.",
            "-sdk",
            sdk,
            "-target",
            f"{platform.machine()}-apple-macosx14.2",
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
        "CFBundleVersion": str(release["build"]),
        "CFBundleShortVersionString": release["version"],
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "14.2",
        "NSMicrophoneUsageDescription": "用于实时转写会议音频。",
        "NSAudioCaptureUsageDescription": "仅录制你选定软件或浏览器播放的声音，用于实时会议转写。",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    with (app / "Contents/Info.plist").open("wb") as handle:
        plistlib.dump(info, handle)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    print(app)


if __name__ == "__main__":
    main()
