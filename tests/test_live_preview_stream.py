import asyncio

import pytest

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.server.app import create_app


@pytest.mark.models
async def test_continuous_partials_publish_preview_decisions():
    """连续 partial（快于 Laya 推理）期间，完成的预览分析必须发布而非被丢弃。"""
    app = create_app(load_config(), enable_summary=False)
    pipeline = app.state.pipeline
    async with app.router.lifespan_context(app):
        events = pipeline.bus.subscribe()
        # 8 轮连续 partial，同一发言逐步加长；不等待推理完成
        for round_no in range(1, 9):
            await pipeline.push_asr_event(
                AsrEvent(
                    kind="partial",
                    text=f"请大家周四之前提交课程实验报告第{round_no}部分",
                    start=0,
                    end=round_no * 2,
                )
            )
        decisions = []
        async with asyncio.timeout(20):
            while len(decisions) < 1:
                event = await events.get()
                if event["type"] == "preview_decision":
                    decisions.append(event)
        assert decisions, "连续发言期间没有任何预览分析发布"
        first = decisions[0]
        assert first["text"].startswith("请大家周四之前提交")
        assert first["details"]["dimensions"]
        assert first["preview_id"]

        # 队列中不允许积压未消费的预览任务
        pending = pipeline._pending_preview_job
        assert pending is None or pending.consumed

        # 句子确认后：预览取消，正式判断接管
        await pipeline.push_asr_event(
            AsrEvent(
                kind="line",
                text="请大家周四之前提交课程实验报告第八部分。",
                start=0,
                end=16,
                final_sentence=True,
            )
        )
        await pipeline.finish_input()
        assert len(pipeline.transcript()) == 1
        assert pipeline.transcript()[0]["decisions"], "正式句缺少判断"
        pipeline.bus.unsubscribe(events)
