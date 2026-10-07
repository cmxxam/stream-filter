import json
from pathlib import Path

import numpy as np
import pytest

from stream_filter.config import REPO_ROOT

FIXTURES = Path(__file__).parent / "parity_fixtures.json"
MODELS = REPO_ROOT / "models" / "fp16"

pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not (MODELS / "model.onnx").exists(),
        reason="缺少 models/fp16，先运行 scripts/download_models.py",
    ),
]


def build_fixtures():
    """生成 parity 基准集：choice/score/noul 覆盖中英文与不同选项数。

    新运行时（MLX/OpenVINO/MNN）接入时跑同一批问题，
    answers 逐题一致、概率误差 1e-2 内即通过 parity。
    """
    from stream_filter.config import load_config
    from stream_filter.decision.laya_engine import LayaEngine
    from stream_filter.decision.types import Question

    cases = []
    states = [
        {"body": "接口延迟实测十五毫秒，比上一版降了一半。"},
        {"body": "The refund for invoice 4411 was charged twice, please process today."},
        {"body": "昨天食堂的麻辣香锅真好吃。"},
        {"body": "周五之前把标注数据整理到五百条。"},
    ]
    question_bank = [
        Question(
            "q",
            "choice",
            "这段话属于哪个话题？",
            {"技术": "技术内容", "进度": "进度内容", "其他闲聊": "无关闲聊"},
        ),
        Question(
            "q",
            "choice",
            "哪个团队处理？",
            {"billing": "invoices and refunds", "technical": "bugs", "sales": "pricing"},
        ),
        Question("q", "score", "评估信息密度。", ["无信息", "一般", "有数字", "关键结论"]),
        Question("q", "noul", "是否包含需要执行的事项。", None),
    ]
    for state in states:
        for question in question_bank:
            cases.append((state, question))

    config = load_config()
    engine = LayaEngine.from_config(config)
    engine.load()
    records = []
    for state, question in cases:
        result = engine.predict(state, {"q": question})
        outcome = result.outcomes["q"]
        records.append(
            {
                "state": state,
                "question": {
                    "t": question.qtype,
                    "ins": question.instructions,
                    "crit": question.criteria,
                },
                "answer": outcome.answer,
                "probabilities": outcome.probabilities,
            }
        )
    engine.unload()
    FIXTURES.write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding="utf-8")
    return len(records)


def test_parity_fixtures():
    if not FIXTURES.exists():
        count = build_fixtures()
        assert count == 16
        return

    from stream_filter.config import load_config
    from stream_filter.decision.laya_engine import LayaEngine
    from stream_filter.decision.types import Question

    records = json.loads(FIXTURES.read_text(encoding="utf-8"))
    config = load_config()
    engine = LayaEngine.from_config(config)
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
