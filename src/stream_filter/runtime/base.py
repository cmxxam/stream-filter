from abc import ABC, abstractmethod


class DecisionSession(ABC):
    """推理会话的统一接口。新增运行时（MLX/OpenVINO/MNN/WebGPU）时实现同一接口即可接入，
    core/decision/ 只依赖本接口。各实现必须通过 tests/test_parity.py 的 fixtures 验证输出一致。
    """

    @abstractmethod
    def load(self) -> None:
        """加载模型与 tokenizer，完成预热。失败就地抛出错误。"""

    @abstractmethod
    def predict(self, state, questions: dict[str, dict]) -> dict:
        """对同一 state 批量回答多个类型化问题。

        questions: {问题名: {"t": choice|score|noul, "ins": 指令, "crit": 候选/量表, "labels": noul 可选}}
        返回: {"answers": {问题名: {"answer": ..., "probabilities": [...], "confidence": ...}},
              "latency_ms": float}
        """

    @abstractmethod
    def unload(self) -> None:
        """释放推理资源。"""
