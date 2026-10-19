import os

import pytest

from stream_filter.config import load_config, load_thresholds
from stream_filter.decision.cascade_router import CascadeRouter
from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine
from stream_filter.decision.hybrid_engine import HybridCascadeRouter
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.prompt_builder import build_sequence, serialize_state

pytestmark = pytest.mark.models
TOPICS = {"课程内容": "知识讲解、实例与操作步骤"}
EFFECTIVE = {"keep_min": 2.5, "high_value": 7, "topic_min_confidence": 0.45}


@pytest.fixture(scope="module")
def engine():
    value = LayaEngine.from_config(load_config())
    value.load()
    yield value
    value.unload()


@pytest.mark.parametrize(
    "text",
    [
        "阈值分割用于图像处理" * 500,
        "开始。" + "阈值分割用于图像处理" * 1500,
        "阈值分割用于图像处理。" * 500,
        "Image processing uses thresholding. " * 500,
        "中文与English混排😀\n" * 500,
    ],
)
def test_every_batch_fits_without_losing_characters(engine, text):
    router = CascadeRouter(engine, load_thresholds())
    _, questions = router.prepare(text, TOPICS)
    batches = router._split_body(text, router._body_room(questions))
    assert "".join(batches) == text
    assert len(batches) > 1
    for chunk in batches:
        state = router._with_previous({"body": chunk}, questions, "必要背景。" * 1000)
        for question in questions.values():
            build_sequence(
                engine.session.tok,
                state,
                question.normalized(),
                engine.session.max_len,
                engine.session.head_max_len,
            )


def test_exact_budget_boundary(engine):
    router = CascadeRouter(engine, load_thresholds())
    _, questions = router.prepare("", TOPICS)
    text = "阈值分割用于图像处理" * 300
    batches = router._split_body(text, router._body_room(questions))
    for chunk in batches:
        assert len(
            engine.session.tok.encode(serialize_state({"body": chunk}))
        ) <= router._body_room(questions)


@pytest.mark.skipif(
    bool(os.environ.get("DEEPSEEK_API_KEY")), reason="此用例只验证未配置密钥的真实混合路径"
)
def test_long_body_keeps_hybrid_evaluation_and_batch_usage(engine):
    router = HybridCascadeRouter(
        engine,
        load_thresholds(),
        "判断明确的任务与截止时间。",
        DeepSeekDecisionEngine(load_config()["llm"]["api"]),
        rescue_bar=0.99,
    )
    decision = router.decide("图像处理课程介绍阈值分割原理" * 160, TOPICS, EFFECTIVE)
    notes = decision.details["engine_notes"]
    assert notes["body_batched"]
    assert notes["decision_engine"] == "hybrid"
    assert decision.details["prompt_usage"]["body_batches"] == len(notes["batches"])
    for batch in notes["batches"]:
        assert batch["engine_notes"]["decision_engine"] == "hybrid"
        assert "rescuer_skipped" in batch["engine_notes"]
        assert {"topic", "density", "action"} <= batch["prompt_usage"].keys()
        assert 0 <= batch["action_p_true"] <= 1
