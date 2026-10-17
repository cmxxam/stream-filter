import sys
from pathlib import Path

import pytest

from stream_filter.asr.system_audio import applications, capture_helper, helper_command


@pytest.mark.skipif(
    sys.platform != "darwin"
    or not (Path(__file__).resolve().parents[1] / "build/macos-audio/capture").is_file(),
    reason="需要真实 macOS 系统接口及已构建的捕获组件",
)
async def test_native_permission_and_application_listing():
    helper = capture_helper()
    assert helper.is_file()
    permission = await helper_command("--permission")
    assert permission == "on-start"
    microphone = await helper_command("--microphone-permission")
    assert microphone in {"granted", "required", "denied"}
    listing = await applications()
    assert listing
    assert all(item["pid"] > 0 and item["name"] for item in listing)
    assert len({item["pid"] for item in listing}) == len(listing)
