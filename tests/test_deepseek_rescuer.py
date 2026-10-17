import pytest

from stream_filter.decision.jev_engine import validated_outcomes
from stream_filter.decision.types import Question


def choice_question():
    return Question(
        name="topic",
        qtype="choice",
        instructions="哪项符合当前发言？",
        criteria={"技术方案": "系统设计", "其他闲聊": "无关内容"},
    )


def score_question():
    return Question(
        name="density",
        qtype="score",
        instructions="信息密度评分",
        criteria=["低", "中", "高"],
    )


def test_choice_outcome_keeps_selected_option():
    outcomes = validated_outcomes(
        {"topic": choice_question()},
        {
            "topic": {
                "answer": "技术方案",
                "probabilities": {"技术方案": 0.8, "其他闲聊": 0.2},
                "confidence": 0.8,
            }
        },
    )
    assert outcomes["topic"].answer == "技术方案"
    assert outcomes["topic"].confidence == 0.8
    assert outcomes["topic"].raw_confidence == 0.8


def test_score_value_maps_to_ten_level_scale():
    outcomes = validated_outcomes(
        {"density": score_question()},
        {
            "density": {
                "answer": 2,
                "probabilities": {"0": 0.1, "1": 0.2, "2": 0.7},
                "confidence": 0.7,
            }
        },
    )
    assert outcomes["density"].answer == 10.0


def test_choice_outside_candidates_rejected():
    with pytest.raises(ValueError):
        validated_outcomes(
            {"topic": choice_question()},
            {
                "topic": {
                    "answer": "不存在",
                    "probabilities": {"技术方案": 0.8, "其他闲聊": 0.2},
                    "confidence": 0.8,
                }
            },
        )


def test_score_out_of_range_rejected():
    with pytest.raises(ValueError):
        validated_outcomes(
            {"density": score_question()},
            {
                "density": {
                    "answer": 3,
                    "probabilities": {"0": 0.4, "1": 0.3, "2": 0.3},
                    "confidence": 0.5,
                }
            },
        )


def test_probabilities_must_sum_to_one():
    with pytest.raises(ValueError):
        validated_outcomes(
            {"topic": choice_question()},
            {
                "topic": {
                    "answer": "技术方案",
                    "probabilities": {"技术方案": 0.5, "其他闲聊": 0.2},
                    "confidence": 0.5,
                }
            },
        )


def test_missing_confidence_rejected():
    with pytest.raises(ValueError):
        validated_outcomes(
            {"topic": choice_question()},
            {"topic": {"answer": "技术方案", "probabilities": {"技术方案": 0.8, "其他闲聊": 0.2}}},
        )


def test_deepseek_engine_predicts_valid_payload():
    from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine

    content = (
        '{"topic": {"answer": "技术方案", "probabilities": {"技术方案": 0.9, "其他闲聊": 0.1}, "confidence": 0.9},'
        ' "density": {"answer": 2, "probabilities": {"0": 0.1, "1": 0.2, "2": 0.7}, "confidence": 0.7}}'
    )
    engine = DeepSeekDecisionEngine({"model": "deepseek-flash"})
    questions = {"topic": choice_question(), "density": score_question()}
    result = engine.parse_response(content, questions)
    assert result["topic"].answer == "技术方案"
    assert result["density"].answer == 10.0
    user = engine.build_prompt({"body": "今天讨论缓存方案"}, questions)
    assert "缓存方案" in user and "topic" in user and "density" in user


def test_deepseek_engine_rejects_incomplete_answers():
    from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine

    content = '{"topic": {"answer": "技术方案", "probabilities": {"技术方案": 1.0, "其他闲聊": 0.0}, "confidence": 1.0}}'
    engine = DeepSeekDecisionEngine({"model": "deepseek-flash"})
    with pytest.raises(ValueError):
        engine.parse_response(content, {"topic": choice_question(), "density": score_question()})


def test_deepseek_engine_rejects_unparseable_reply():
    from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine

    engine = DeepSeekDecisionEngine({"model": "deepseek-flash"})
    with pytest.raises(ValueError):
        engine.parse_response("无效JSON", {"topic": choice_question()})


def test_deepseek_engine_validates_request_shape():
    from stream_filter.decision.deepseek_engine import DeepSeekDecisionEngine

    engine = DeepSeekDecisionEngine({"model": "deepseek-flash"})
    body = engine.request_body(
        {"body": "内容"},
        {"topic": choice_question(), "density": score_question()},
    )
    assert body["model"] == "deepseek-flash"
    assert set(body["questions"]) == {"topic", "density"}
