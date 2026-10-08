import json
from pathlib import Path

import numpy as np
import pytest

from stream_filter.config import REPO_ROOT
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.types import Question

FIXTURES = Path(__file__).parent / "parity_fixtures.json"
MODELS = REPO_ROOT / "models" / "fp16"

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (MODELS / "model.onnx").exists(),
        reason="缺少 models/fp16，先运行 scripts/download_models.py",
    ),
]


def test_parity_fixtures():
    from stream_filter.config import load_config

    # 固定基准只读，缺失时直接失败，测试不能生成自己的预期答案。
    records = json.loads(FIXTURES.read_text(encoding="utf-8"))
    assert records, "一致性基准不能为空"
    engine = LayaEngine.from_config(load_config())
    engine.load()
    try:
        for record in records:
            question = Question(
                "q",
                record["question"]["t"],
                record["question"]["ins"],
                record["question"]["crit"],
            )
            outcome = engine.predict(record["state"], {"q": question}).outcomes["q"]
            assert outcome.answer == record["answer"], record["state"]["body"]
            assert np.allclose(outcome.probabilities, record["probabilities"], atol=1e-2), record[
                "state"
            ]["body"]
    finally:
        engine.unload()
