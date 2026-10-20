import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SceneName = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=40)
]
SceneDescription = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=600)
]
SceneMode = Literal["learning", "meeting"]


class SceneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: SceneName
    description: SceneDescription
    mode: SceneMode = "meeting"


class ScenePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: SceneName | None = None
    description: SceneDescription | None = None
    mode: SceneMode | None = None

    @model_validator(mode="after")
    def reject_null(self):
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("场景字段不能为 null")
        return self


class SceneRecord(SceneCreate):
    scene_id: str
    updated_at: str


class SceneSelection(BaseModel):
    profile: Literal["learning", "meeting", "custom"]
    snapshot: SceneRecord | None = None

    @model_validator(mode="after")
    def require_snapshot(self):
        if (self.profile == "custom") != (self.snapshot is not None):
            raise ValueError("自定义场景必须保存完整快照")
        return self


class SceneLibrary(BaseModel):
    scenes: list[SceneRecord] = Field(default_factory=list)
    selected: SceneSelection | None = None


class SceneStore:
    def __init__(self, directory: Path):
        self.path = directory / "scenes.json"

    def _load(self):
        if not self.path.is_file():
            return SceneLibrary()
        return SceneLibrary.model_validate_json(self.path.read_text(encoding="utf-8"))

    def _save(self, library):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.path.with_suffix(".pending")
        pending.write_text(
            json.dumps(library.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        pending.replace(self.path)

    def all(self):
        return [record.model_dump() for record in self._load().scenes]

    def get(self, scene_id):
        record = next((s for s in self.all() if s["scene_id"] == scene_id), None)
        if record is None:
            raise HTTPException(status_code=404, detail="自定义场景不存在或已被删除")
        return record

    def save(self, body: SceneCreate | ScenePatch, scene_id: str | None = None):
        library = self._load()
        record = next((s for s in library.scenes if s.scene_id == scene_id), None)
        if scene_id is not None and record is None:
            raise HTTPException(status_code=404, detail="场景不存在")
        fields = body.model_dump(exclude_unset=True)
        name = fields.get("name", record.name if record is not None else None)
        if any(s.name == name and s.scene_id != scene_id for s in library.scenes):
            raise HTTPException(status_code=409, detail="已存在同名场景")
        updated = SceneRecord.model_validate(
            {
                **(record.model_dump() if record is not None else {}),
                **fields,
                "scene_id": scene_id or "scene-" + uuid.uuid4().hex[:12],
                "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        library.scenes = [s for s in library.scenes if s.scene_id != scene_id] + [updated]
        self._save(library)
        return updated.model_dump()

    def delete(self, scene_id):
        library = self._load()
        self.get(scene_id)
        library.scenes = [s for s in library.scenes if s.scene_id != scene_id]
        self._save(library)

    def selection(self):
        selected = self._load().selected
        return selected.model_dump() if selected is not None else None

    def select(self, profile, snapshot):
        library = self._load()
        library.selected = SceneSelection(profile=profile, snapshot=snapshot)
        self._save(library)
