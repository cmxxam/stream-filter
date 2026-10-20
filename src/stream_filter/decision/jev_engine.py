import os
import time

import httpx
from pydantic import BaseModel, ConfigDict, Field

from stream_filter.decision.cascade_router import CascadeRouter
from stream_filter.decision.types import DecisionResult, QuestionOutcome

ENDPOINT = "https://api.typesafe.ai/v1/systemone"
RUBRIC = [
    "寒暄、口头禅或无关闲聊",
    "重复过渡，几乎没有新信息",
    "少量辅助背景",
    "一般事实陈述",
    "与本次目标相关的清晰事实",
    "具体数字、术语、名称或例子",
    "重要论据或关键解释",
    "关键结论、方案或对比",
    "明确任务、期限或风险",
    "必须记录的决定与核心知识",
]


class JevAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    type: str
    choice: str | None = None
    score: float | None = None
    probabilities: dict[str, float] = Field(default_factory=dict)
    confidence: float | None = Field(default=None, ge=0, le=1)
    legend: dict[str, str] | None = None


class JevResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    answers: dict[str, JevAnswer]
    usage: dict[str, int]


def validated_outcomes(questions, answers):
    """把「每题答案+概率分布+置信度」统一校验后转成 QuestionOutcome。

    Jev 在线响应与本机 DeepSeek 兜底引擎共用这套校验：choice 答案必须在候选内、
    score 必须落在量表范围、概率必须在 0-1 且合计约为 1、置信度必须给出。
    """
    outcomes = {}
    for name, question in questions.items():
        answer = answers[name]
        options = (
            list(question.criteria)
            if question.qtype == "choice"
            else [str(index) for index in range(len(question.criteria))]
        )
        probabilities_map = answer["probabilities"]
        if answer.get("type") not in {None, question.qtype} or set(probabilities_map) != set(
            options
        ):
            raise ValueError(f"{name} 题返回的答案类型或候选分布与请求不符")
        probabilities = [probabilities_map[option] for option in options]
        if (
            any(not 0 <= value <= 1 for value in probabilities)
            or abs(sum(probabilities) - 1) > 0.02
            or answer.get("confidence") is None
        ):
            raise ValueError(f"{name} 题返回无效概率或缺失置信度")
        if question.qtype == "choice":
            if answer["answer"] not in options:
                raise ValueError(f"{name} 题返回了候选之外的选择")
            value = answer["answer"]
        else:
            score = answer["answer"]
            if score is None or not 0 <= score <= len(options) - 1:
                raise ValueError(f"{name} 题返回的评分超出量表范围")
            value = score * 10 / (len(options) - 1)
        outcomes[name] = QuestionOutcome(
            name,
            question.qtype,
            value,
            probabilities,
            max(probabilities),
            answer["confidence"],
            options,
        )
    return outcomes


class JevEngine:
    credential_env = "JEV_API_KEY"

    def __init__(self, model="jev-latest", timeout_s=10):
        if model not in {"jev-latest", "jev-1.13.0", "jev-1.14.0"}:
            raise ValueError("请选择已支持的Jev模型版本")
        if not 1 <= timeout_s <= 60:
            raise ValueError("Jev请求超时必须为1至60秒")
        self.model = model
        self.timeout_s = timeout_s

    @staticmethod
    def request_body(state, questions, model):
        prepared = {}
        for name, question in questions.items():
            if question.qtype not in {"choice", "score"}:
                raise ValueError("当前Jev分类适配只接受Choice或Score，避免捏造Noul置信度")
            if question.qtype == "choice" and not isinstance(question.criteria, dict):
                raise ValueError("Jev Choice需要明确选项字典")
            if question.qtype == "score" and not 2 <= len(question.criteria) <= 10:
                raise ValueError("Jev Score量表必须为2至10级")
            prepared[name] = {
                "type": question.qtype,
                "instructions": question.instructions,
                "criteria": question.criteria,
            }
        return {"model": model, "state": state, "questions": prepared}

    def predict(self, state, questions):
        credential = os.environ.get("JEV_API_KEY", "")
        if not credential:
            raise ValueError("请在服务设置中配置Jev密钥")
        body = self.request_body(state, questions, self.model)
        started = time.monotonic()
        with httpx.Client(timeout=self.timeout_s, follow_redirects=False) as client:
            response = client.post(
                ENDPOINT, headers={"Authorization": "Bearer " + credential}, json=body
            )
            response.raise_for_status()
            parsed = JevResponse.model_validate(response.json())
        if set(parsed.answers) != set(questions):
            raise ValueError("Jev响应没有完整覆盖本次问题")
        outcomes = validated_outcomes(
            questions,
            {
                name: {
                    "type": answer.type,
                    "answer": answer.choice if answer.choice is not None else answer.score,
                    "probabilities": answer.probabilities,
                    "confidence": answer.confidence,
                }
                for name, answer in parsed.answers.items()
            },
        )
        return DecisionResult(
            outcomes,
            (time.monotonic() - started) * 1000,
            {
                "provider": "typesafe",
                "model": parsed.model,
                "usage": parsed.usage,
                "rubric": "jev-density-10-levels",
                "confidence_policy": "max_probability",
                "endpoint": ENDPOINT,
            },
        )


class JevCascadeRouter(CascadeRouter):
    def evaluate_prepared(self, state, questions, context):
        return self.evaluate(state, questions)

    def _with_previous(self, state, questions, background):
        return {**state, "指代背景": background}

    def build_questions(self, topics, action_instructions=None, scene="", focus=""):
        questions = super().build_questions(topics, action_instructions, scene, focus)
        questions["density"].criteria = RUBRIC
        questions["action"].qtype = "choice"
        questions["action"].criteria = {
            "A": "明确布置尚需完成的工作、作业或练习",
            "B": "讲解、确认理解、已完成或取消的事项，没有布置新任务",
        }
        return questions

    def validate_context(self, topics, context):
        state, questions = self.prepare("", topics, context)
        self.engine.request_body(state, questions, self.engine.model)

    def evaluate(self, state, questions):
        return self.engine.predict(state, questions)

    def _pack(self, label, topic, density, action_prob, action_item, reasons, result, **raw):
        decision = super()._pack(
            label, topic, density, action_prob, action_item, reasons, result, **raw
        )
        decision.details["decision_engine"] = "jev"
        decision.details["task_input"] = raw["scene"]
        decision.details["reported_confidence"] = {
            name: outcome.raw_confidence for name, outcome in result.outcomes.items()
        }
        return decision
