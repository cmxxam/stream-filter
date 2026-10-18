import sys

from stream_filter.platforms.base import AudioSource, CaptureError


def _audio_backend():
    if sys.platform != "darwin":
        raise CaptureError("软件声音监听目前仅支持 macOS")
    from stream_filter.platforms.macos import audio

    return audio


def create_audio_source(pid: int, *, microphone: bool = False) -> AudioSource:
    return _audio_backend().SystemAudioSource(pid, microphone=microphone)


async def audio_applications() -> list[dict]:
    return await _audio_backend().applications()


async def audio_sources() -> dict:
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
    return await _audio_backend().helper_command("--request-permission")
