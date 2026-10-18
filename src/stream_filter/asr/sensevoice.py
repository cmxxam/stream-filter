from functools import lru_cache
from pathlib import Path

from whisperlivekit.local_agreement.backends import MLXWhisper

from stream_filter.segmenter.sentence_boundary import has_sentence_ending


@lru_cache(maxsize=1)
def load_recognizer(directory: str, language: str):
    import sherpa_onnx

    root = Path(directory)
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(root / "model.int8.onnx"),
        tokens=str(root / "tokens.txt"),
        num_threads=2,
        language=language,
        use_itn=True,
        provider="cpu",
    )


class SenseVoiceASR(MLXWhisper):
    def load_model(self, model_size=None, cache_dir=None, model_dir=None):
        return load_recognizer(str(Path(model_dir).resolve()), self.original_language or "auto")

    def transcribe(self, audio, init_prompt=""):
        stream = self.model.create_stream()
        stream.accept_waveform(16000, audio)
        self.model.decode_stream(stream)
        result = stream.result
        tokens, timestamps = list(result.tokens), list(result.timestamps)
        if len(tokens) != len(timestamps):
            raise ValueError("SenseVoice文字与时间戳数量不一致")
        segments = []
        words = []
        for index, (token, start) in enumerate(zip(tokens, timestamps, strict=True)):
            end = timestamps[index + 1] if index + 1 < len(tokens) else len(audio) / 16000
            words.append({"word": token, "start": start, "end": max(start, end)})
            if has_sentence_ending(token) or index + 1 == len(tokens):
                segments.append(
                    {
                        "text": "".join(word["word"] for word in words),
                        "start": words[0]["start"],
                        "end": words[-1]["end"],
                        "words": words,
                    }
                )
                words = []
        return segments
