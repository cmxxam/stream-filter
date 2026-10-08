import asyncio

import pytest

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.server.app import create_app


@pytest.mark.models
async def test_raw_transcript_is_available_before_decision_and_preserves_short_tail():
    app = create_app(load_config(), enable_summary=False)
    pipeline = app.state.pipeline
    texts = ["今天讨论全文阅读，所有原文都应保留。", "嗯"]
    async with app.router.lifespan_context(app):
        for index, text in enumerate(texts):
            await pipeline.push_asr_event(
                AsrEvent(kind="line", text=text, start=index * 2.0, end=index * 2.0 + 1)
            )
        assert "".join(item["text"] for item in pipeline.transcript()) == "".join(texts)
        await asyncio.sleep(1.6)
        await pipeline.finish_input()
        assert "".join(item["text"] for item in pipeline.transcript()) == "".join(texts)
        assert any(record.text == "嗯" for record in pipeline.session.segments)
        assert all(item["start"] is not None for item in pipeline.transcript())
