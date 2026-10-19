import asyncio
import sys

from stream_filter.platforms.base import AudioSource, CaptureError


def _audio_backend():
    if sys.platform != "darwin":
        raise CaptureError("软件声音监听目前仅支持 macOS")
    from stream_filter.platforms.macos import audio

    return audio


def validate_audio_source(source: str) -> None:
    if source == "system" and sys.platform != "win32":
        raise CaptureError("当前平台不支持 Windows 输出设备采集")
    if sys.platform == "win32" and source != "system":
        raise CaptureError("Windows 当前仅支持输出设备声音采集，不支持按应用或原生麦克风采集")


def create_audio_source(
    pid: int,
    *,
    microphone: bool = False,
    source: str = "application",
    device_index: int | None = None,
    device_name: str | None = None,
) -> AudioSource:
    if source == "system":
        validate_audio_source(source)
        from stream_filter.platforms.windows.audio import WindowsLoopbackSource

        return WindowsLoopbackSource(device_index, expected_output_name=device_name)
    return _audio_backend().SystemAudioSource(pid, microphone=microphone)


async def system_output(device_index: int | None) -> dict:
    validate_audio_source("system")
    from stream_filter.platforms.windows.audio import list_output_devices

    outputs = await asyncio.to_thread(list_output_devices)
    matches = [
        item
        for item in outputs
        if (item["is_default"] if device_index is None else item["index"] == device_index)
    ]
    if len(matches) != 1:
        raise ValueError("所选输出设备不可用，请刷新设备列表")
    if len(matches[0]["loopback_indices"]) != 1:
        raise CaptureError("所选输出设备没有唯一可用的 WASAPI 回环，请选择其他设备")
    return matches[0]


async def audio_applications() -> list[dict]:
    return await _audio_backend().applications()


async def audio_sources() -> dict:
    if sys.platform == "win32":
        from stream_filter.platforms.windows.audio import list_output_devices

        try:
            outputs = await asyncio.to_thread(list_output_devices)
        except (CaptureError, OSError) as error:
            return {
                "supported": False,
                "permission": "unavailable",
                "applications": [],
                "outputs": [],
                "capabilities": {"system": False, "application": False, "microphone": False},
                "error": str(error),
            }
        return {
            "supported": True,
            "permission": "not-required",
            "applications": [],
            "outputs": [
                {key: value for key, value in item.items() if key != "loopback_indices"}
                | {"available": len(item["loopback_indices"]) == 1}
                for item in outputs
            ],
            "capabilities": {"system": True, "application": False, "microphone": False},
        }
    if sys.platform != "darwin":
        return {"supported": False, "permission": "unavailable", "applications": []}
    backend = _audio_backend()
    backend.capture_helper()
    return {
        "supported": True,
        "permission": await backend.helper_command("--permission"),
        "microphone_permission": await backend.helper_command("--microphone-permission"),
        "applications": await backend.applications(),
    }


async def request_audio_permission() -> str:
    if sys.platform == "win32":
        return "not-required"
    return await _audio_backend().helper_command("--request-permission")
