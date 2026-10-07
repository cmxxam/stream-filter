import pytest

from stream_filter.state.topic_tracker import TopicTracker

TOPICS = {
    "技术方案": "系统设计与实现",
    "项目进度": "任务与时间节点",
}


def make_tracker():
    return TopicTracker(dict(TOPICS), confirm_votes=2)


def test_initial_state():
    tracker = make_tracker()
    assert tracker.current == "技术方案"


def test_switch_needs_confirm_votes():
    tracker = make_tracker()
    assert tracker.observe("项目进度") is None
    event = tracker.observe("项目进度")
    assert event == {"event": "topic_switch", "from": "技术方案", "to": "项目进度"}


def test_chat_never_switches():
    tracker = make_tracker()
    for _ in range(5):
        assert tracker.observe("其他闲聊") is None
    assert tracker.current == "技术方案"


def test_single_vote_does_not_switch():
    tracker = make_tracker()
    tracker.observe("项目进度")
    tracker.observe("技术方案")
    tracker.observe("项目进度")
    assert tracker.current == "技术方案"


def test_add_topic_limit():
    tracker = make_tracker()
    for i in range(8):
        tracker.add_topic(f"话题{i}", "描述")
    with pytest.raises(ValueError):
        tracker.add_topic("超限", "描述")


def test_duplicate_topic_rejected():
    tracker = make_tracker()
    with pytest.raises(ValueError):
        tracker.add_topic("技术方案", "重复")
