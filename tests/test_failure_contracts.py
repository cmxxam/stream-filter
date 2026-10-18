import asyncio
import uuid

import pytest

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.decision.calibration import clamp_temperature
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.llm.summarizer import Summarizer
from stream_filter.pipeline import FilterPipeline
from stream_filter.server.app import create_app


@pytest.mark.parametrize("value", [True, False, None, "invalid", float("nan"), float("inf")])
def test_invalid_temperature_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        clamp_temperature(value)


def test_missing_configured_api_credential_disables_summary_but_keeps_service():
    config = load_config()
    config["llm"]["provider"] = "api"
    config["llm"]["api"]["api_key_env"] = f"MISSING_CREDENTIAL_{uuid.uuid4().hex}"
    with pytest.raises(RuntimeError, match="转写与 Laya 分析可直接使用"):
        Summarizer(config)
    # 首次使用尚未配置密钥：服务照常启动，转写过滤可用，摘要禁用由 /api/settings 暴露
    app = create_app(config)
    assert app is not None


async def test_unloaded_model_failure_propagates_without_hanging_drain():
    config = load_config()
    engine = LayaEngine.from_config(config)
    pipeline = FilterPipeline(config, engine)
    pipeline.start()
    await pipeline.push_asr_event(AsrEvent(kind="line", text="周四之前把测试报告发给全组。"))
    try:
        with pytest.raises(RuntimeError, match="尚未加载"):
            async with asyncio.timeout(5):
                await pipeline.drain()
    finally:
        with pytest.raises(RuntimeError, match="尚未加载"):
            await pipeline.stop()
