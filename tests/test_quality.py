import json

import pytest

from stream_filter.config import load_config
from stream_filter.server.quality import (
    ContextSuggestion,
    QualityReport,
    QualityReviewer,
)


def test_quality_report_parses_real_json_and_keeps_valid_annotations():
    raw = json.dumps(
        {
            "annotations": [
                {
                    "source_id": 3,
                    "original": "大排菜",
                    "candidates": ["大白菜"],
                    "reason": "上句提到清洗白菜下锅",
                    "status": "inferred",
                }
            ],
            "context_suggestion": "建议关注白菜的焯水步骤",
        },
        ensure_ascii=False,
    )
    report = QualityReport.model_validate_json(raw)
    assert report.annotations[0].candidates == ["大白菜"]
    assert report.context_suggestion.startswith("建议")


def test_quality_report_rejects_unknown_status():
    with pytest.raises(ValueError):
        QualityReport.model_validate_json(
            json.dumps({"annotations": [{"source_id": 1, "original": "a", "status": "ok"}]})
        )


def test_context_suggestion_parses_topics():
    suggestion = ContextSuggestion.model_validate_json(
        json.dumps(
            {
                "focus": "开水白菜教学",
                "terminology": "吊汤, 娃娃菜",
                "topics": [{"name": "制汤步骤", "description": "清汤熬制"}],
            },
            ensure_ascii=False,
        )
    )
    assert suggestion.topics[0]["name"] == "制汤步骤"


def test_reviewer_unavailable_without_credentials(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    config = load_config()
    reviewer = QualityReviewer(config)
    assert reviewer.available() is False
    assert reviewer.enabled is False


def test_reviewer_reports_missing_key_error(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    reviewer = QualityReviewer(load_config())
    with pytest.raises(RuntimeError, match="保存 DeepSeek 密钥"):
        reviewer.adapter()


def test_render_sentences_keeps_source_ids():
    sentences = [{"source_id": 1, "text": "第一句"}, {"source_id": 2, "text": "第二句"}]
    rendered = QualityReviewer._render_sentences(sentences, 10)
    assert rendered == "[1] 第一句\n[2] 第二句"
