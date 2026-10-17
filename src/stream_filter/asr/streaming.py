import logging
import platform
import sys
import time

import numpy as np
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from whisperlivekit.local_agreement.backends import FasterWhisperASR, MLXWhisper
from whisperlivekit.local_agreement.online_asr import OnlineASRProcessor
from whisperlivekit.silero_vad_iterator import FixedVADIterator, OnnxWrapper, load_onnx_session
from whisperlivekit.timed_objects import FrontData, Segment

from stream_filter.asr.contextual import ContextualRecognizer
from stream_filter.asr.incremental import IncrementalRecognizer
from stream_filter.asr.sensevoice import SenseVoiceASR
from stream_filter.config import resolve

logger = logging.getLogger(__name__)


def create_recognizer(config: dict):
    if config.get("live_backend") == "zipformer":
        return IncrementalRecognizer(config)
    if config.get("live_backend") == "qwen3":
        return ContextualRecognizer(config)
    return StreamingRecognizer(config)


class CpuWhisperASR(FasterWhisperASR):
    domain_prompt = ""

    def load_model(self, model_size=None, cache_dir=None, model_dir=None):
        return WhisperModel(
            model_dir or model_size,
            device="cpu",
            compute_type="int8",
            cpu_threads=4,
            local_files_only=True,
        )

    def transcribe(self, audio, init_prompt=""):
        segments, _ = self.model.transcribe(
            audio,
            language=self.original_language,
            initial_prompt=" ".join(filter(None, (self.domain_prompt, init_prompt))),
            beam_size=5,
            word_timestamps=True,
            condition_on_previous_text=False,
            temperature=0.0,
            vad_filter=True,
            hallucination_silence_threshold=1.0,
        )
        return list(segments)


class AppleWhisperASR(MLXWhisper):
    domain_prompt = ""

    def load_model(self, model_size=None, cache_dir=None, model_dir=None):
        import mlx.core as mx

        mx.set_cache_limit(64 * 1024 * 1024)
        return super().load_model(model_size, cache_dir, model_dir)

    def transcribe(self, audio, init_prompt=""):
        result = self.model(
            audio,
            language=self.original_language,
            initial_prompt=" ".join(filter(None, (self.domain_prompt, init_prompt))),
            word_timestamps=True,
            condition_on_previous_text=False,
            temperature=0.0,
            hallucination_silence_threshold=1.0,
            path_or_hf_repo=self.model_size_or_path,
        )
        return result["segments"]


class StreamingRecognizer:
    def __init__(self, config):
        apple = sys.platform == "darwin" and platform.machine() == "arm64"
        backend = AppleWhisperASR if apple else CpuWhisperASR
        model_dir = config.get("model_dir")
        if config.get("live_backend") == "sensevoice":
            backend = SenseVoiceASR
            model_dir = str(resolve(config["sensevoice_model_dir"]))
        elif apple:
            model_dir = config.get("mlx_model_dir") or snapshot_download(
                "mlx-community/whisper-small-mlx",
                local_files_only=True,
                allow_patterns=["config.json", "weights.safetensors", "weights.npz"],
            )
        self.backend = backend(
            lan=config.get("language", "zh"),
            model_size=config.get("model", "small"),
            model_dir=model_dir,
        )
        self.backend.domain_prompt = config.get("init_prompt", "")
        self.backend.confidence_validation = False
        self.backend.buffer_trimming = "segment"
        self.backend.buffer_trimming_sec = config.get("live_max_utterance_s", 30)
        self.continuous_context = backend is SenseVoiceASR
        self.buffer_cap_seconds = 0
        if self.continuous_context:
            # local agreement 每轮对整个 audio_buffer 全量重推，实时监听时缓冲越长单轮
            # 推理越重；SenseVoice 的稳定前缀又出现得慢，whisperlivekit 内部的 trimming
            # 在无确认输出时会直接清空未确认文本（丢原文）。因此关闭内部 trimming，
            # 缓冲改由 decode 在 buffer_cap_seconds 上限处先落定全部未确认文本再重启，
            # 规模有界且原文不丢
            self.backend.buffer_trimming_sec = 30
            self.buffer_cap_seconds = min(6, config.get("live_max_utterance_s", 6))
        self.backend.tokenizer = None
        self.online = None
        self.vad = FixedVADIterator(
            OnnxWrapper(load_onnx_session()),
            min_silence_duration_ms=600,
            speech_pad_ms=200,
        )

    def reset(self):
        self.online = OnlineASRProcessor(self.backend)
        self.vad.reset_states()
        self.samples = 0
        self.speaking = False
        self.decoded_until = -1
        self.previous = np.array([], dtype=np.float32)

    def _recognize(self, lines, final=False):
        end = self.online.get_audio_buffer_end_time()
        if self.online.audio_buffer.size and end > self.decoded_until:
            started = time.monotonic()
            tokens, _ = self.online.process_iter()
            self.decoded_until = end
            logger.info(
                "实时识别完成：音频至 %.2f 秒，推理 %.2f 秒，确认 %d 个词",
                end,
                time.monotonic() - started,
                len(tokens),
            )
            line = Segment.from_tokens(tokens)
            if line:
                lines.append(line)
        if final:
            tokens, _ = self.online.finish()
            line = Segment.from_tokens(tokens)
            if line:
                lines.append(line)

    def decode(self, pcm):
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        lines = []
        start = self.samples
        end = start + len(audio)
        events = self.vad(audio) or []
        has_speech = self.speaking or any("start" in event for event in events)
        if self.continuous_context:
            self.online.insert_audio_chunk(audio)
            for event in events:
                self.speaking = "start" in event
            if has_speech or self.online.get_buffer().text:
                self._recognize(lines)
                if len(self.online.audio_buffer) >= self.buffer_cap_seconds * 16000:
                    # 缓冲到达上限：把最近一次推理的未确认文本整体落定为句（原文不丢），
                    # 重启缓冲让下一轮全量重推的规模回到起点
                    tokens, _ = self.online.finish()
                    line = Segment.from_tokens(tokens)
                    if line:
                        lines.append(line)
                    self.online.init(offset=end / 16000)
            elif len(self.online.audio_buffer) >= self.buffer_cap_seconds * 16000:
                self.online.init(offset=end / 16000)
            self.samples = end
            pending = self.online.get_buffer()
            return FrontData(lines=lines, buffer_transcription=pending.text), end / 16000
        if has_speech:
            if not self.speaking:
                self.online.init(offset=(start - len(self.previous)) / 16000)
                self.online.insert_audio_chunk(self.previous)
            self.online.insert_audio_chunk(audio)
            for event in events:
                self.speaking = "start" in event
            self._recognize(lines, final=not self.speaking)
            if not self.speaking:
                at = self.online.get_audio_buffer_end_time()
                lines.append(Segment(start=at, end=at, text=None, speaker=-2))
                self.online.init(offset=end / 16000)
        self.samples = end
        self.previous = audio[-4800:]
        pending = self.online.get_buffer()
        return FrontData(lines=lines, buffer_transcription=pending.text), end / 16000

    def finish(self):
        tokens, _ = self.online.finish()
        line = Segment.from_tokens(tokens)
        return FrontData(lines=[line] if line else [])
