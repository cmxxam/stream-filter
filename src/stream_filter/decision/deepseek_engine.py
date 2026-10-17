import json
import time

from stream_filter.decision.jev_engine import validated_outcomes
from stream_filter.decision.types import DecisionResult


class DeepSeekDecisionEngine:
    """通过 OpenAI 兼容服务回答 choice/score 题目并校验完整概率分布。"""

    credential_env = "DEEPSEEK_API_KEY"

    def __init__(self, api_config: dict):
        self.api_config = dict(api_config)
        self.model = api_config["model"]
        self.credential_env = api_config.get("api_key_env", "DEEPSEEK_API_KEY")

    def request_body(self, state, questions):
        """与 JevEngine.request_body 同形：供 validate_context 预检参数。"""
        prepared = {}
        for name, question in questions.items():
            if question.qtype not in {"choice", "score"}:
                raise ValueError("DeepSeek兜底只接受Choice或Score题目")
            if question.qtype == "choice" and not isinstance(question.criteria, dict):
                raise ValueError("Choice题目需要明确选项字典")
            # 量表按实际级数归一化。
            if question.qtype == "score" and len(question.criteria) < 2:
                raise ValueError("Score量表至少需要2级")
            prepared[name] = {
                "type": question.qtype,
                "instructions": question.instructions,
                "criteria": question.criteria,
            }
        return {"model": self.model, "state": state, "questions": prepared}

    def build_prompt(self, state, questions):
        body = self.request_body(state, questions)
        lines = [
            "你是会议逐句分析判定器。只输出一个JSON对象，不要输出任何其他文字。",
            "对每个问题给出 answer（choice 填候选键；score 填 0 到 级数减一 的数字）、",
            "probabilities（每个候选项的概率，合计为1）、confidence（0到1）。",
            "",
            "发言内容：" + json.dumps(body["state"], ensure_ascii=False),
            "",
            "问题列表：",
        ]
        for name, question in body["questions"].items():
            criteria = (
                "候选：" + json.dumps(question["criteria"], ensure_ascii=False)
                if question["type"] == "choice"
                else "量表：" + json.dumps(question["criteria"], ensure_ascii=False)
            )
            lines.append(f"[{name}] {question['instructions']} {criteria}")
        lines += [
            "",
            '输出格式示例：{"topic": {"answer": "技术方案", "probabilities": {"技术方案": 0.8, "其他闲聊": 0.2}, "confidence": 0.8}}',
        ]
        return "\n".join(lines)

    def predict(self, state, questions):
        from stream_filter.llm.api_adapter import ApiAdapter

        if not questions:
            raise ValueError("DeepSeek兜底需要至少一个问题")
        started = time.monotonic()
        content = ApiAdapter(self.api_config).chat(
            "你是严格的会议内容判定器，只输出JSON。",
            self.build_prompt(state, questions),
            schema={},
        )
        outcomes = self.parse_response(content, questions)
        return DecisionResult(
            outcomes,
            (time.monotonic() - started) * 1000,
            {
                "provider": "deepseek",
                "model": self.model,
                "rubric": "density-normalized-0-10",
                "confidence_policy": "max_probability",
                "engine": "deepseek-rescuer",
            },
        )

    @staticmethod
    def parse_response(content, questions):
        try:
            answers = json.loads(content)
        except json.JSONDecodeError as error:
            raise ValueError("DeepSeek兜底返回了无法解析的内容") from error
        if not isinstance(answers, dict) or set(answers) != set(questions):
            raise ValueError("DeepSeek兜底没有完整覆盖本次问题")
        return validated_outcomes(questions, answers)
