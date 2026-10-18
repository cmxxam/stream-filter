from dataclasses import dataclass, field

from stream_filter.decision.cascade_router import SegmentDecision


@dataclass
class SegmentRecord:
    """一个语义单元从产出到判定的完整留痕，UI 与决策日志都消费它。"""

    seq: int
    text: str
    decision: SegmentDecision | None = None
    created_at: float = 0.0


@dataclass
class SessionState:
    """一次会话的全局状态。会话内单调递增的字段都在这里，不散落各模块。"""

    session_id: str = ""
    started_at: float = 0.0
    seq: int = 0
    segments: list[SegmentRecord] = field(default_factory=list)
    kept_chars: int = 0
    total_chars: int = 0
    action_items: list[str] = field(default_factory=list)
    last_decision_at: float = 0.0

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq

    def record(self, text: str, decision: SegmentDecision, now: float) -> SegmentRecord:
        rec = SegmentRecord(seq=self.next_seq(), text=text, decision=decision, created_at=now)
        self.segments.append(rec)
        self.total_chars += len(text)
        if decision.label != "filtered":
            self.kept_chars += len(text)
        if decision.action_item:
            self.action_items.append(text)
        self.last_decision_at = now
        return rec

    def stats(self) -> dict:
        reduction = 1 - self.kept_chars / self.total_chars if self.total_chars else 0.0
        return {
            "segments": len(self.segments),
            "filtered": sum(
                1 for s in self.segments if s.decision and s.decision.label == "filtered"
            ),
            "high_value": sum(
                1 for s in self.segments if s.decision and s.decision.label == "high_value"
            ),
            "action_items": len(self.action_items),
            "char_reduction": round(reduction, 4),
        }

    def refresh(self) -> None:
        self.total_chars = sum(len(record.text) for record in self.segments)
        self.kept_chars = sum(
            len(record.text)
            for record in self.segments
            if record.decision and record.decision.label != "filtered"
        )
        self.action_items = [
            record.text
            for record in self.segments
            if record.decision and record.decision.action_item
        ]
