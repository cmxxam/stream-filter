from dataclasses import dataclass, field

from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.types import Question

# 信息密度 0-10 级量表，level 序号即分值。描述要能互相区分——太短会让模型
# 失去判断依据，太长则摊高单题 token 成本
DENSITY_RUBRIC = [
    "纯寒暄或口头禅，无信息",
    "与话题无关的闲聊玩笑",
    "重复已说内容的过渡语",
    "少量背景，帮助有限",
    "一般性事实陈述",
    "与讨论相关的清晰事实",
    "含具体数字、名称或结论",
    "重要论据或关键结论",
    "决策、方案或对比结论",
    "任务分配、时间点或风险",
    "必须记录的关键决定",
]

CHAT_OPTION = "其他闲聊"
CHAT_DESC = "与上述所有话题都无关的寒暄、玩笑、闲谈或跑题内容"

ACTION_INSTRUCTIONS = (
    "这句话是否包含需要在会后执行的事项：任务分配、待办工作、明确的截止时间或负责人。"
)
LEARNING_ACTION_INSTRUCTIONS = (
    "这段课堂发言是否要求学生完成作业、练习、默写、阅读、复习或其他学习任务？"
)


@dataclass
class SegmentDecision:
    """一个语义片段经过三层级联后的最终判定。"""

    label: str  # high_value / normal / filtered
    topic: str  # choice 层选出的所属话题（可能是 CHAT_OPTION）
    density: float  # score 层的期望分值 0-10
    action_probability: float  # noul 层 P(true)
    action_item: bool
    reasons: list[str] = field(default_factory=list)
    latencies_ms: float = 0.0
    details: dict = field(default_factory=dict)


class CascadeRouter:
    """三层级联决策：话题归属(choice) -> 行动项(noul) -> 信息密度(score)。

    三个问题统一提交给引擎，当前 ONNX 运行时逐题推理。低置信度时保守放行。
    """

    def __init__(
        self, engine: LayaEngine, thresholds: dict, action_instructions: str = ACTION_INSTRUCTIONS
    ):
        self.engine = engine
        self.base = thresholds["base"]
        self.policy = thresholds["policy"]
        self.action_instructions = action_instructions

    def build_questions(self, topics: dict[str, str]) -> dict[str, Question]:
        criteria = dict(topics)
        criteria[CHAT_OPTION] = CHAT_DESC
        return {
            "topic": Question(
                name="topic",
                qtype="choice",
                instructions="这段发言属于哪个话题？结合描述判断最贴切的一项。",
                criteria=criteria,
            ),
            "density": Question(
                name="density",
                qtype="score",
                instructions="按量表评估这段发言的信息密度。",
                criteria=DENSITY_RUBRIC,
            ),
            "action": Question(
                name="action",
                qtype="noul",
                instructions=self.action_instructions,
                criteria=None,
            ),
        }

    def decide(self, text: str, topics: dict[str, str], effective: dict) -> SegmentDecision:
        result = self.engine.predict({"body": text}, self.build_questions(topics))
        topic_o = result.outcome("topic")
        density_o = result.outcome("density")
        action_o = result.outcome("action")

        topic_labels = list(topics.keys()) + [CHAT_OPTION]
        chat_prob = topic_o.probabilities[topic_labels.index(CHAT_OPTION)]
        topic_probs = {
            label: prob
            for label, prob in zip(topic_labels, topic_o.probabilities, strict=False)
            if label != CHAT_OPTION
        }
        best_topic = max(topic_probs, key=topic_probs.get)
        best_topic_prob = topic_probs[best_topic]

        density = float(density_o.answer)
        action_prob = float(action_o.answer)
        reasons: list[str] = []

        if self.policy.get("low_confidence_pass", True):
            bar = self.policy.get("low_confidence_bar", 0.35)
            checked = (topic_o, action_o)
            if action_prob < self.base["action"]["min_confidence"]:
                checked = (*checked, density_o)
            weak = [o.name for o in checked if o.confidence < bar]
            if weak:
                reasons.append("低置信度保守放行（{} 置信度不足）".format("/".join(weak)))
                return self._pack(
                    "normal",
                    best_topic,
                    density,
                    action_prob,
                    False,
                    reasons,
                    result,
                    topic_o=topic_o,
                    density_o=density_o,
                    action_o=action_o,
                    chat_prob=chat_prob,
                    best_topic_prob=best_topic_prob,
                )

        # 话题偏离先判：明显闲聊直接过滤（闲聊里的“有空去试试”一类推荐话
        # 会被 noul 误读成行动项，必须先挡掉）
        label = "normal"
        action_item = False
        reported_topic = best_topic
        if (
            chat_prob >= best_topic_prob + self.base["topic"]["off_topic_margin"]
            and chat_prob >= effective["topic_min_confidence"]
        ):
            reasons.append(f"话题偏离：闲聊概率 {chat_prob:.2f} 高于最优话题 {best_topic_prob:.2f}")
            label = "filtered"
            reported_topic = CHAT_OPTION
        elif action_prob >= self.base["action"]["min_confidence"]:
            # 行动项先于密度：noul 已知欠报，漏掉行动项的代价远大于多留一句话，
            # 只要不在明显闲聊语境就升格
            reasons.append(f"检出行动项（P={action_prob:.2f}）")
            label = "high_value"
            action_item = True
        elif density < effective["keep_min"]:
            reasons.append(
                "信息密度 {:.1f} 低于保留阈值 {:.1f}".format(density, effective["keep_min"])
            )
            label = "filtered"
        elif density >= effective["high_value"]:
            reasons.append(
                "信息密度 {:.1f} 达到高价值阈值 {:.1f}".format(density, effective["high_value"])
            )
            label = "high_value"

        return self._pack(
            label,
            reported_topic,
            density,
            action_prob,
            action_item,
            reasons,
            result,
            topic_o=topic_o,
            density_o=density_o,
            action_o=action_o,
            chat_prob=chat_prob,
            best_topic_prob=best_topic_prob,
        )

    def _pack(
        self, label, topic, density, action_prob, action_item, reasons, result, **raw
    ) -> SegmentDecision:
        details = {
            "probabilities": {
                "topic": dict(
                    zip(raw["topic_o"].options, raw["topic_o"].probabilities, strict=False)
                ),
                "density": raw["density_o"].probabilities,
                "action": dict(
                    zip(raw["action_o"].options, raw["action_o"].probabilities, strict=False)
                ),
            },
            "confidence": {
                "topic": raw["topic_o"].confidence,
                "density": raw["density_o"].confidence,
                "action": raw["action_o"].confidence,
            },
            "chat_prob": round(raw["chat_prob"], 4),
        }
        return SegmentDecision(
            label=label,
            topic=topic,
            density=density,
            action_probability=action_prob,
            action_item=action_item,
            reasons=reasons,
            latencies_ms=result.latency_ms,
            details=details,
        )
