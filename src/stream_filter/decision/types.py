from dataclasses import dataclass, field

# 三种类型化问题的内部表示，与 Laya 官方 schema 一一对应：
# choice: 从 criteria 给出的候选中选一个
# score:  按 criteria 给出的有序量表打分，返回期望分值
# noul:   是非判断，返回 P(true)
QTYPES = {"choice": 0, "score": 1, "noul": 2}
QTYPE_NAMES = {v: k for k, v in QTYPES.items()}


@dataclass
class Question:
    name: str
    qtype: str
    instructions: str
    criteria: dict | list | None = None
    labels: dict | None = None  # 仅 noul：{"false": ..., "true": ...}

    def normalized(self) -> dict:
        return {
            "t": self.qtype,
            "ins": self.instructions,
            "crit": self.criteria,
            "labels": self.labels,
        }


@dataclass
class QuestionOutcome:
    """单个问题的推理结果，probabilities 与 options 一一对应。"""

    name: str
    qtype: str
    answer: object  # choice: 选项名；score: 期望分值；noul: P(true)
    probabilities: list[float]
    confidence: float  # answer_confidence，温度校准后的 max(p)
    raw_confidence: float  # entropy 置信度，供阈值调参时对照
    options: list[str] = field(default_factory=list)


@dataclass
class DecisionResult:
    outcomes: dict[str, QuestionOutcome] = field(default_factory=dict)
    latency_ms: float = 0.0
    prompt_usage: dict = field(default_factory=dict)
    engine_notes: dict = field(default_factory=dict)

    def outcome(self, name: str) -> QuestionOutcome:
        return self.outcomes[name]
