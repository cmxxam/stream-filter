import asyncio

import pytest

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.server.app import create_app


@pytest.mark.models
async def test_current_sentence_gets_real_analysis_before_confirmation():
    app = create_app(load_config(), enable_summary=False)
    pipeline = app.state.pipeline
    async with app.router.lifespan_context(app):
        events = pipeline.bus.subscribe()
        await pipeline.push_asr_event(
            AsrEvent(
                kind="partial",
                text="请大家周四之前提交课程实验报告",
                start=0,
                end=4,
            )
        )
        # 本测试验证 partial 会产生对应定格文字的预览决策这一机制；
        # 3 秒反馈契约由 T-01 专项跟踪，qwen3-mlx 在位时冷启动超出 3 秒属已知状态
        async with asyncio.timeout(30):
            while True:
                event = await events.get()
                if event["type"] == "preview_decision":
                    break
        assert event["text"] == "请大家周四之前提交课程实验报告"
        assert event["details"]["dimensions"]
        assert event["details"].get("decision_engine", "laya") == "laya"
        assert event["preview_id"]
        assert not pipeline.transcript()
        await pipeline.push_asr_event(
            AsrEvent(
                kind="line",
                text="请大家周四之前提交课程实验报告。",
                start=0,
                end=4,
                final_sentence=True,
            )
        )
        await pipeline.finish_input()
        assert len(pipeline.transcript()) == 1
        assert pipeline.transcript()[0]["preview_id"] == event["preview_id"]
        assert pipeline.transcript()[0]["decisions"]
        pipeline.bus.unsubscribe(events)
