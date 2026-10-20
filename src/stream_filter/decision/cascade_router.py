import re
from dataclasses import dataclass, field

from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.prompt_builder import (
    PromptBudgetError,
    build_prefix,
    build_sequence,
    serialize_state,
)
from stream_filter.decision.types import DecisionResult, Question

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
UNRELATED_DESC = "当前内容不属于上述任何话题，独立的其他领域讲解、生活闲聊或广告宣传"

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
    """场景决策：话题归属(choice)、明确任务(choice) 与信息价值(score)。

    三项判断使用当前发言、场景与必要前文。低置信度时保留待复核。
    """

    def __init__(
        self, engine: LayaEngine, thresholds: dict, action_instructions: str = ACTION_INSTRUCTIONS
    ):
        self.engine = engine
        self.base = thresholds["base"]
        self.policy = thresholds["policy"]
        self.action_instructions = action_instructions

    def build_questions(
        self,
        topics: dict[str, str],
        action_instructions: str | None = None,
        scene: str = "",
        focus: str = "",
    ) -> dict[str, Question]:
        action_instructions = action_instructions or self.action_instructions
        criteria = dict(topics)
        criteria[CHAT_OPTION] = UNRELATED_DESC
        scene_note = f"会议场景：{scene}；用户关注：{focus}。" if scene or focus else ""
        return {
            "topic": Question(
                name="topic",
                qtype="choice",
                instructions=scene_note
                + "哪项描述符合body中当前发言的实际内容？场景说明不代表发言相关。",
                criteria=criteria,
            ),
            "density": Question(
                name="density",
                qtype="score",
                instructions="只评估body中的当前发言。知识定义、实例与操作步骤有信息价值，口头确认不算任务。",
                criteria=DENSITY_RUBRIC,
            ),
            "action": Question(
                name="action",
                qtype="noul" if action_instructions == LEARNING_ACTION_INSTRUCTIONS else "choice",
                instructions=action_instructions,
                criteria=None
                if action_instructions == LEARNING_ACTION_INSTRUCTIONS
                else {
                    "A": "明确分配需要执行的工作、交付事项、负责人或完成期限",
                    "B": "仅陈述事实、解释知识、确认理解或交流，没有要求执行具体事项",
                },
            ),
        }

    def prepare(self, text: str, topics: dict[str, str], context: dict | None = None) -> tuple:
        context = context or {}
        action_instructions = context.get("action_instructions", self.action_instructions)
        # state 只保留 body：把场景键塞进 state 会稀释“其他闲聊”选项的竞争力，
        # 明显闲聊句被放行；场景与用户关注点改并入话题问题的指令通道
        state = {"body": text}
        scene = (
            "课堂学习；保留知识解释、定义、实例和操作步骤"
            if action_instructions == LEARNING_ACTION_INSTRUCTIONS
            else "会议讨论；保留事实、观点、问题、结论和明确待办"
        )
        focus = context.get("focus") or "；".join(topics)
        questions = self.build_questions(topics, action_instructions, scene, focus)
        for name, question in questions.items():
            rules = [rule["text"] for rule in context.get("rules", []) if rule["dimension"] == name]
            if rules:
                question.instructions += " 用户判断规则：" + "；".join(rules)
        if context.get("previous_context"):
            state = self._with_previous(state, questions, context["previous_context"])
        return state, questions

    def _with_previous(self, state, questions, background):
        session = self.engine.session
        room = min(
            session.max_len
            - len(build_prefix(session.tok, question.normalized(), session.head_max_len)[0])
            - 1
            for question in questions.values()
        )
        left, right = 0, len(background)
        while left < right:
            length = (left + right + 1) // 2
            candidate = {**state, "指代背景": background[-length:]}
            if len(session.tok.encode(serialize_state(candidate))) <= room:
                left = length
            else:
                right = length - 1
        return {**state, "指代背景": background[-left:]} if left else state

    def validate_context(self, topics: dict[str, str], context: dict) -> None:
        state, questions = self.prepare("", topics, context)
        session = self.engine.session
        for question in questions.values():
            build_sequence(
                session.tok, state, question.normalized(), session.max_len, session.head_max_len
            )

    def decide(
        self, text: str, topics: dict[str, str], effective: dict, context: dict | None = None
    ) -> SegmentDecision:
        context = context or {}
        state, questions = self.prepare(text, topics, context)
        result = self.evaluate_prepared(state, questions, context)
        if result.engine_notes.get("body_batched"):
            state = {**state, "正文分批": len(result.engine_notes["batches"])}
        topic_o = result.outcome("topic")
        density_o = result.outcome("density")
        action_o = result.outcome("action")

        return self.classify(
            topics, effective, context, state, result, topic_o, density_o, action_o
        )

    def evaluate_prepared(self, state, questions, context):
        text = state["body"]
        session = self.engine.session
        if getattr(session, "tok", None) is None:
            return self.evaluate(state, questions)
        room = self._body_room(questions)
        body_tokens = len(session.tok.encode(serialize_state({"body": text})))
        if body_tokens <= room:
            result = self.evaluate(state, questions)
        else:
            # 正文超出模型输入预算：沿句子边界分批推理后聚合，
            # 全部正文保留在某个批次里，不截断、不丢弃、不抬高 max_len。
            result = self._evaluate_batched(text, questions, context, room)
        return result

    def _body_room(self, questions) -> int:
        """三题共享同一输入序列，正文可用预算取各题剩余空间的最小值。"""
        session = self.engine.session
        return min(
            session.max_len
            - len(build_prefix(session.tok, question.normalized(), session.head_max_len)[0])
            - 1
            for question in questions.values()
        )

    def _split_body(self, text: str, room: int) -> list[str]:
        """保留句子边界；长句按实际 token 预算切分，每批完整保留原文字符。"""
        tok = self.engine.session.tok

        def fits(body):
            return len(tok.encode(serialize_state({"body": body}))) <= room

        sentences = re.split(r"(?<=[。！？；!?;\n])|(?<=\.)(?=\s|$)", text)
        batches: list[str] = []
        current = ""
        for sentence in sentences:
            if fits(current + sentence):
                current += sentence
                continue
            if current:
                batches.append(current)
                current = ""
            while not fits(sentence):
                left, right = 0, len(sentence)
                while left < right:
                    middle = (left + right + 1) // 2
                    if fits(sentence[:middle]):
                        left = middle
                    else:
                        right = middle - 1
                if not left:
                    raise PromptBudgetError(
                        "当前问题的正文预算不足以容纳一个字符；请缩短场景或规则"
                    )
                batches.append(sentence[:left])
                sentence = sentence[left:]
            current = sentence
        if current:
            batches.append(current)
        return batches

    def _evaluate_batched(self, text: str, questions, context: dict, room: int) -> DecisionResult:
        """分批推理：话题取置信度最高的批次，密度取最高分批，行动项取 P(true) 最高的批。"""
        background = context.get("previous_context") or ""
        batches = self._split_body(text, room)
        outcomes = []
        latency = 0.0
        usage: dict = {}
        per_batch = []
        for index, chunk in enumerate(batches):
            state_i = {"body": chunk}
            if index == 0 and background:
                state_i = self._with_previous(state_i, questions, background)
            # 使用当前路由的判断流程，混合模式的逐题兜底也在每一批执行。
            result = self.evaluate(state_i, questions)
            outcomes.append(result.outcomes)
            latency += result.latency_ms
            usage.update(result.prompt_usage)
            action = result.outcomes["action"]
            per_batch.append(
                {
                    "batch": index + 1,
                    "chars": len(chunk),
                    "topic": result.outcomes["topic"].answer,
                    "density": result.outcomes["density"].answer,
                    "action_p_true": action.probabilities[1 if action.qtype == "noul" else 0],
                    "latency_ms": result.latency_ms,
                    "prompt_usage": result.prompt_usage,
                    "engine_notes": result.engine_notes,
                }
            )
        topic_o = max((o["topic"] for o in outcomes), key=lambda o: o.confidence)
        density_o = max((o["density"] for o in outcomes), key=lambda o: float(o.answer))
        action_o = max(
            (o["action"] for o in outcomes),
            key=lambda o: float(o.probabilities[1 if o.qtype == "noul" else 0]),
        )
        return DecisionResult(
            outcomes={"topic": topic_o, "density": density_o, "action": action_o},
            latency_ms=latency,
            prompt_usage={**usage, "body_batches": len(batches)},
            engine_notes={
                "body_batched": True,
                "batches": per_batch,
                "decision_engine": per_batch[0]["engine_notes"].get("decision_engine", "laya"),
                "rescued": sorted(
                    {
                        name
                        for batch in per_batch
                        for name in batch["engine_notes"].get("rescued", [])
                    }
                ),
                "reason": "正文与场景超出单次输入预算，按句子边界分批推理并聚合",
            },
        )

    def evaluate(self, state, questions):
        contextual_result = self.engine.predict(
            state, {name: questions[name] for name in ("topic", "density")}
        )
        # 任务只判断当前发言，前文中的作业不能变成当前句的新任务。
        content_result = self.engine.predict(
            {"body": state["body"]}, {"action": questions["action"]}
        )
        return DecisionResult(
            outcomes={**contextual_result.outcomes, **content_result.outcomes},
            latency_ms=contextual_result.latency_ms + content_result.latency_ms,
            prompt_usage={**contextual_result.prompt_usage, **content_result.prompt_usage},
        )

    def classify(self, topics, effective, context, state, result, topic_o, density_o, action_o):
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
        action_prob = float(action_o.probabilities[1 if action_o.qtype == "noul" else 0])
        reasons: list[str] = []
        action_bar = self.base["action"]["min_confidence"]
        task_uncertain = action_bar - 0.15 <= action_prob < action_bar
        outside_candidate = (
            context.get("scope_explicit", True)
            and chat_prob >= best_topic_prob + self.base["topic"]["off_topic_margin"]
            and chat_prob >= effective["topic_min_confidence"]
        )
        off_topic = outside_candidate and chat_prob >= self.base["topic"]["reject_min_confidence"]

        if not off_topic and self.policy.get("low_confidence_pass", True):
            bar = self.policy.get("low_confidence_bar", 0.35)
            checked = (topic_o, action_o)
            if action_prob < action_bar:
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
                    scene=state,
                    review_required=True,
                    context=context,
                    effective=effective,
                )

        label = "normal"
        action_item = False
        reported_topic = best_topic
        if outside_candidate and not off_topic:
            reasons.append("相关性判断仍有冲突，保留原句待复核")
        if off_topic:
            reasons.append(f"话题偏离：闲聊概率 {chat_prob:.2f} 高于最优话题 {best_topic_prob:.2f}")
            label = "filtered"
            reported_topic = CHAT_OPTION
        elif action_prob >= action_bar and (
            not context.get("scope_explicit", True) or best_topic_prob > chat_prob
        ):
            reasons.append(f"检出行动项（P={action_prob:.2f}）")
            label = "high_value"
            action_item = True
        elif density < effective["keep_min"]:
            reasons.append(f"密度评分 {density:.1f} 较低；缺少独立跑题证据，保留原句待复核")
        elif density >= effective["high_value"]:
            reasons.append(
                "信息密度 {:.1f} 达到高价值阈值 {:.1f}".format(density, effective["high_value"])
            )
            label = "high_value"
        if task_uncertain:
            reasons.append("任务判断接近确认门槛，保留原句待复核")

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
            scene=state,
            review_required=(
                (label != "filtered" and density < effective["keep_min"])
                or (off_topic and action_prob >= action_bar)
                or not context.get("scope_explicit", True)
                or (outside_candidate and not off_topic)
                or task_uncertain
            ),
            context=context,
            effective=effective,
        )

    def _pack(
        self, label, topic, density, action_prob, action_item, reasons, result, **raw
    ) -> SegmentDecision:
        details = {
            "decision_policy": "scene_constraints_v3",
            "prompt_usage": result.prompt_usage,
            "engine_notes": result.engine_notes,
            "scene_input": raw["scene"],
            "review_required": raw["review_required"],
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
            "applied_rules": raw["context"].get("rules", []),
            "task_input": {"body": raw["scene"]["body"]},
            "dimensions": {
                "relevance": {
                    "model_choice": raw["topic_o"].answer,
                    "confidence": raw["topic_o"].confidence,
                    "outside_probability": raw["chat_prob"],
                    "scope_explicit": raw["context"].get("scope_explicit", True),
                },
                "value": {"score": density, "confidence": raw["density_o"].confidence},
                "task": {
                    "model_choice": raw["action_o"].answer,
                    "probability": action_prob,
                    "confidence": raw["action_o"].confidence,
                },
                "uncertainty": {
                    "review_required": raw["review_required"],
                    "low_confidence_dimensions": [
                        outcome.name
                        for outcome in (raw["topic_o"], raw["density_o"], raw["action_o"])
                        if outcome.confidence < self.policy.get("low_confidence_bar", 0.35)
                    ],
                },
            },
            "program_policy": {
                "label": label,
                "action_item": action_item,
                "reasons": list(reasons),
                "thresholds": {
                    **raw["effective"],
                    "action_min_confidence": self.base["action"]["min_confidence"],
                    "reject_min_confidence": self.base["topic"]["reject_min_confidence"],
                },
            },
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
