from stream_filter.config import load_config, resolve
from stream_filter.decision.types import DecisionResult, Question, QuestionOutcome
from stream_filter.runtime.base import DecisionSession
from stream_filter.runtime.onnx_runtime.ort_session import OrtDecisionSession


class LayaEngine:
    """决策引擎门面：隐藏运行时细节，向级联路由提供类型化的 predict 接口。

    state 统一为 {"body": 文本}，与 Laya 官方示例一致；questions 接受 Question 对象
    或已归一化的 dict，混用同一个批次即可。
    """

    def __init__(self, session: DecisionSession):
        self.session = session

    @classmethod
    def from_config(cls, config: dict | None = None) -> "LayaEngine":
        config = config or load_config()
        d = config["decision"]
        session = OrtDecisionSession(
            model_path=str(resolve(d["model_path"])),
            tokenizer_path=str(resolve(d["tokenizer_path"])),
            config_path=str(resolve(d["config_path"])),
            max_len=d.get("max_len"),
            head_max_len=d.get("head_max_len"),
            batch_size=d.get("batch_size", 8),
            intra_op_num_threads=d.get("intra_op_num_threads", 4),
        )
        return cls(session)

    def load(self) -> None:
        self.session.load()

    def unload(self) -> None:
        self.session.unload()

    def predict(self, state, questions: dict) -> DecisionResult:
        normalized = {}
        for name, q in questions.items():
            normalized[name] = q.normalized() if isinstance(q, Question) else q
        raw = self.session.predict(state, normalized)
        outcomes = {}
        for name, answer in raw["answers"].items():
            qtype = normalized[name]["t"]
            outcomes[name] = QuestionOutcome(
                name=name,
                qtype=qtype,
                answer=answer["answer"],
                probabilities=answer["probabilities"],
                confidence=answer["confidence"],
                raw_confidence=answer["confidence"],
                options=answer.get("options", []),
            )
        return DecisionResult(
            outcomes=outcomes, latency_ms=raw["latency_ms"], prompt_usage=raw["prompt_usage"]
        )
