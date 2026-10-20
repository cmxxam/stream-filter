import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from threading import RLock


class AudioJournal:
    def __init__(self, directory: Path, *, reserve_bytes: int = 256 * 1024 * 1024):
        directory.mkdir(parents=True, exist_ok=False)
        self.directory = directory
        self.path = directory / "audio.pcm"
        self.writer = self.path.open("xb", buffering=0)
        self.reader = self.path.open("rb", buffering=0)
        self.events = (directory / "events.jsonl").open("x", encoding="utf-8")
        self.reserve_bytes = reserve_bytes
        self.written = 0
        self.read = 0
        self.finished = False
        self.io_lock = RLock()
        self.changed = asyncio.Event()
        self._checked = -1
        self.record("created", sample_rate=16000, channels=1, sample_bytes=2)

    def record(self, kind: str, **fields):
        self.events.write(
            json.dumps(
                {"type": kind, "time": time.time(), "audio_bytes": self.written, **fields},
                ensure_ascii=False,
            )
            + "\n"
        )
        self.events.flush()

    def append(self, pcm: bytes):
        if self.finished:
            raise RuntimeError("录音已经结束")
        if len(pcm) % 2:
            raise ValueError("录音包含不完整PCM16样本")
        if self.written // 32000 != self._checked:
            if shutil.disk_usage(self.directory).free < self.reserve_bytes + len(pcm):
                raise OSError("磁盘空间不足，录音已停止；已保存音频仍可继续处理")
            self._checked = self.written // 32000
        count = self.writer.write(pcm)
        if count != len(pcm):
            raise OSError("录音写入不完整，采集已停止")
        self.written += count
        self.changed.set()

    async def chunks(self, batch_bytes: int = 192000):
        while True:
            available = self.written - self.read
            if available >= batch_bytes or (self.finished and available):
                data = self.reader.read(min(available, batch_bytes))
                if not data:
                    raise OSError("录音文件读取位置与已保存字节不一致")
                self.read += len(data)
                yield data
            elif self.finished:
                break
            else:
                self.changed.clear()
                await self.changed.wait()

    def read_pcm(self, byte_start: int, byte_end: int) -> bytes:
        """Read a saved PCM slice without moving the recognition consumer's cursor."""
        with self.io_lock:
            if self.writer.closed:
                raise RuntimeError("录音已经关闭")
            start = max(0, byte_start) // 2 * 2
            end = min(self.written, byte_end) // 2 * 2
            if end <= start:
                return b""
            with self.path.open("rb", buffering=0) as reader:
                reader.seek(start)
                return reader.read(end - start)

    def finish(self):
        if not self.finished:
            self.finished = True
            self.sync()
            self.record("capture_finished")
            self.changed.set()

    def sync(self):
        with self.io_lock:
            if self.writer.closed:
                return
            self.writer.flush()
            os.fsync(self.writer.fileno())

    def close(self):
        with self.io_lock:
            self.finish()
            self.reader.close()
            self.writer.close()
            self.events.close()
