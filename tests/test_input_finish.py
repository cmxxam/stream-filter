from stream_filter.segmenter.buffer_manager import BufferManager


def test_end_of_recording_emits_short_tail_once():
    buffer = BufferManager({"min_chars": 6})
    assert buffer.feed("结束") == []
    assert buffer.finish() == ["结束"]
    assert buffer.finish() == []
