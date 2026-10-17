import pytest

from stream_filter.config import REPO_ROOT

MODELS = REPO_ROOT / "models" / "fp16" / "model.onnx"

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not MODELS.exists(), reason="缺少 models/fp16/model.onnx，先运行 scripts/download_models.py"
    ),
]


@pytest.fixture(scope="module")
def engine():
    from stream_filter.config import load_config
    from stream_filter.decision.laya_engine import LayaEngine

    config = load_config()
    config["decision"] = dict(config["decision"])
    engine_instance = LayaEngine.from_config(config)
    engine_instance.load()
    yield engine_instance
    engine_instance.unload()


def test_three_primitives_on_action_sentence(engine):
    from stream_filter.config import load_thresholds
    from stream_filter.decision.cascade_router import CHAT_OPTION, CascadeRouter

    router = CascadeRouter(engine, load_thresholds())
    topics = {"技术方案": "讨论系统设计与实现细节", "项目进度": "任务状态与时间节点"}
    effective = {
        "keep_min": 2.5,
        "high_value": 7.0,
        "topic_min_confidence": 0.45,
    }
    decision = router.decide(
        "接口延迟实测十五毫秒，周四之前把测试报告发给全组。", topics, effective
    )
    assert decision.label in ("normal", "high_value")
    assert decision.topic in topics or decision.topic == CHAT_OPTION
    assert 0.0 <= decision.density <= 10.0
    assert 0.0 <= decision.action_probability <= 1.0
    assert decision.latencies_ms > 0


def test_chitchat_gets_filtered_at_high_strength(engine):
    from stream_filter.config import load_thresholds
    from stream_filter.decision.cascade_router import CHAT_OPTION, CascadeRouter

    router = CascadeRouter(engine, load_thresholds())
    topics = {"技术方案": "讨论系统设计与实现细节"}
    effective = {
        "keep_min": 5.0,
        "high_value": 7.0,
        "topic_min_confidence": 0.60,
    }
    decision = router.decide(
        "昨天食堂新出的麻辣香锅真好吃，你们有空一定要去试试。", topics, effective
    )
    assert decision.label == "filtered"
    assert decision.topic == CHAT_OPTION
    assert decision.reasons


def test_answer_consistency_across_runs(engine):
    from stream_filter.decision.types import Question

    state = {"body": "模型权重太大导致推理延迟高。"}
    questions = {
        "n": Question(
            name="n", qtype="noul", instructions="这句话是否包含会后要执行的事项。", criteria=None
        ),
    }
    first = engine.predict(state, questions)
    second = engine.predict(state, questions)
    assert first.outcomes["n"].answer == second.outcomes["n"].answer
    assert first.outcomes["n"].probabilities == second.outcomes["n"].probabilities


@pytest.mark.parametrize(
    ("text", "previous", "expected"),
    [
        (
            "那么今天这个课堂练习完成部分呢，是必刷题的八十六到八十七页啊，第一到第五题。",
            "今天开始学习第三课时。",
            True,
        ),
        ("请大家在周五前完成第三章的练习题并提交。", "今天学习数据库的函数依赖。", True),
        ("大家听明白了吗？", "请大家在周五前完成第三章的练习题并提交。", False),
        ("本周没有课后作业。", "上周布置了第三章练习题。", False),
        ("学生昨天已经交了作业。", "今天检查作业。", False),
        ("这里要把白菜焯水，然后再放入清汤。", "现在讲制作步骤。", False),
    ],
)
def test_learning_tasks_follow_current_sentence(engine, text, previous, expected):
    from stream_filter.config import load_thresholds
    from stream_filter.decision.cascade_router import LEARNING_ACTION_INSTRUCTIONS, CascadeRouter

    router = CascadeRouter(engine, load_thresholds(), LEARNING_ACTION_INSTRUCTIONS)
    decision = router.decide(
        text,
        {"课程内容": "当前课程的知识讲解、例题和学习要求"},
        {"keep_min": 2.5, "high_value": 3.6, "topic_min_confidence": 0.525},
        {"scope_explicit": False, "previous_context": previous},
    )
    assert decision.action_item is expected, decision.details
