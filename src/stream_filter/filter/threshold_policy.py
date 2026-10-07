class ThresholdPolicy:
    """过滤强度滑块（0-100）到具体阈值的映射。

    strength 越大保留越严：keep_min 抬高、话题置信度门槛抬高。
    高价值阈值与行动项阈值不随滑块动，保证检出通道稳定。
    """

    def __init__(self, thresholds: dict):
        self.base = thresholds["base"]
        self.slider = thresholds["slider"]
        self.strength = self.slider.get("strength_default", 50)

    def set_strength(self, strength: int) -> None:
        if not 0 <= strength <= 100:
            raise ValueError("过滤强度必须在 0-100 之间")
        self.strength = strength

    def effective(self) -> dict:
        t = self._interp(self.strength)
        return {
            "keep_min": t,
            "high_value": self.base["density"]["high_value"],
            "topic_min_confidence": self._interp_conf(self.strength),
            "action_min_confidence": self.base["action"]["min_confidence"],
        }

    def _interp(self, strength: int) -> float:
        lo, hi = self.slider["keep_min_range"]
        return lo + (hi - lo) * strength / 100

    def _interp_conf(self, strength: int) -> float:
        lo, hi = self.slider["topic_conf_range"]
        return lo + (hi - lo) * strength / 100
