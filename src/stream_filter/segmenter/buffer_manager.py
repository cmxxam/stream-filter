import time

from stream_filter.segmenter.coherence_scorer import coherence
from stream_filter.segmenter.sentence_boundary import has_sentence_ending, split_sentences


class BufferManager:
    """增量文本缓冲重组：把 ASR 的 final 文本流重组成完整语义单元。

    一个语义单元 = 一个带终止标点的句子，或按长度/超时/连贯性强制放行的片段。
    产出顺序与输入顺序一致。
    """

    def __init__(self, config: dict):
        self.min_chars = config.get("min_chars", 6)
        self.max_chars = config.get("max_chars", 140)
        self.tail_wait_ms = config.get("tail_wait_ms", 1500)
        self.coherence_threshold = config.get("coherence_threshold", 0.10)
        self._pending = ""
        self._last_emitted = ""
        self._last_feed = time.monotonic()

    def feed(self, text: str) -> list[str]:
        """送入一段 final 文本，返回此刻已完整的新语义单元。

        前导逗号属于上一句的收尾分隔，拼进新句只会干扰决策，直接剥掉。
        """
        if not text.strip():
            return []
        self._pending += text.strip().lstrip("，,、；; ")
        self._last_feed = time.monotonic()

        parts = split_sentences(self._pending)
        segments: list[str] = []
        i = 0
        while i < len(parts):
            candidate = parts[i]
            if not has_sentence_ending(candidate):
                break  # 结尾残余，等下一拍
            if len(candidate) < self.min_chars:
                if i + 1 < len(parts):
                    # 短句与下一句合并后重新判断，避免碎片段永远卡在缓冲区
                    parts[i + 1] = candidate + parts[i + 1]
                    i += 1
                    continue
                break
            segments.append(candidate)
            i += 1
        self._pending = "".join(parts[i:])

        # 句内残余过长时强制放行，不能一直等标点
        while len(self._pending) >= self.max_chars:
            segments.append(self._pending[: self.max_chars])
            self._pending = self._pending[self.max_chars :]

        # 连贯性断裂：残余与上一产出几乎不重叠时，残余自成一段尽快放行
        if (
            segments
            and self._pending
            and len(self._pending) >= self.min_chars
            and coherence(segments[-1], self._pending) < self.coherence_threshold
        ):
            segments.append(self._pending)
            self._pending = ""

        if segments:
            self._last_emitted = segments[-1]
        return segments

    def flush_expired(self, now: float | None = None) -> list[str]:
        """静默超过 tail_wait_ms 后放行残余片段。由外部定时器驱动。"""
        now = now or time.monotonic()
        if self._pending and (now - self._last_feed) * 1000 >= self.tail_wait_ms:
            if len(self._pending) >= self.min_chars:
                out, self._pending = self._pending, ""
                self._last_emitted = out
                return [out]
            out, self._pending = self._pending, ""
            return [out]
        return []

    @property
    def pending(self) -> str:
        return self._pending

    def finish(self) -> list[str]:
        text, self._pending = self._pending, ""
        return [text] if text.strip() else []
