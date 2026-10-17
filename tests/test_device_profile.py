import pytest

from stream_filter.server.device_profile import detect, recommend_models


@pytest.mark.parametrize(
    "machine,platform_name,memory,expect_mlx,expect_onnx",
    [
        ("arm64", "macos", 8.0, False, True),
        ("arm64", "macos", 16.0, True, False),
        ("arm64", "macos", 32.0, True, False),
        ("x86_64", "windows", 16.0, False, True),
    ],
)
def test_contextual_model_recommendation_follows_memory(
    machine, platform_name, memory, expect_mlx, expect_onnx
):
    profile = {
        "platform": platform_name,
        "machine": machine,
        "chip": "测试芯片",
        "memory_gb": memory,
    }
    recommendations = recommend_models(profile, set())
    assert recommendations["qwen3-mlx"] is expect_mlx
    assert recommendations["qwen3"] is expect_onnx


def test_recheck_model_only_recommended_with_enough_memory():
    small = recommend_models(
        {"platform": "macos", "machine": "arm64", "chip": "M1", "memory_gb": 8.0}, set()
    )
    large = recommend_models(
        {"platform": "macos", "machine": "arm64", "chip": "M1 Pro", "memory_gb": 16.0}, set()
    )
    assert small["qwen3-mlx-recheck"] is False
    assert large["qwen3-mlx-recheck"] is True


def test_light_models_recommended_everywhere():
    for profile in (
        {"platform": "macos", "machine": "arm64", "chip": "M1", "memory_gb": 8.0},
        {"platform": "windows", "machine": "AMD64", "chip": "Intel", "memory_gb": 16.0},
    ):
        recommendations = recommend_models(profile, set())
        assert recommendations["zipformer"]
        assert recommendations["sensevoice"]
        assert recommendations["campplus"]
        assert recommendations["laya-fp16"]


def test_installed_models_do_not_break_mutual_exclusion():
    recommendations = recommend_models(
        {"platform": "macos", "machine": "arm64", "chip": "M1", "memory_gb": 8.0},
        {"qwen3-mlx"},
    )
    assert recommendations["qwen3-mlx"] is False
    assert recommendations["qwen3"] is True


def test_detect_reports_this_machine():
    profile = detect()
    assert profile["platform"] in {"macos", "windows", "linux"}
    assert profile["machine"]
    if profile["platform"] == "macos":
        assert profile["memory_gb"] > 0
        assert profile["chip"]
