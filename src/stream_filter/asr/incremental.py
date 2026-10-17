import uuid

import numpy as np
import sherpa_onnx

from stream_filter.asr.contextual import RecognitionResult
from stream_filter.asr.engine import AsrEvent
from stream_filter.config import resolve
from stream_filter.llm.terminology import effective_recognition_context


class IncrementalRecognizer:
    def __init__(self, config: dict):
        self.config = config
        root = resolve(config["zipformer_model_dir"])
        self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(root / "tokens.txt"),
            encoder=str(root / "encoder-epoch-99-avg-1.int8.onnx"),
            decoder=str(root / "decoder-epoch-99-avg-1.onnx"),
            joiner=str(root / "joiner-epoch-99-avg-1.int8.onnx"),
            num_threads=2,
            sample_rate=16000,
            provider="cpu",
            enable_endpoint_detection=True,
            rule1_min_trailing_silence=1.2,
            rule2_min_trailing_silence=0.5,
            rule3_min_utterance_length=20,
            decoding_method="modified_beam_search",
            max_active_paths=4,
            modeling_unit="cjkchar+bpe",
            bpe_vocab=str(root / "bpe.vocab"),
        )
        self.reset()

    def _new_stream(self):
        self.context = effective_recognition_context(self.config)
        terms = self.context["terms"]
        self.stream = (
            self.recognizer.create_stream(" / ".join(terms).upper())
            if terms
            else self.recognizer.create_stream()
        )
        self.utterance_id = uuid.uuid4().hex
        self.utterance_start = self.samples / 16000
        self.last_text = ""
        self.last_preview = -1.0

    def reset(self):
        self.samples = 0
        self._new_stream()

    def _events(self, final=False):
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        result = self.recognizer.get_result_all(self.stream)
        text = result.text.strip()
        endpoint = final or self.recognizer.is_endpoint(self.stream)
        now = self.samples / 16000
        events = []
        if text and (endpoint or (text != self.last_text and now - self.last_preview >= 0.35)):
            timestamps = list(result.timestamps)
            origin = self.utterance_start + result.start_time
            start = origin + timestamps[0] if timestamps else origin
            end = min(now, origin + timestamps[-1] + 0.08) if timestamps else now
            events.append(
                AsrEvent(
                    kind="line" if endpoint else "partial",
                    text=text,
                    start=start,
                    end=end,
                    final_sentence=endpoint,
                    recognition={
                        **self.context,
                        "engine": "zipformer",
                        "runtime": "onnx",
                        "timestamp_precision": "token",
                        "utterance_id": self.utterance_id,
                    },
                )
            )
            self.last_text = text
            self.last_preview = now
        if endpoint and not final:
            if effective_recognition_context(self.config) != self.context:
                self._new_stream()
            else:
                self.recognizer.reset(self.stream)
                self.utterance_id = uuid.uuid4().hex
                self.last_text = ""
                self.last_preview = -1.0
        return RecognitionResult(events)

    def decode(self, pcm: bytes):
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        self.samples += audio.size
        self.stream.accept_waveform(16000, audio)
        return self._events(), self.samples / 16000

    def finish(self):
        self.stream.accept_waveform(16000, np.zeros(8000, dtype=np.float32))
        self.stream.input_finished()
        return self._events(final=True)
