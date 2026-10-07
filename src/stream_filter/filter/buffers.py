import time
from collections import deque
from dataclasses import dataclass


@dataclass
class KeptSegment:
    text: str
    topic: str
    label: str
    action_item: bool
    seq: int
    density: float


class FastBuffer:
    """快速缓冲区：UI 实时消费的保留句队列，线程安全由调用方（事件循环）保证。"""

    def __init__(self, max_lines: int):
        self.max_lines = max_lines
        self._lines: deque[KeptSegment] = deque(maxlen=max_lines)

    def push(self, segment: KeptSegment) -> None:
        self._lines.append(segment)

    def lines(self) -> list[KeptSegment]:
        return list(self._lines)


class SlowBuffer:
    """慢速缓冲区：攒保留句喂给 LLM 做摘要，按条数或时间触发刷出，话题切换也触发。"""

    def __init__(self, flush_sentences: int, flush_seconds: float):
        self.flush_sentences = flush_sentences
        self.flush_seconds = flush_seconds
        self._pending: list[KeptSegment] = []
        self._last_flush = time.monotonic()

    def push(self, segment: KeptSegment) -> bool:
        """返回是否应该立即刷出。"""
        self._pending.append(segment)
        return (
            len(self._pending) >= self.flush_sentences
            or time.monotonic() - self._last_flush >= self.flush_seconds
        )

    def push_topic_switch(self) -> bool:
        """话题切换：已有积累就刷出，空缓冲没必要。"""
        return bool(self._pending)

    def due(self) -> bool:
        return bool(self._pending) and time.monotonic() - self._last_flush >= self.flush_seconds

    def drain(self) -> list[KeptSegment]:
        out, self._pending = self._pending, []
        self._last_flush = time.monotonic()
        return out

    @property
    def pending_count(self) -> int:
        return len(self._pending)
