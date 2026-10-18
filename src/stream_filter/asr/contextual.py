import copy
import platform
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from threading import RLock

import numpy as np
import sherpa_onnx
from whisperlivekit.silero_vad_iterator import FixedVADIterator, OnnxWrapper, load_onnx_session

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import resolve
from stream_filter.llm.terminology import effective_recognition_context
from stream_filter.llm.terminology import recognition_context as recognition_context
from stream_filter.segmenter.sentence_boundary import split_sentences


def contextual_model_id() -> str:
    return (
        "qwen3-mlx" if platform.system() == "Darwin" and platform.machine() == "arm64" else "qwen3"
    )


@dataclass
class RecognitionResult:
    events: list[AsrEvent]


class ContextualDecoder:
    _models: dict = {}
    _model_lock = RLock()

    def __init__(self, config: dict):
        self.config = config
        self.runtime = config.get("qwen3_runtime", "onnx")
        key = (self.runtime, str(resolve(config["qwen3_model_dir"])))
        with self._model_lock:
            self.recognizer = self._models.get(key)
            if self.recognizer is None:
                self._load_model()
                self._models[key] = self.recognizer

    def _load_model(self):
        config = self.config
        if self.runtime == "mlx":
            import mlx.core as mx
            from mlx_audio.stt.utils import load_model

            mx.set_cache_limit(64 * 1024 * 1024)
            self.recognizer = load_model(str(resolve(config["qwen3_model_dir"])))
            return
        if self.runtime != "onnx":
            raise ValueError("Qwen3运行方式必须为mlx或onnx")
        root = resolve(config["qwen3_model_dir"])
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(root / "conv_frontend.onnx"),
            encoder=str(root / "encoder.int8.onnx"),
            decoder=str(root / "decoder.int8.onnx"),
            tokenizer=str(root / "tokenizer"),
            num_threads=4,
            max_total_len=2048,
            max_new_tokens=512,
        )

    def decode(self, audio: np.ndarray, context: dict | None = None) -> tuple[str, dict]:
        context = copy.deepcopy(
            context if context is not None else effective_recognition_context(self.config)
        )
        requested = time.monotonic()
        with self._model_lock:
            acquired = time.monotonic()
            text, recognition = self._decode(audio, context)
            return text, {
                **recognition,
                "model_lock_wait_ms": (acquired - requested) * 1000,
                "model_compute_ms": (time.monotonic() - acquired) * 1000,
            }

    def _decode(self, audio: np.ndarray, context: dict) -> tuple[str, dict]:
        hint = ""
        if context["focus"]:
            hint += "本次内容：" + context["focus"] + "。"
        if context["terms"]:
            hint += "术语：" + ",".join(context["terms"]) + "。"
        requested_language = self.config.get("qwen3_language", "auto")
        language = None if requested_language == "auto" else requested_language
        if self.runtime == "mlx":
            result = self.recognizer.generate(
                np.asarray(audio, dtype=np.float32),
                language=language,
                system_prompt=hint,
                max_tokens=512,
                temperature=0.0,
            )
            if result.generation_tokens >= 512:
                raise RuntimeError("识别输出达到长度上限，音频已保留，请缩短识别语段")
        else:
            stream = self.recognizer.create_stream()
            stream.set_option("hotwords", hint)
            if language is not None:
                stream.set_option("language", language)
            stream.accept_waveform(16000, np.asarray(audio, dtype=np.float32))
            self.recognizer.decode_stream(stream)
            result = stream.result
            if len(result.tokens) >= 512:
                raise RuntimeError("识别输出达到长度上限，音频已保留，请缩短识别语段")
        text = result.text.strip()

        def normalized(value):
            return "".join(
                character.lower()
                for character in unicodedata.normalize("NFKC", value)
                if character.isalnum()
            )

        echo = (
            bool(hint)
            and SequenceMatcher(None, normalized(text), normalized(hint), autojunk=False).ratio()
            >= 0.75
        )
        return text, {
            **context,
            "engine": "qwen3",
            "runtime": self.runtime,
            "timestamp_precision": "utterance",
            "needs_review": echo,
            "reason": "疑似回显识别提示，需回听音频" if echo else "",
        }


class ContextualRecognizer:
    def __init__(self, config: dict, preview: bool = True):
        self.preview = preview
        self.minimum_seconds = float(config.get("live_min_utterance_s", 6))
        self.maximum_seconds = float(config.get("live_max_utterance_s", 30))
        self.preview_seconds = float(config.get("live_preview_s", 4))
        self.preview_interval = float(config.get("live_preview_interval_s", 6))
        self.maximum_previews = int(config.get("live_max_previews", 1))
        self.preview_allowed = True
        if not 0 <= self.maximum_previews <= 2:
            raise ValueError("单语段预览次数必须为0至2次")
        if not 0 < self.minimum_seconds <= self.maximum_seconds <= 45:
            raise ValueError("实时识别的最短、最长语段必须满足0 < 最短 <= 最长 <= 45秒")
        self.decoder = ContextualDecoder(config)
        self.vad = FixedVADIterator(
            OnnxWrapper(load_onnx_session()),
            min_silence_duration_ms=600,
            speech_pad_ms=200,
        )
        self.reset()

    def reset(self):
        self.vad.reset_states()
        self.samples = 0
        self.buffer = np.empty(0, dtype=np.float32)
        self.previous = np.empty(0, dtype=np.float32)
        self.start = 0.0
        self.speaking = False
        self.speech_end = None
        self.preview_at = self.preview_seconds
        self.preview_count = 0

    def _result(self, final: bool) -> list[AsrEvent]:
        text, context = self.decoder.decode(self.buffer)
        if not text:
            return []
        end = self.speech_end if self.speech_end is not None else self.samples / 16000
        if context["needs_review"]:
            return [
                AsrEvent(
                    kind="uncertain", text=text, start=self.start, end=end, recognition=context
                )
            ]
        if not final:
            return [
                AsrEvent(kind="partial", text=text, start=self.start, end=end, recognition=context)
            ]
        return [
            AsrEvent(
                kind="line",
                text=part,
                start=self.start,
                end=end,
                final_sentence=True,
                recognition=context,
            )
            for part in split_sentences(text)
        ]

    def decode(self, pcm: bytes) -> tuple[RecognitionResult, float]:
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        boundaries = self.vad(audio) or []
        active = self.speaking or any("start" in event for event in boundaries)
        if self.buffer.size or active:
            if not self.buffer.size:
                self.start = max(0, (self.samples - self.previous.size) / 16000)
                self.buffer = self.previous.copy()
                self.preview_at = self.preview_seconds
                self.preview_count = 0
                self.speech_end = None
            self.buffer = np.concatenate((self.buffer, audio))
        self.samples += audio.size
        for event in boundaries:
            if "start" in event:
                self.speaking = True
                self.speech_end = None
            if "end" in event:
                self.speaking = False
                self.speech_end = event["end"] / 16000
        events = []
        duration = self.buffer.size / 16000
        if self.buffer.size and (
            (not self.speaking and duration >= self.minimum_seconds)
            or duration >= self.maximum_seconds
        ):
            events = self._result(True)
            self.buffer = np.empty(0, dtype=np.float32)
            self.previous = np.empty(0, dtype=np.float32)
            self.preview_at = self.preview_seconds
            self.preview_count = 0
        elif (
            self.preview
            and self.preview_allowed
            and self.preview_count < self.maximum_previews
            and duration >= self.preview_at
        ):
            events = self._result(False)
            self.preview_count += 1
            self.preview_at = duration + self.preview_interval
        if not self.buffer.size and not active:
            self.previous = audio[-4800:]
        return RecognitionResult(events), self.samples / 16000

    def finish(self) -> RecognitionResult:
        events = self._result(True) if self.buffer.size else []
        self.buffer = np.empty(0, dtype=np.float32)
        return RecognitionResult(events)
