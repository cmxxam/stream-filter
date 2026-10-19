from collections.abc import AsyncIterator
from typing import Protocol


class CaptureError(RuntimeError):
    pass


class CaptureInterrupted(CaptureError):
    pass


class AudioSource(Protocol):
    """16 kHz mono PCM16 little-endian and the existing capture lifecycle."""

    async def start(self) -> None: ...

    def chunks(self) -> AsyncIterator[bytes]: ...

    def request_stop(self) -> None: ...

    async def close(self) -> None: ...
