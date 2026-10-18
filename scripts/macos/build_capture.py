import os
import platform
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def build_capture():
    directory = ROOT / "build/macos/audio"
    temporary = directory / "compiler-temp"
    temporary.mkdir(parents=True, exist_ok=True)
    output = directory / "capture"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-parse-as-library",
            "-O",
            "-target",
            f"{platform.machine()}-apple-macosx13.0",
            "-module-cache-path",
            str(directory / "modules"),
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
        env={**os.environ, "TMPDIR": str(temporary)},
        check=True,
    )
    subprocess.run(["codesign", "--force", "--sign", "-", str(output)], check=True)
    return output


if __name__ == "__main__":
    print(build_capture())
