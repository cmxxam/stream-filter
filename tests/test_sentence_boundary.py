from stream_filter.segmenter.sentence_boundary import (
    has_sentence_ending,
    split_sentences,
    trailing_partial,
)


def test_ending_detection():
    assert has_sentence_ending("今天完成了分片器。")
    assert has_sentence_ending("真的吗？")
    assert not has_sentence_ending("今天完成了")
    assert not has_sentence_ending("还在继续，")


def test_split_keeps_punctuation_and_remainder():
    parts = split_sentences("第一句。第二句！还在说")
    assert parts == ["第一句。", "第二句！", "还在说"]


def test_split_consecutive_endings():
    parts = split_sentences("好。就这样。")
    assert parts == ["好。", "就这样。"]


def test_trailing_partial_on_comma():
    assert trailing_partial("接下来我们看，")
    assert not trailing_partial("接下来我们看")
    assert not trailing_partial("接下来我们看。")
