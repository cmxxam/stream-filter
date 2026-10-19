"""Phone views of saved meetings; writes reuse existing meeting operations."""

import asyncio
import copy
import hashlib
import time
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from stream_filter.server.auth import is_local_connection
from stream_filter.server.content import render_meeting_export
from stream_filter.server.meetings import MeetingError
from stream_filter.server.mobile import public_decision, public_minutes, public_sentence
from stream_filter.server.pairing import COOKIE_NAME


class Access(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(default="", max_length=1000)


class HistoryRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    expected_revision: int = Field(ge=0, strict=True)


def history_sentence(row):
    result = public_sentence(row)
    revised_decisions = row.get("revision_decisions")
    if result["revision"] and revised_decisions:
        result["decisions"] += [
            {
                **public_decision(item),
                "source_ids": [row["source_id"]],
                "source_revisions": item.get("source_revisions")
                or {str(row["source_id"]): result["revision"]},
                "analysis_revision": item.get("analysis_revision", result["revision"]),
            }
            for item in revised_decisions
        ]
    return result


def public_structure(value):
    if not value:
        return None
    sections = []
    for section in value.get("sections", []):
        points = []
        for point in section.get("points", []):
            points.append(
                {
                    key: point[key]
                    for key in ("title", "detail", "kind", "source_ids")
                    if key in point
                }
                | {
                    "evidence": [
                        {key: item[key] for key in ("source_id", "quote", "reading") if key in item}
                        for item in point.get("evidence", [])
                    ]
                }
            )
        sections.append({"title": section.get("title", ""), "points": points})
    return {
        **{key: value[key] for key in ("manual", "origin", "model", "revision") if key in value},
        "title": value.get("title", ""),
        "sections": sections,
    }


def render_mobile_export(value):
    detail = copy.deepcopy(value)
    for row in detail["sentences"]:
        public = history_sentence(row)
        candidates = [
            item
            for item in public["decisions"]
            if (item.get("source_revisions") or {}).get(str(row["source_id"]), 0)
            == public["revision"]
        ]
        latest = max(
            reversed(candidates),
            key=lambda item: (item.get("analysis_revision", 0), item.get("seq", 0)),
            default=None,
        )
        row["decisions"] = [latest] if latest else []
        row["revision_decisions"] = []
    text = render_meeting_export(detail)
    notice = (
        "> 校订全文为已保存修订；原始识别全文保留ASR原稿。"
        "小结、总结和结构保留生成时版本，校对不会自动重写。\n"
    )
    if detail["meta"].get("summary_stale") or any(
        item.get("stale") or item.get("state") == "stale"
        for item in detail.get("rolling_summaries", [])
    ):
        notice += "> 原稿已变化：已有小结／总结需核对，请以校订全文为准。\n"
    title, rest = text.split("\n", 1)
    return title + "\n\n" + notice + rest


def create_mobile_history_router(pipeline, meetings, pairing, get_active, edit):
    router = APIRouter(prefix="/api/mobile/history")
    # Passwords never become URL parameters or persistent browser credentials.
    grants = {}

    def identity(request):
        if is_local_connection(request):
            return "local"
        credential = request.cookies.get(COOKIE_NAME)
        if not pairing.valid(credential):
            raise HTTPException(401, "配对已失效")
        return hashlib.sha256(credential.encode()).hexdigest()

    def cached(request, scope):
        now = time.monotonic()
        for key in list(grants):
            if grants[key][1] <= now:
                del grants[key]
        return grants.get((identity(request), scope), ("", 0))[0]

    def remember(request, scope, password):
        cached(request, scope)
        if password:
            if len(grants) >= 128:
                grants.pop(next(iter(grants)))
            grants[(identity(request), scope)] = (password, time.monotonic() + 900)

    async def detail(request, meeting_id, password=""):
        secret = password or cached(request, meeting_id)
        try:
            value = await asyncio.to_thread(meetings.get, meeting_id, secret or None)
        except MeetingError as error:
            grants.pop((identity(request), meeting_id), None)
            raise HTTPException(403, "资料不可访问，请核对密码或会议是否仍存在") from error
        remember(request, meeting_id, secret)
        return value, secret

    @router.get("")
    async def index(request: Request):
        topics = await asyncio.to_thread(meetings.topics)
        for topic in topics:
            password = cached(request, "topic:" + topic["name"])
            if topic["locked"] and password:
                try:
                    topic.update(
                        await asyncio.to_thread(meetings.read_topic, topic["name"], password)
                    )
                except MeetingError:
                    pass
        return JSONResponse({"topics": topics}, headers={"Cache-Control": "no-store"})

    @router.post("/topics/{name}/access")
    async def access_topic(name: str, body: Access, request: Request):
        try:
            topic = await asyncio.to_thread(meetings.read_topic, name, body.password)
        except MeetingError as error:
            raise HTTPException(403, "文件夹不可访问，请核对密码") from error
        remember(request, "topic:" + name, body.password)
        for meeting in topic["meetings"]:
            remember(request, meeting["id"], body.password)
        return JSONResponse(topic, headers={"Cache-Control": "no-store"})

    @router.post("/{meeting_id}/read")
    async def read(meeting_id: str, body: Access, request: Request):
        value, _ = await detail(request, meeting_id, body.password)
        # Copy current confirmed memory before yielding again; reading never saves.
        rows = {row["source_id"]: row for row in value["sentences"]}
        if pipeline.current_meeting_id == meeting_id:
            rows.update(
                {
                    row["source_id"]: copy.deepcopy(row)
                    for row in pipeline.transcript()
                    if row.get("meeting_id") == meeting_id
                }
            )
        active = get_active()
        in_progress = bool(active and active["id"] == meeting_id)
        meta = value["meta"]
        result = {
            "id": meeting_id,
            "meta": {
                key: meta.get(key)
                for key in (
                    "name",
                    "topic",
                    "started_at",
                    "ended_at",
                    "duration_s",
                    "summary_stale",
                    "summary_manual",
                    "structure_stale",
                )
            },
            "in_progress": in_progress,
            "sentences": [
                history_sentence(row) for _, row in sorted(rows.items()) if not row.get("deleted")
            ],
            "rolling_summaries": [public_minutes(item) for item in value["rolling_summaries"]],
            "summary": value["summary"],
            "structure": public_structure(value["structure"]),
            "translations": [
                {
                    key: item[key]
                    for key in (
                        "source_id",
                        "language",
                        "text",
                        "source_revision",
                        "revision",
                        "origin",
                        "model",
                        "stale",
                    )
                    if key in item
                }
                for item in value["translations"]
            ],
            "audio": [
                {
                    "name": name,
                    "url": f"/api/mobile/history/{quote(meeting_id, safe='')}/audio/{quote(name, safe='')}",
                }
                for name in meta.get("audio", [])
            ],
            "editable": bool(meta.get("ended_at")) and not in_progress,
        }
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.put("/{meeting_id}/transcript/{source_id}")
    async def revise(meeting_id: str, source_id: int, body: HistoryRevision, request: Request):
        value, secret = await detail(request, meeting_id)
        active = get_active()
        if (active and active["id"] == meeting_id) or not value["meta"].get("ended_at"):
            raise HTTPException(409, "这场会议仍在进行或尚未归档，请返回电脑/实时校对")
        if not any(
            row["source_id"] == source_id and not row.get("deleted") for row in value["sentences"]
        ):
            raise HTTPException(404, "该会议没有这条原句")
        result = await edit(meeting_id, source_id, body.text, body.expected_revision, secret)
        pipeline.bus.publish({"type": "meeting_content", "id": meeting_id, "field": "transcript"})
        return result

    @router.get("/{meeting_id}/audio/{name}")
    async def audio(meeting_id: str, name: str, request: Request):
        value, secret = await detail(request, meeting_id)
        if name not in value["meta"].get("audio", []):
            raise HTTPException(404, "该音频未登记在此会议")
        try:
            path = await asyncio.to_thread(meetings.audio_path, meeting_id, name, secret or None)
        except MeetingError as error:
            raise HTTPException(404, "会议音频不可访问") from error
        return FileResponse(path, headers={"Cache-Control": "no-store"})

    @router.post("/{meeting_id}/export")
    async def export(meeting_id: str, body: Access, request: Request):
        value, _ = await detail(request, meeting_id, body.password)
        filename = quote(value["meta"]["name"] + ".md", safe="")
        return Response(
            render_mobile_export(value),
            media_type="text/markdown",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
                "Cache-Control": "no-store",
            },
        )

    @router.post("/forget")
    async def forget(body: Access, request: Request):
        owner = identity(request)
        for key in list(grants):
            if key[0] == owner:
                del grants[key]
        return {"forgotten": True}

    return router
