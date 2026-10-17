import pytest

from stream_filter.config import REPO_ROOT, load_config, load_thresholds
from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine
from stream_filter.decision.hybrid_engine import HybridCascadeRouter
from stream_filter.decision.laya_engine import LayaEngine


@pytest.fixture(scope="module")
def engine():
    if not (REPO_ROOT / "models/fp16/model.onnx").is_file():
        pytest.skip("缺少 Laya 本地模型")
    value = LayaEngine.from_config(load_config())
    value.load()
    yield value
    value.unload()


def build_router(engine, **overrides):
    return HybridCascadeRouter(
        engine,
        load_thresholds(),
        "判断当前发言是否明确分配需要执行的工作、负责人或完成期限。",
        DeepSeekDecisionEngine(load_config()["llm"]["api"]),
        **overrides,
    )


@pytest.mark.models
def test_hybrid_without_key_keeps_real_laya(engine, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    decision = build_router(engine, rescue_bar=0.99).decide(
        "周四之前把接口测试报告发给全组。",
        {"技术方案": "系统设计与实现细节", "项目进度": "任务与时间节点"},
        {"keep_min": 2.5, "high_value": 7.0, "topic_min_confidence": 0.45},
    )
    assert decision.details["decision_engine"] == "hybrid"
    notes = decision.details["engine_notes"]
    assert notes["rescued"] == []
    assert "DEEPSEEK_API_KEY" in notes["rescuer_skipped"]


def test_hybrid_rejects_invalid_parameters():
    with pytest.raises(ValueError):
        build_router(LayaEngine.from_config(load_config()), rescue_bar=0)
    with pytest.raises(ValueError):
        build_router(LayaEngine.from_config(load_config()), laya_timeout_ms=10)
