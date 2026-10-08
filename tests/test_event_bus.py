import pytest

from stream_filter.pipeline import EventBus


def test_new_device_receives_full_retained_history():
    bus = EventBus()
    for seq in range(1, 601):
        bus.publish({"type": "decision", "seq": seq})

    queue = bus.subscribe()
    received = [queue.get_nowait()["seq"] for _ in range(500)]
    assert received == list(range(101, 601))
    assert queue.empty()


def test_reconnect_receives_only_events_after_cursor():
    bus = EventBus()
    first = bus.subscribe()
    bus.publish({"type": "decision", "seq": 1})
    cursor = first.get_nowait()["event_id"]
    bus.unsubscribe(first)
    bus.publish({"type": "decision", "seq": 2})
    bus.publish({"type": "summary", "covered": [1, 2]})

    resumed = bus.subscribe(cursor)
    assert resumed.get_nowait()["seq"] == 2
    summary = resumed.get_nowait()
    assert summary["covered"] == [1, 2]
    assert resumed.empty()
    live = bus.subscribe(summary["event_id"])
    assert live.empty()
    bus.publish({"type": "decision", "seq": 3})
    assert live.get_nowait()["seq"] == 3


def test_expired_cursor_reports_gap_before_retained_history():
    bus = EventBus(history=2)
    first = bus.subscribe()
    bus.publish({"type": "decision", "seq": 1})
    cursor = first.get_nowait()["event_id"]
    bus.unsubscribe(first)
    for seq in (2, 3, 4):
        bus.publish({"type": "decision", "seq": seq})

    resumed = bus.subscribe(cursor)
    assert resumed.get_nowait() == {
        "type": "stream_gap",
        "reason": "cursor_unavailable",
        "retained": 2,
    }
    assert [resumed.get_nowait()["seq"] for _ in range(2)] == [3, 4]
    assert resumed.empty()


def test_service_restart_reports_gap_even_before_first_new_event():
    previous = EventBus()
    queue = previous.subscribe()
    previous.publish({"type": "decision", "seq": 1})
    cursor = queue.get_nowait()["event_id"]
    restarted = EventBus()
    resumed = restarted.subscribe(cursor)
    assert resumed.get_nowait()["type"] == "stream_gap"
    restarted.publish({"type": "decision", "seq": 1})
    assert resumed.get_nowait()["event_id"] != cursor


def test_slow_device_receives_gap_and_recent_view_without_blocking_other_devices():
    bus = EventBus(history=2)
    slow = bus.subscribe()
    fast = bus.subscribe()
    for seq in (1, 2, 3, 4):
        bus.publish({"type": "decision", "seq": seq})
        assert fast.get_nowait()["seq"] == seq
    assert slow.get_nowait() == {"type": "stream_gap", "reason": "slow_consumer", "retained": 2}
    assert [slow.get_nowait()["seq"] for _ in range(2)] == [3, 4]
    assert slow.empty()


def test_publish_preserves_callers_event_and_assigns_distinct_ids():
    bus = EventBus()
    queue = bus.subscribe()
    event = {"type": "decision", "seq": 1}
    bus.publish(event)
    bus.publish(event)
    assert event == {"type": "decision", "seq": 1}
    assert queue.get_nowait()["event_id"] != queue.get_nowait()["event_id"]


def test_history_must_be_positive():
    with pytest.raises(ValueError, match="事件历史容量"):
        EventBus(history=0)
