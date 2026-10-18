import asyncio
import math
import time

import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel
from opencc import OpenCC
from scipy.signal import resample_poly
from whisperlivekit.timed_objects import ASRToken

from stream_filter.asr.contextual import ContextualRecognizer
from stream_filter.asr.sensevoice import SenseVoiceASR
from stream_filter.config import resolve
from stream_filter.segmenter.sentence_boundary import has_sentence_ending


class FileTranscriber:
    def __init__(self, config: dict):
        self.config = config
        self.model = None
        self.converter = OpenCC("t2s")

    def decode(self, audio: np.ndarray) -> list[dict]:
        if self.config.get("live_backend") == "sensevoice":
            if self.model is None:
                self.model = SenseVoiceASR(
                    lan=self.config.get("language", "zh"),
                    model_dir=str(resolve(self.config["sensevoice_model_dir"])),
                )
            results = self.model.transcribe(audio)
            tokens = self.model.ts_words(results)
            return self._sentences(tokens)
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
            initial_prompt=self.config.get("init_prompt", ""),
        )
        words = []
        for segment in segments:
            if segment.text.strip() and not segment.words:
                raise RuntimeError("识别结果缺少逐词时间，无法定位原句")
            words.extend(
                ASRToken(word.start, word.end, word.word, probability=word.probability)
                for word in segment.words or []
            )
        return self._sentences(words)

    def _sentences(self, words):
        sentences = []
        text = ""
        start = end = None
        for word in words:
            if text and word.start - end >= 0.45:
                sentences.append({"text": text, "start": start, "end": end, "complete": True})
                text = ""
            if not text:
                start = word.start
            text += self.converter.convert(word.text)
            end = word.end
            if has_sentence_ending(text):
                sentences.append({"text": text, "start": start, "end": end, "complete": True})
                text = ""
        if text:
            sentences.append({"text": text, "start": start, "end": end, "complete": False})
        return sentences

    def audio_chunks(self, path: str, seconds: int = 30):
        with sf.SoundFile(path) as source:
            duration = len(source) / source.samplerate
            while source.tell() < len(source):
                offset = source.tell() / source.samplerate
                audio = source.read(
                    source.samplerate * seconds, dtype="float32", always_2d=True
                ).mean(axis=1)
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
        if self.config.get("live_backend") in {"qwen3", "zipformer"}:
            async for result in self.contextual_chunks(path):
                yield result
            return
        pending = None
        audio_chunks = self.audio_chunks(path)
        try:
            while (chunk := await self.run_in_worker(next, audio_chunks, None)) is not None:
                audio, offset, processed, duration = chunk
                decode_started = time.monotonic()
                segments = await self.run_in_worker(self.decode, audio)
                asr_batch_ms = (time.monotonic() - decode_started) * 1000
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
                for segment in ready:
                    segment["asr_batch_ms"] = round(asr_batch_ms, 1)
                yield ready, 0, processed, duration
        finally:
            await self.run_in_worker(audio_chunks.close)

    async def contextual_chunks(self, path: str):
        if self.model is None:
            self.model = await self.run_in_worker(ContextualRecognizer, self.config, False)
        self.model.reset()
        chunks = self.audio_chunks(path, seconds=2)
        processed = duration = 0
        try:
            while (chunk := await self.run_in_worker(next, chunks, None)) is not None:
                audio, _, processed, duration = chunk
                pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
                started = time.monotonic()
                front, _ = await self.run_in_worker(self.model.decode, pcm)
                elapsed = round((time.monotonic() - started) * 1000, 1)
                rows = [
                    {
                        "text": event.text,
                        "start": event.start,
                        "end": event.end,
                        "complete": True,
                        "kind": event.kind,
                        "recognition": event.recognition,
                        "asr_batch_ms": elapsed,
                    }
                    for event in front.events
                    if event.kind in {"line", "uncertain"}
                ]
                yield rows, 0, processed, duration
            started = time.monotonic()
            final = await self.run_in_worker(self.model.finish)
            elapsed = round((time.monotonic() - started) * 1000, 1)
            yield (
                [
                    {
                        "text": event.text,
                        "start": event.start,
                        "end": event.end,
                        "complete": True,
                        "kind": event.kind,
                        "recognition": event.recognition,
                        "asr_batch_ms": elapsed,
                    }
                    for event in final.events
                ],
                0,
                processed,
                duration,
            )
        finally:
            await self.run_in_worker(chunks.close)
