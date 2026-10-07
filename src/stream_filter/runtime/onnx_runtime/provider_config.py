import sys


def default_providers() -> list[str]:
    """按平台挑选 onnxruntime EP。macOS 用 CoreML 会引入首次编译延迟，直接 CPU 最稳。"""
    if sys.platform == "darwin":
        return ["CPUExecutionProvider"]
    return ["CPUExecutionProvider"]
