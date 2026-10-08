import asyncio
import uuid

import pytest

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.decision.calibration import clamp_temperature
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.pipeline import FilterPipeline
from stream_filter.server.app import create_app


@pytest.mark.parametrize("value", [True, False, None, "invalid", float("nan"), float("inf")])
def test_invalid_temperature_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        clamp_temperature(value)


def test_missing_configured_api_credential_prevents_startup():
    config = load_config()
    config["llm"]["api"]["api_key_env"] = f"MISSING_CREDENTIAL_{uuid.uuid4().hex}"
    with pytest.raises(RuntimeError, match="未设置"):
        create_app(config)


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
