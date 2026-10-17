import pytest

from stream_filter.server.subtitle_import import (
    SubtitleError,
    parse_sentences,
)


def write_srt(tmp_path, content: str):
    target = tmp_path / "sub.zh.srt"
    target.write_text(content, encoding="utf-8")
    return target


def test_merges_fragmented_subtitle_lines_into_sentences(tmp_path):
    target = write_srt(
        tmp_path,
        "1\n00:00:01,000 --> 00:00:02,000\n这叫部分函数依赖\n\n"
        "2\n00:00:02,100 --> 00:00:03,000\n即x也能决定y\n\n"
        "3\n00:00:03,100 --> 00:00:04,500\n数据库原理。\n\n",
    )
    sentences = parse_sentences(target)
    assert len(sentences) == 1
    assert sentences[0]["text"] == "这叫部分函数依赖即x也能决定y数据库原理。"
    assert sentences[0]["start"] == 1.0
    assert sentences[0]["end"] == 4.5


def test_keeps_sentences_split_by_punctuation_after_min_length(tmp_path):
    target = write_srt(
        tmp_path,
        "1\n00:00:01,000 --> 00:00:04,000\n这叫部分函数依赖，即x也能决定y。\n\n"
        "2\n00:00:05,000 --> 00:00:07,000\n完全函数依赖另说。\n\n",
    )
    sentences = parse_sentences(target)
    assert [s["text"] for s in sentences] == [
        "这叫部分函数依赖，即x也能决定y。",
        "完全函数依赖另说。",
    ]


def test_long_line_is_capped(tmp_path):
    target = write_srt(
        tmp_path,
        "1\n00:00:00,000 --> 00:00:30,000\n" + "长" * 300 + "\n\n",
    )
    sentences = parse_sentences(target)
    assert all(len(s["text"]) <= 140 for s in sentences)
    assert sum(len(s["text"]) for s in sentences) == 300


def test_fetch_rejects_non_public_urls(tmp_path):
    for url in ("file:///etc/passwd", "ftp://example.com/x", "http://127.0.0.1/x"):
        with pytest.raises((ValueError, SubtitleError)):
            from stream_filter.server.subtitle_import import fetch_subtitle_file

            fetch_subtitle_file(url, tmp_path, {})
