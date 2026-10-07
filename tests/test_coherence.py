from stream_filter.segmenter.coherence_scorer import coherence


def test_same_topic_high_coherence():
    score = coherence("分片器用三信号联合判断", "分片器的判断比单看标点稳定")
    assert score > 0.15


def test_different_topics_low_coherence():
    score = coherence("推理延迟受内存带宽限制", "昨天食堂的麻辣香锅真好吃")
    assert score < 0.05


def test_empty_input_is_zero():
    assert coherence("", "任何文本") == 0.0
    assert coherence("任何文本", "") == 0.0
