from stream_filter.segmenter.buffer_manager import BufferManager


def make_manager(**overrides):
    config = {
        "min_chars": 6,
        "max_chars": 40,
        "tail_wait_ms": 1500,
        "coherence_threshold": 0.10,
    }
    config.update(overrides)
    return BufferManager(config)


def test_complete_sentence_emits():
    manager = make_manager()
    assert manager.feed("分片器已经完成了。") == ["分片器已经完成了。"]
    assert manager.pending == ""


def test_partial_keeps_buffering():
    manager = make_manager()
    out = manager.feed("分片器")
    assert out == []
    out = manager.feed("已经完成了。")
    assert out == ["分片器已经完成了。"]


def test_short_sentence_merges_with_next():
    manager = make_manager()
    out = manager.feed("好。分片器已经完成了。")
    assert out == ["好。分片器已经完成了。"]


def test_overlong_fragment_forced_out():
    manager = make_manager(max_chars=20)
    out = manager.feed("这一段没有任何标点但是已经超过了二十个字所以强制放行出来")
    assert len(out) >= 2
    assert all(len(segment) <= 20 for segment in out)


def test_flush_expired_releases_pending():
    manager = make_manager(tail_wait_ms=100)
    manager.feed("这句话还没有说完")
    import time

    time.sleep(0.12)
    out = manager.flush_expired()
    assert out == ["这句话还没有说完"]
    assert manager.pending == ""


def test_flush_expired_preserves_tiny_remnant():
    manager = make_manager(tail_wait_ms=50, min_chars=6)
    manager.feed("好的")
    import time

    time.sleep(0.08)
    assert manager.flush_expired() == ["好的"]
    assert manager.pending == ""
