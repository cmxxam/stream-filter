import asyncio
import json
import logging
import os
import sys
from collections import deque
from pathlib import Path


class CaptureError(RuntimeError):
    pass


class CaptureInterrupted(CaptureError):
    pass


def capture_helper() -> Path:
    if sys.platform != "darwin":
        raise CaptureError("软件声音监听目前仅支持 macOS")
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).parent / "capture"
    else:
        path = Path(__file__).resolve().parents[3] / "build/macos-audio/capture"
    if not path.is_file() or not os.access(path, os.X_OK):
        raise CaptureError("声音录制组件缺失，请重新安装完整软件后再试；已保存的会议不受影响。")
    return path


async def helper_command(argument: str) -> str:
    process = await asyncio.create_subprocess_exec(
        str(capture_helper()),
        argument,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(20):
            output, error = await process.communicate()
        if process.returncode:
            raise CaptureError(error.decode().strip())
        return output.decode().strip()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def applications() -> list[dict]:
    return json.loads(await helper_command("--applications"))


class SystemAudioSource:
    def __init__(self, pid: int, *, microphone: bool = False):
        self.pid = pid
        self.microphone = microphone
        self.process = None
        self.messages = deque(maxlen=32)
        self.ready = asyncio.Event()
        self.started = False
        self.reader = None

    async def start(self):
        self.process = await asyncio.create_subprocess_exec(
            str(capture_helper()),
            *(["--microphone"] if self.microphone else ["--pid", str(self.pid)]),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.reader = asyncio.create_task(self._diagnostics())
        try:
            async with asyncio.timeout(120):
                await self.ready.wait()
        except TimeoutError as error:
            name = "麦克风" if self.microphone else "电脑声音"
            raise CaptureError(f"{name}启动超时，请完成系统录制授权后重新开始") from error
        if not self.started:
            await self.process.wait()
            raise RuntimeError("".join(self.messages).strip() or "系统声音启动失败")

    async def _diagnostics(self):
        try:
            async for line in self.process.stderr:
                message = line.decode()
                logging.getLogger(__name__).info("声音组件：%s", message.strip())
                if not message.startswith("CAPTURE_"):
                    self.messages.append(message)
                if message.strip() == "CAPTURE_STARTED":
                    self.started = True
                    self.ready.set()
        finally:
            self.ready.set()

    async def chunks(self):
        pending = b""
        while True:
            chunk = await self.process.stdout.read(3200)
            if not chunk:
                break
            pending += chunk
            while len(pending) >= 3200:
                yield pending[:3200]
                pending = pending[3200:]
        code = await self.process.wait()
        await self.reader
        if len(pending) % 2:
            raise ValueError("系统声音结束于不完整 PCM16 样本")
        if pending:
            yield pending
        if code:
            raise CaptureInterrupted("".join(self.messages).strip() or f"系统声音异常终止：{code}")

    def request_stop(self):
        if self.process is not None and self.process.returncode is None:
            self.process.terminate()

    async def close(self):
        if self.process is None:
            return
        if self.process.returncode is None:
            self.process.kill()
        await self.process.stdout.read()
        await self.process.wait()
        if self.reader is not None:
            await self.reader
