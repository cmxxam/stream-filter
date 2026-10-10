import asyncio
import math

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from opencc import OpenCC
from scipy.signal import resample_poly

from stream_filter.segmenter.sentence_boundary import has_sentence_ending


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
            audio,
            language=self.config.get("language", "zh"),
            vad_filter=True,
            beam_size=5,
            word_timestamps=True,
        )
        sentences = []
        text = ""
        start = end = None
        for segment in segments:
            if segment.text.strip() and not segment.words:
                raise RuntimeError("识别结果缺少逐词时间，无法定位原句")
            for word in segment.words or []:
                if text and word.start - end >= 0.45:
                    sentences.append({"text": text, "start": start, "end": end, "complete": True})
                    text = ""
                if not text:
                    start = word.start
                text += self.converter.convert(word.word)
                end = word.end
                if has_sentence_ending(text):
                    sentences.append({"text": text, "start": start, "end": end, "complete": True})
                    text = ""
        if text:
            sentences.append({"text": text, "start": start, "end": end, "complete": False})
        return sentences

    def audio_chunks(self, path: str):
        with sf.SoundFile(path) as source:
            duration = len(source) / source.samplerate
            while source.tell() < len(source):
                offset = source.tell() / source.samplerate
                audio = source.read(source.samplerate * 30, dtype="float32", always_2d=True).mean(
                    axis=1
                )
                divisor = math.gcd(source.samplerate, 16000)
                audio = resample_poly(audio, 16000 // divisor, source.samplerate // divisor)
                yield audio, offset, source.tell() / source.samplerate, duration

    async def run_in_worker(self, operation, *args):
        job = asyncio.create_task(asyncio.to_thread(operation, *args))
        try:
            return await asyncio.shield(job)
        finally:
            await job

    async def chunks(self, path: str):
        pending = None
        audio_chunks = self.audio_chunks(path)
        try:
            while (chunk := await self.run_in_worker(next, audio_chunks, None)) is not None:
                audio, offset, processed, duration = chunk
                segments = await self.run_in_worker(self.decode, audio)
                ready = []
                for segment in segments:
                    segment["start"] += offset
                    segment["end"] += offset
                    if pending:
                        if segment["start"] - pending["end"] < 0.45:
                            segment["text"] = pending["text"] + segment["text"]
                            segment["start"] = pending["start"]
                        else:
                            ready.append(pending)
                        pending = None
                    if segment["complete"]:
                        ready.append(segment)
                    else:
                        pending = segment
                if pending and (not segments or processed == duration):
                    ready.append(pending)
                    pending = None
                yield ready, 0, processed, duration
        finally:
            await self.run_in_worker(audio_chunks.close)
