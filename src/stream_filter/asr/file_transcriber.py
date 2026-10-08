import asyncio
import math

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from opencc import OpenCC
from scipy.signal import resample_poly


class FileTranscriber:
    def __init__(self, config: dict):
        self.config = config
        self.model = None
        self.converter = OpenCC("t2s")

    def decode(self, audio: np.ndarray) -> list[dict]:
        if self.model is None:
            self.model = WhisperModel(
                self.config.get("encoder_model_path", self.config.get("model", "small")),
                device="cpu",
                compute_type="int8",
                cpu_threads=4,
                local_files_only=True,
            )
        segments, _ = self.model.transcribe(
            audio, language=self.config.get("language", "zh"), vad_filter=True, beam_size=5
        )
        return [
            {
                "text": self.converter.convert(segment.text.strip()),
                "start": segment.start,
                "end": segment.end,
            }
            for segment in segments
            if segment.text.strip()
        ]

    async def chunks(self, path: str):
        with sf.SoundFile(path) as source:
            duration = len(source) / source.samplerate
            while source.tell() < len(source):
                offset = source.tell() / source.samplerate
                audio = source.read(source.samplerate * 30, dtype="float32", always_2d=True).mean(
                    axis=1
                )
                divisor = math.gcd(source.samplerate, 16000)
                audio = resample_poly(audio, 16000 // divisor, source.samplerate // divisor)
                job = asyncio.create_task(asyncio.to_thread(self.decode, audio))
                try:
                    segments = await asyncio.shield(job)
                finally:
                    await job
                yield segments, offset, source.tell() / source.samplerate, duration
