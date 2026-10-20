import os
import platform
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def build_capture():
    directory = ROOT / "build/macos/audio"
    temporary = Path(
        os.environ.get("STREAM_FILTER_COMPILER_TEMP", str(directory / "compiler-temp"))
    )
    temporary.mkdir(parents=True, exist_ok=True)
    output = directory / "capture"
    sources = [
        ROOT / "desktop/macos/Capture.swift",
        ROOT / "desktop/macos/ProcessAudio.swift",
        ROOT / "desktop/macos/Capture-Info.plist",
        Path(__file__),
    ]
    if output.is_file() and all(output.stat().st_mtime >= s.stat().st_mtime for s in sources):
        print(f"capture 与源码一致，跳过重编: {output}")
        subprocess.run(["codesign", "--force", "--sign", "-", str(output)], check=True)
        return output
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
            "-target",
            f"{platform.machine()}-apple-macosx13.0",
            "-module-cache-path",
            str(temporary / "modules"),
            str(ROOT / "desktop/macos/Capture.swift"),
            str(ROOT / "desktop/macos/ProcessAudio.swift"),
            "-Xlinker",
            "-sectcreate",
            "-Xlinker",
            "__TEXT",
            "-Xlinker",
            "__info_plist",
            "-Xlinker",
            str(ROOT / "desktop/macos/Capture-Info.plist"),
            "-o",
            str(output),
        ],
        env=dict(os.environ),
        check=True,
    )
    subprocess.run(["codesign", "--force", "--sign", "-", str(output)], check=True)
    return output


if __name__ == "__main__":
    print(build_capture())
