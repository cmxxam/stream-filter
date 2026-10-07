import json
import math
import warnings
from pathlib import Path

from .types import QTYPE_NAMES, QTYPES

# 拟合出的温度低于 1 会反向锐化 logits。仓库里出现过 0.1006 的分桶值，
# 会把 0.24 的顶部概率发布成 0.99，置信度门控完全失真，因此钳制在这个区间。
TEMP_MIN = 0.5
TEMP_MAX = 5.0


def clamp_temperature(t) -> float:
    if isinstance(t, bool):
        return 1.0
    try:
        t = float(t)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(t):
        return 1.0
    return min(TEMP_MAX, max(TEMP_MIN, t))


def temp_bucket(qtype: int, k: int) -> str:
    size = "2" if k <= 2 else "3-5" if k <= 5 else "6-10" if k <= 10 else "11+"
    return f"{QTYPE_NAMES[int(qtype)]}:{size}"


class Calibration:
    """温度校准：优先用 (问题类型, 选项数) 分桶温度，缺省回退到按类型温度。

    原始值被钳制时给出警告：被钳制过的温度没有经过验证，相关置信度只能当作未校准。
    """

    def __init__(self, config_path: str | Path):
        self.config_path = Path(config_path)
        with open(self.config_path, encoding="utf-8") as f:
            raw = json.load(f)
        by_type = raw.get("temperature", [1.0, 1.0, 1.0])
        if len(by_type) != len(QTYPES):
            raise ValueError(
                "rl_agent_config.json 的 temperature 必须按 choice/score/noul 给出三个值"
            )
        self.by_type = []
        for t in by_type:
            self.by_type.append(self._clamped(t))
        self.by_options = {}
        for bucket, t in raw.get("temperature_by_options", {}).items():
            self.by_options[bucket] = self._clamped(t, context=bucket)
        self.max_len = int(raw.get("max_len", 1024))
        self.head_max_len = int(raw.get("head_max_len", 256))

    def scale_for(self, qtype: int, k: int) -> float:
        bucket = temp_bucket(qtype, k)
        if bucket in self.by_options:
            return self.by_options[bucket]
        return self.by_type[int(qtype)]

    @staticmethod
    def _clamped(t, context: str = "按类型温度") -> float:
        clamped = clamp_temperature(t)
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            if math.isfinite(float(t)) and not (TEMP_MIN <= float(t) <= TEMP_MAX):
                warnings.warn(
                    f"温度 {t}（{context}）超出 [{TEMP_MIN}, {TEMP_MAX}]，已钳制为 {clamped}，相关置信度按未校准处理",
                    RuntimeWarning,
                    stacklevel=3,
                )
        return clamped
