import pytest

from stream_filter.server.meetings import MeetingError, MeetingStore


def test_access_respects_meeting_lock(tmp_path):
    store = MeetingStore(tmp_path / "Meetings")
    meeting = store.create_meeting(None, "访问检查")
    store.check_access(meeting["id"])
    store.lock(meeting["id"], "meeting-access-test")
    with pytest.raises(MeetingError, match="密码"):
        store.check_access(meeting["id"])
    with pytest.raises(MeetingError, match="密码"):
        store.check_access(meeting["id"], "wrong")
    store.check_access(meeting["id"], "meeting-access-test")


def test_access_respects_parent_topic_lock(tmp_path):
    store = MeetingStore(tmp_path / "Meetings")
    store.create_topic("访问检查")
    meeting = store.create_meeting("访问检查", "主题内会议")
    store.lock_topic("访问检查", "topic-access-test")
    with pytest.raises(MeetingError, match="密码"):
        store.check_access(meeting["id"])
    store.check_access(meeting["id"], "topic-access-test")
