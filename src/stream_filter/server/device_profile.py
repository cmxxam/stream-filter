import platform
import subprocess
import sys

import psutil

# 内存低于该 GB 时推荐 ONNX int8 上下文模型：MLX 与 Laya、流式识别同驻内存
# 互相挤压，小内存机型冷启动明显变慢
MLX_MEMORY_FLOOR_GB = 12.0

# 增强录音对照（1.7B）只在充足内存机型上推荐
RECHECK_MEMORY_FLOOR_GB = 16.0


def _macos_chip() -> str:
    return subprocess.run(
        ["sysctl", "-n", "machdep.cpu.brand_string"],
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    ).stdout.strip()


def detect() -> dict:
    """采集机型信息：系统、架构、芯片与内存。全部为只读系统查询。"""
    system_name = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    profile = {
        "platform": system_name,
        "machine": platform.machine() or "unknown",
        "chip": platform.processor() or "unknown",
        "memory_gb": round(psutil.virtual_memory().total / 1024**3, 1),
    }
    if system_name == "macos":
        profile["chip"] = _macos_chip()
    return profile


def recommend_models(profile: dict, installed_ids: set[str]) -> dict[str, bool]:
    """按机型与内存给出每个模型的推荐标记（纯函数，供端点与测试共用）。"""
    machine = profile.get("machine", "")
    memory = profile.get("memory_gb", 0.0)
    apple_silicon = profile.get("platform") == "macos" and machine == "arm64"
    mlx_ready = apple_silicon and memory >= MLX_MEMORY_FLOOR_GB

    recommended = {
        "zipformer": True,
        "sensevoice": True,
        "campplus": True,
        "laya-fp16": True,
        # 实时上下文识别：大内存 Apple Silicon 用 MLX 加速，其余用 ONNX int8
        "qwen3-mlx": mlx_ready,
        "qwen3": not mlx_ready,
        "faster-whisper-small": memory >= 8.0,
    }
    if apple_silicon:
        recommended["qwen3-mlx-recheck"] = memory >= RECHECK_MEMORY_FLOOR_GB
        recommended["qwen3-recheck"] = memory < RECHECK_MEMORY_FLOOR_GB
    else:
        recommended["qwen3-recheck"] = memory >= RECHECK_MEMORY_FLOOR_GB
        recommended["qwen3-mlx-recheck"] = False
    # recommended 只表达「该机型适合安装」：互斥变体（MLX 与 ONNX）不同时推荐，
    # 已安装状态由列表里单独的 installed 字段展示，不在这里重复表达
    return {
        model_id: recommended.get(model_id, memory >= 8.0)
        for model_id in sorted(set(recommended) | installed_ids)
    }
