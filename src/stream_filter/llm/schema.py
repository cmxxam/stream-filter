import json
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from stream_filter.filter.buffers import KeptSegment

Text = Annotated[str, Field(min_length=1)]
Sequence = Annotated[int, Field(gt=0)]


class SummarySource(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, str_strip_whitespace=True)

    seq: Sequence
    text: Text
    topic: Text
    action_item: bool
    quality: dict | None = None


class SummaryItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, str_strip_whitespace=True)

    content: Text
    source_seqs: Annotated[tuple[Sequence, ...], Field(min_length=1)]

    @field_validator("source_seqs")
    @classmethod
    def unique_sources(cls, values: tuple[int, ...]) -> tuple[int, ...]:
        if len(set(values)) != len(values):
            raise ValueError("来源编号不能重复")
        return values


class SummaryAction(SummaryItem):
    owner: Text | None
    deadline: Text | None


class SummaryDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    items: tuple[SummaryItem, ...]
    actions: tuple[SummaryAction, ...]

    @model_validator(mode="after")
    def nonempty_summary(self, info: ValidationInfo) -> "SummaryDocument":
        if (
            not self.items
            and not self.actions
            and not (info.context or {}).get("allow_empty_batch")
        ):
            raise ValueError("纪要必须包含要点或行动项")
        return self


@dataclass(frozen=True)
class SummaryInput:
    sources: tuple[SummarySource, ...]
    user_text: str

    @property
    def covered(self) -> tuple[int, ...]:
        return tuple(source.seq for source in self.sources)


@dataclass(frozen=True)
class SummaryResult:
    document: SummaryDocument
    covered: tuple[int, ...]
    summary: str
    audit: dict | None = None

    def event_fields(self) -> dict:
        return {
            **self.document.model_dump(mode="json"),
            "covered": list(self.covered),
            "summary": self.summary,
            "audit": self.audit,
        }


def prepare_summary_input(segments: list[KeptSegment], max_chars: int) -> SummaryInput:
    if type(max_chars) is not int or max_chars < 1:
        raise ValueError("摘要输入字符预算必须是正整数")
    if not segments:
        raise ValueError("空片段列表，没有可摘要的内容")
    sources = tuple(
        SummarySource(
            seq=seg.seq,
            text=seg.text,
            topic=seg.topic,
            action_item=seg.action_item,
            quality=seg.quality,
        )
        for seg in segments
    )
    if len({source.seq for source in sources}) != len(sources):
        raise ValueError("输入片段编号不能重复")
    selected: tuple[SummarySource, ...] = ()
    user_text = ""
    for source in reversed(sources):
        candidate = (source, *selected)
        encoded = json.dumps(
            {"sources": [entry.model_dump(exclude_none=True) for entry in candidate]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        if len(encoded) > max_chars:
            if not selected:
                raise ValueError(f"最新片段 {source.seq} 超过摘要输入字符预算")
            break
        selected, user_text = candidate, encoded
    return SummaryInput(sources=selected, user_text=user_text)


def parse_summary(
    raw: str, batch: SummaryInput, max_chars: int, allow_empty_batch: bool = False
) -> SummaryResult:
    if type(max_chars) is not int or max_chars < 1:
        raise ValueError("纪要字符上限必须是正整数")
    document = SummaryDocument.model_validate_json(
        raw, context={"allow_empty_batch": allow_empty_batch}
    )
    covered = set(batch.covered)
    for entry in (*document.items, *document.actions):
        if not set(entry.source_seqs) <= covered:
            raise ValueError("纪要引用了未传入模型的来源编号")
    points = [f"- {item.content}" for item in document.items] or ["无"]
    actions = [
        f"- {action.content}（负责人：{action.owner or '未说明'}；期限：{action.deadline or '未说明'}）"
        for action in document.actions
    ] or ["无"]
    summary = "【要点】\n" + "\n".join(points) + "\n【行动项】\n" + "\n".join(actions)
    if len(summary) > max_chars:
        raise ValueError("纪要超过字符上限")
    return SummaryResult(document=document, covered=batch.covered, summary=summary)
