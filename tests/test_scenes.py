import json

import pytest
from pydantic import ValidationError

from stream_filter.config import load_config
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.pipeline import FilterPipeline
from stream_filter.server.scenes import SceneCreate, ScenePatch, SceneStore


def test_saved_selection_and_context_are_independent_of_library_edits(tmp_path):
    store = SceneStore(tmp_path)
    record = store.save(SceneCreate(name="图像课程", description="保留原理与实例", mode="learning"))
    store.select("custom", record)
    config = load_config()
    config["session"].update(
        profile="custom", custom_scene_id=record["scene_id"], scene_snapshot=record
    )
    pipeline = FilterPipeline(config, LayaEngine.from_config(config))
    captured = pipeline.capture_context()
    store.save(ScenePatch(description="新的关注内容"), record["scene_id"])
    store.delete(record["scene_id"])
    reopened = SceneStore(tmp_path)
    assert reopened.all() == []
    assert reopened.selection()["snapshot"] == record
    config["session"]["scene_snapshot"]["description"] = "更新当前会议"
    assert captured["scene_snapshot"]["description"] == "保留原理与实例"
    assert (
        json.loads(store.path.read_text())["selected"]["snapshot"]["scene_id"] == record["scene_id"]
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "x" * 41},
        {"description": "x" * 601},
        {"name": None},
        {"mode": "invalid"},
        {"description": " "},
    ],
)
def test_patch_rejects_invalid_fields(payload):
    with pytest.raises(ValidationError):
        ScenePatch.model_validate(payload)


def test_invalid_library_is_reported_without_overwriting_it(tmp_path):
    store = SceneStore(tmp_path)
    store.path.write_text("invalid json", encoding="utf-8")
    with pytest.raises(ValidationError):
        store.all()
    assert store.path.read_text() == "invalid json"
