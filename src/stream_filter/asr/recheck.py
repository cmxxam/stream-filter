import copy
import hashlib
import json
import math
import time
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from stream_filter.asr.contextual import ContextualDecoder, recognition_context
from stream_filter.segmenter.sentence_boundary import split_sentences


class AudioRecheckError(ValueError):
    pass


class AudioRechecker:
    def __init__(self, config: dict, enhanced_config=None):
        self.config = config
        self.decoder = None
        self.enhanced_config = enhanced_config
        self._comparisons = {}

    def compare(
        self, path: Path, start: float, end: float, context: dict, *, raw_pcm: bool = False
    ) -> dict:
        requested = time.monotonic()
        if (
            not math.isfinite(start)
            or not math.isfinite(end)
            or start < 0
            or end <= start
            or end - start > 45
        ):
            raise AudioRecheckError("复识别需要有效的音频时间范围，单次最多45秒")
        options = (
            {
                "samplerate": 16000,
                "channels": 1,
                "format": "RAW",
                "subtype": "PCM_16",
                "endian": "LITTLE",
            }
            if raw_pcm
            else {}
        )
        with sf.SoundFile(path, **options) as reader:
            duration = len(reader) / reader.samplerate
            if end > duration + 0.05:
                raise AudioRecheckError("原句时间超过对应录音长度，不能猜测切分录音的对应关系")
            trailing = min(3, max(0, 45 - (end - start)), max(0, duration - end))
            leading = min(start, max(0, 45 - (end - start) - trailing))
            trailing += min(
                max(0, 45 - (end - start) - leading - trailing), max(0, duration - end - trailing)
            )
            begin, finish = start - leading, min(duration, end + trailing)
            reader.seek(round(begin * reader.samplerate))
            audio = reader.read(
                round((finish - begin) * reader.samplerate), dtype="float32", always_2d=True
            ).mean(axis=1)
            rate = reader.samplerate
        divisor = math.gcd(rate, 16000)
        if rate != 16000:
            audio = resample_poly(audio, 16000 // divisor, rate // divisor).astype(np.float32)
        if not audio.size:
            raise AudioRecheckError("对应录音语段没有声音样本")
        audio_sha = hashlib.sha256(audio.tobytes()).hexdigest()
        enhanced = self.enhanced_config() if self.enhanced_config is not None else None
        key = (
            audio_sha,
            json.dumps(context, ensure_ascii=False, sort_keys=True),
            self.config["qwen3_model_dir"],
            self.config.get("qwen3_runtime"),
            self.config.get("qwen3_language", "auto"),
            enhanced["qwen3_model_dir"] if enhanced is not None else None,
            enhanced.get("qwen3_runtime") if enhanced is not None else None,
            enhanced.get("qwen3_language", "auto") if enhanced is not None else None,
        )
        if key in self._comparisons:
            previous = copy.deepcopy(self._comparisons[key])
            previous.update(
                start=begin,
                end=finish,
                target_start=start,
                target_end=end,
                reused=True,
                total_ms=round((time.monotonic() - requested) * 1000, 1),
            )
            return previous
        if self.decoder is None:
            self.decoder = ContextualDecoder(self.config)
        candidates = []
        for name, scene in (
            ("本场背景", {**copy.deepcopy(context), "terms": []}),
            ("本场背景与术语", context),
        ):
            if name == "本场背景与术语" and not context["terms"]:
                continue
            started = time.monotonic()
            text, recognition = self.decoder.decode(audio, scene)
            candidates.append(
                {
                    "name": name,
                    "text": text,
                    "sentences": split_sentences(text),
                    "recognition": recognition,
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
                }
            )
        if enhanced is not None:
            started = time.monotonic()
            decoder = ContextualDecoder(enhanced)
            text, recognition = decoder.decode(audio, context)
            candidates.append(
                {
                    "name": "增强模型对照",
                    "model_id": enhanced["qwen3_model_id"],
                    "text": text,
                    "sentences": split_sentences(text),
                    "recognition": recognition,
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
                }
            )
        valid = [
            item for item in candidates if item["text"] and not item["recognition"]["needs_review"]
        ]
        result = {
            "id": uuid.uuid4().hex,
            "created_at": time.time(),
            "start": begin,
            "end": finish,
            "target_start": start,
            "target_end": end,
            "audio_sha256": hashlib.sha256(audio.tobytes()).hexdigest(),
            "sample_rate": 16000,
            "samples": len(audio),
            "candidates": candidates,
            "reused": False,
            "total_ms": round((time.monotonic() - requested) * 1000, 1),
            "status": "uncertain"
            if not valid
            else "agreement"
            if len(valid) > 1 and len({item["text"] for item in valid}) == 1
            else "compare",
            "note": "本机重新识别实际录音，候选包含相邻声音；请核对后选择对应句子。两次一致不代表逐字正确。",
        }
        self._comparisons[key] = copy.deepcopy(result)
        if len(self._comparisons) > 8:
            del self._comparisons[next(iter(self._comparisons))]
        return result


def meeting_recognition_context(detail: dict, terms: list[dict]) -> dict:
    scene = detail["contexts"][-1] if detail.get("contexts") else {}
    current = scene.get("recognition_context") or {}
    focus = current.get("focus") or scene.get("focus") or detail["meta"].get("focus", "")
    vocabulary = list(
        dict.fromkeys([*current.get("terms", []), *(term["canonical"] for term in terms)])
    )
    if len(focus.strip()) + len(",".join(vocabulary)) > 600:
        raise AudioRecheckError("本场背景与已确认术语超过600字，请精简术语后复识别")
    return recognition_context(focus, ",".join(vocabulary), scene.get("version", 0))
