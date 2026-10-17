import os
import time

from stream_filter.decision.cascade_router import CascadeRouter

# Laya 主判 + 兜底引擎重判的默认参数：置信度低于该值的题目交给兜底引擎重判；
# Laya 本轮总耗时超过该值时，本轮全部可外发题目都交给兜底引擎
DEFAULT_RESCUE_BAR = 0.5
DEFAULT_LAYA_TIMEOUT_MS = 2500

RESCUE_CAPABLE_QTYPES = {"choice", "score"}


class HybridCascadeRouter(CascadeRouter):
    """Laya 先判，低置信或超时的题目交给兜底引擎（Jev 或 DeepSeek）重判。

    兜底引擎密钥缺失或请求失败时保留 Laya 结果继续决策，原因写入
    engine_notes 随决策落库；noul 型任务题兜底引擎不支持，始终采用 Laya 结果。
    """

    def __init__(
        self,
        engine,
        thresholds: dict,
        action_instructions: str,
        rescuer,
        rescue_bar: float = DEFAULT_RESCUE_BAR,
        laya_timeout_ms: float = DEFAULT_LAYA_TIMEOUT_MS,
    ):
        super().__init__(engine, thresholds, action_instructions)
        if not 0 < rescue_bar < 1:
            raise ValueError("兜底重判置信度阈值必须在0到1之间")
        if not 100 <= laya_timeout_ms <= 60000:
            raise ValueError("Laya超时阈值必须为100至60000毫秒")
        self.rescuer = rescuer
        self.rescue_bar = rescue_bar
        self.laya_timeout_ms = laya_timeout_ms

    def evaluate(self, state, questions):
        result = super().evaluate(state, questions)
        notes: dict = {"decision_engine": "hybrid", "rescue_bar": self.rescue_bar}
        candidates = [
            name
            for name, outcome in result.outcomes.items()
            if outcome.qtype in RESCUE_CAPABLE_QTYPES
        ]
        weak = [name for name in candidates if result.outcomes[name].confidence < self.rescue_bar]
        if result.latency_ms > self.laya_timeout_ms:
            notes["laya_timeout"] = round(result.latency_ms, 1)
            weak = candidates
        if not weak:
            notes["rescued"] = []
            result.engine_notes = notes
            return result
        credential = os.environ.get(getattr(self.rescuer, "credential_env", "JEV_API_KEY"), "")
        if not credential:
            notes["rescued"] = []
            notes["rescuer_skipped"] = (
                f"未配置{getattr(self.rescuer, 'credential_env', 'JEV_API_KEY')}，保留Laya结果"
            )
            result.engine_notes = notes
            return result
        started = time.monotonic()
        try:
            contextual = (
                weak if set(state) == {"body"} else [name for name in weak if name != "action"]
            )
            rescue_results = []
            if contextual:
                rescue_results.append(
                    self.rescuer.predict(state, {name: questions[name] for name in contextual})
                )
            if "action" in weak and "action" not in contextual:
                rescue_results.append(
                    self.rescuer.predict({"body": state["body"]}, {"action": questions["action"]})
                )
        except Exception as error:
            # 兜底是外部服务：请求失败属预期内降级，保留 Laya 结果，
            # 错误原因随决策落库，不让单句决策丢失
            notes["rescued"] = []
            notes["rescuer_error"] = f"{type(error).__name__}: {error}"
            result.engine_notes = notes
            return result
        notes["rescued"] = weak
        notes["rescuer_model"] = rescue_results[0].prompt_usage.get("model", "")
        notes["rescuer_latency_ms"] = round(sum(value.latency_ms for value in rescue_results), 1)
        notes["laya_latency_ms"] = round(result.latency_ms, 1)
        notes["total_ms"] = round(result.latency_ms + (time.monotonic() - started) * 1000, 1)
        for rescue_result in rescue_results:
            result.outcomes.update(rescue_result.outcomes)
        result.latency_ms = notes["total_ms"]
        result.engine_notes = notes
        return result

    def _pack(self, label, topic, density, action_prob, action_item, reasons, result, **raw):
        decision = super()._pack(
            label, topic, density, action_prob, action_item, reasons, result, **raw
        )
        decision.details["decision_engine"] = "hybrid"
        decision.details["engine_notes"] = result.engine_notes
        return decision
