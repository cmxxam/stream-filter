import asyncio

import numpy as np
import soundfile as sf

from stream_filter.asr.engine import AsrSource

TARGET_RATE = 16000


class FileAudioSource(AsrSource):
    """音频文件源：任意 soundfile 支持的格式，重采样到 16kHz 单声道后按块产出。

    realtime=True 时按音频时长节奏产出（演示用），否则全速产出（测试用）。
    """

    def __init__(self, path: str, chunk_ms: int = 100, realtime: bool = False):
        self.path = path
        self.chunk_ms = chunk_ms
        self.realtime = realtime
        data, rate = sf.read(path, dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        self.pcm = _resample_pcm16(mono, rate, TARGET_RATE)

    async def chunks_async(self):
        samples = np.frombuffer(self.pcm, dtype=np.int16)
        block_samples = int(TARGET_RATE * self.chunk_ms / 1000)
        for start in range(0, len(samples), block_samples):
            yield samples[start : start + block_samples].tobytes()
            if self.realtime:
                await asyncio.sleep(self.chunk_ms / 1000)

    def close(self) -> None:
        self.pcm = b""


def _resample_pcm16(samples: np.ndarray, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate:
        return (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    duration = len(samples) / src_rate
    target_len = int(duration * dst_rate)
    source_x = np.linspace(0.0, duration, len(samples), endpoint=False)
    target_x = np.linspace(0.0, duration, target_len, endpoint=False)
    resampled = np.interp(target_x, source_x, samples)
    peak = np.max(np.abs(resampled))
    if peak > 1.0:
        resampled = resampled / peak
    return (resampled * 32767.0).astype(np.int16).tobytes()
