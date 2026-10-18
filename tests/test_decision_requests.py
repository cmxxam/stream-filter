import pytest

from stream_filter.config import load_thresholds
from stream_filter.decision.cascade_router import ACTION_INSTRUCTIONS, LEARNING_ACTION_INSTRUCTIONS
from stream_filter.decision.jev_engine import JevCascadeRouter, JevEngine


@pytest.mark.parametrize("instructions", [ACTION_INSTRUCTIONS, LEARNING_ACTION_INSTRUCTIONS])
def test_jev_scene_request_preserves_context_and_supported_questions(instructions):
    router = JevCascadeRouter(JevEngine(), load_thresholds(), instructions)
    topics = {"数据库课程": "函数依赖、候选键和规范化"}
    context = {
        "focus": "复习函数依赖与候选键",
        "previous_context": "上句讨论了部分函数依赖。",
        "rules": [{"dimension": "action", "text": "仅记录明确布置的练习"}],
    }
    router.validate_context(topics, context)
    state, questions = router.prepare("请完成第三章练习。", topics, context)
    request = router.engine.request_body(state, questions, router.engine.model)
    assert request["state"]["body"] == "请完成第三章练习。"
    assert request["state"]["指代背景"] == context["previous_context"]
    assert context["focus"] in request["questions"]["topic"]["instructions"]
    assert "仅记录明确布置的练习" in request["questions"]["action"]["instructions"]
    assert request["questions"]["action"]["type"] == "choice"
    assert len(request["questions"]["density"]["criteria"]) == 10
