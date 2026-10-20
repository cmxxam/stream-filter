import json

import pytest
from pydantic import ValidationError

from stream_filter.llm.meeting_map import audit_sections


def test_uncertain_addition_is_preserved_without_becoming_confirmed_content():
    detail = "会议要求周五提交报告。" * 40
    source = {"source_id": 1, "text": detail, "revised": detail, "revision": 1}
    raw = json.dumps(
        {
            "verdicts": [],
            "additions": [
                {"title": "报告期限", "detail": detail, "kind": "uncertain", "source_ids": [1]}
            ],
        },
        ensure_ascii=False,
    )
    sections, audit = audit_sections(raw, [], [source], [])
    assert sections == []
    record = audit["records"][0]
    assert record["detail"] == detail
    assert record["status"] == record["original_kind"] == "uncertain"
    assert record["source_ids"] == [1]


@pytest.mark.parametrize("kind", ["knowledge", "decision", "action", "question", "context"])
def test_valid_content_kinds_keep_their_semantics(kind):
    source = {"source_id": 1, "text": "周五提交报告。", "revised": "周五提交报告。"}
    raw = json.dumps(
        {
            "verdicts": [],
            "additions": [
                {"title": "提交报告", "detail": source["text"], "kind": kind, "source_ids": [1]}
            ],
        }
    )
    sections, audit = audit_sections(raw, [], [source], [])
    assert sections[0]["points"][0]["kind"] == kind
    assert audit["records"][0]["status"] == "supported"
    assert "original_kind" not in audit["records"][0]


def test_other_invalid_kinds_still_fail_validation():
    raw = json.dumps(
        {
            "verdicts": [],
            "additions": [
                {"title": "报告", "detail": "提交报告", "kind": "invalid", "source_ids": [1]}
            ],
        }
    )
    with pytest.raises(ValidationError):
        audit_sections(raw, [], [], [])
