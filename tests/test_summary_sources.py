import json

import pytest
from pydantic import ValidationError

from stream_filter.config import load_config
from stream_filter.filter.buffers import KeptSegment
from stream_filter.llm.schema import parse_summary, prepare_summary_input
from stream_filter.llm.summarizer import Summarizer


def test_summary_retains_sources_and_unknown_action_fields():
    batch = prepare_summary_input(
        [KeptSegment("周五之前提交五百条标注。", "项目进度", "high_value", True, 12, 8.4)],
        2400,
    )
    response = json.dumps(
        {
            "items": [{"content": "标注目标为五百条。", "source_seqs": [12]}],
            "actions": [
                {
                    "content": "提交五百条标注。",
                    "source_seqs": [12],
                    "owner": None,
                    "deadline": "周五之前",
                }
            ],
        },
        ensure_ascii=False,
    )
    result = parse_summary(response, batch, 1200)
    assert result.covered == (12,)
    assert result.document.actions[0].owner is None
    assert result.document.actions[0].deadline == "周五之前"
    assert result.document.items[0].source_seqs == (12,)
    assert result.summary == (
        "【要点】\n- 标注目标为五百条。\n"
        "【行动项】\n- 提交五百条标注。（负责人：未说明；期限：周五之前）"
    )


def test_input_budget_and_coverage_match_the_exact_serialized_request():
    older = KeptSegment("上周已完成接口设计。", "项目进度", "normal", False, 1, 4.0)
    latest = KeptSegment(
        '周五提交"五百条"标注。\n需要抽检。', "项目进度", "high_value", True, 2, 8.4
    )
    single = prepare_summary_input([latest], 2400)
    limited = prepare_summary_input([older, latest], len(single.user_text))
    assert limited.covered == (2,)
    assert limited.user_text == single.user_text
    assert json.loads(limited.user_text)["sources"][0]["text"] == latest.text
    with pytest.raises(ValueError, match="超过"):
        prepare_summary_input([latest], len(single.user_text) - 1)
    with pytest.raises(ValueError, match="未传入"):
        parse_summary(
            '{"items":[{"content":"上周完成接口。","source_seqs":[1]}],"actions":[]}',
            limited,
            1200,
        )


@pytest.mark.parametrize(
    "raw",
    [
        '{"items":[],"actions":[]}',
        '{"items":[{"content":" ","source_seqs":[12]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":[]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":[12,12]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":[true]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":["12"]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":[0]}],"actions":[]}',
        '{"items":[{"content":"任务","source_seqs":[12]}],"actions":[],"extra":1}',
        '{"items":[],"actions":[{"content":"任务","source_seqs":[12]}]}',
        '{"items":[],"actions":[{"content":"任务","source_seqs":[12],"owner":" ","deadline":null}]}',
        '```json\n{"items":[],"actions":[]}\n```',
        '{"items":',
    ],
)
def test_invalid_model_document_is_rejected_without_repair(raw):
    batch = prepare_summary_input(
        [KeptSegment("周五之前提交五百条标注。", "项目进度", "high_value", True, 12, 8.4)],
        2400,
    )
    with pytest.raises(ValidationError):
        parse_summary(raw, batch, 1200)


def test_summary_limit_does_not_truncate_content_or_source_fields():
    batch = prepare_summary_input(
        [KeptSegment("完成测试。", "项目进度", "normal", False, 1, 4.0)], 2400
    )
    raw = '{"items":[{"content":"完成测试。","source_seqs":[1]}],"actions":[]}'
    with pytest.raises(ValueError, match="字符上限"):
        parse_summary(raw, batch, 5)


@pytest.mark.parametrize("budget", [0, -1, True, 2.5])
def test_invalid_input_budget_fails(budget):
    with pytest.raises(ValueError, match="正整数"):
        prepare_summary_input(
            [KeptSegment("完成测试。", "项目进度", "normal", False, 1, 4.0)], budget
        )


def test_duplicate_input_identifiers_and_empty_input_fail():
    segment = KeptSegment("完成测试。", "项目进度", "normal", False, 1, 4.0)
    with pytest.raises(ValueError, match="重复"):
        prepare_summary_input([segment, segment], 2400)
    with pytest.raises(ValueError, match="空片段"):
        prepare_summary_input([], 2400)


def test_summarizer_rejects_oversized_input_before_requesting_the_provider():
    config = load_config()
    config["llm"]["provider"] = "ollama"
    config["filter"]["history_tokens"] = 1
    summarizer = Summarizer(config)
    with pytest.raises(ValueError, match="超过摘要输入字符预算"):
        summarizer.summarize([KeptSegment("完成测试。", "项目进度", "normal", False, 1, 4.0)])
