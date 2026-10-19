"""Read-only companion routes; capture and storage remain in the existing service."""

import asyncio
import copy
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse

from stream_filter.server.meetings import MeetingError


def public_sentence(row):
    fields = (
        "source_id",
        "text",
        "revised",
        "revision",
        "start",
        "end",
        "speaker",
        "deleted",
        "preview_id",
    )
    result = {key: row.get(key) for key in fields}
    result["revision"] = row.get("revision", 0)
    result["decisions"] = [public_decision(item) for item in row.get("decisions", [])]
    return result


def public_decision(item):
    fields = (
        "seq",
        "session_id",
        "source_ids",
        "source_revisions",
        "analysis_revision",
        "label",
        "topic",
        "density",
        "action_item",
        "reasons",
        "text",
        "preview_id",
        "revision",
        "meeting_id",
    )
    return {
        **{key: item[key] for key in fields if key in item},
        "review_required": bool((item.get("details") or {}).get("review_required")),
    }


def public_minutes(entry):
    if not entry:
        return None
    fields = (
        "id",
        "title",
        "start_s",
        "end_s",
        "source_ids",
        "state",
        "origin",
        "note",
        "manual",
        "manual_text",
        "stale",
        "sections",
    )
    return {key: entry[key] for key in fields if key in entry}


def current_action(row):
    valid = []
    for item in row["decisions"]:
        versions = item.get("source_revisions") or {}
        revision = versions.get(str(row["source_id"]), versions.get(row["source_id"], 0))
        if revision == row["revision"]:
            valid.append(item)
    latest = max(
        valid,
        key=lambda item: (item.get("analysis_revision", 0), item.get("seq", 0)),
        default={},
    )
    return bool(latest.get("action_item"))


def create_mobile_router(pipeline, live, meetings, get_active, static_dir):
    router = APIRouter()

    @router.get("/mobile")
    @router.get("/mobile/", include_in_schema=False)
    async def mobile_page():
        return FileResponse(static_dir / "mobile/index.html", headers={"Cache-Control": "no-store"})

    @router.get("/api/mobile/snapshot")
    async def mobile_snapshot():
        meeting_id = pipeline.current_meeting_id
        if not meeting_id:
            topics = await asyncio.to_thread(meetings.topics)
            latest = max(
                (item for topic in topics for item in topic["meetings"]),
                key=lambda item: item.get("started_at") or "",
                default=None,
            )
            meeting_id = pipeline.current_meeting_id or (latest["id"] if latest else None)

        # No await between the cursor and memory copies. Events during disk reads
        # remain newer than this snapshot and are applied by the client afterward.
        cursor = pipeline.bus.cursor
        current_id = pipeline.current_meeting_id
        active = get_active()
        paused = bool(active and active["id"] == meeting_id and active.get("paused"))
        in_progress = bool(active and active["id"] == meeting_id)
        rows = copy.deepcopy(
            [row for row in pipeline.transcript() if row.get("meeting_id") == meeting_id]
        )
        preview = copy.deepcopy(pipeline.current_preview)
        status = copy.deepcopy(live.status)
        backlog = copy.deepcopy(pipeline.backlog_state())
        result = {
            "session_id": pipeline.session.session_id,
            "cursor": cursor,
            "meeting": None,
            "live": {"state": "idle"},
            "sentences": [],
            "current_preview": None,
            "latest_minutes": None,
            "saved": None,
            "stats": {"sentences": 0, "action_items": 0},
            "capabilities": {"read": True, "local_reading_preferences": True, "control": False},
        }
        if not meeting_id:
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        live_fields = (
            "state",
            "seconds",
            "saved_seconds",
            "lag_seconds",
            "level",
            "error",
            "run_id",
        )
        if current_id == meeting_id:
            result["live"] = {key: status[key] for key in live_fields if key in status}
        try:
            # Existing password checks precede any exposure of in-memory text.
            detail = await asyncio.to_thread(meetings.get, meeting_id, None)
        except MeetingError:
            result["meeting"] = {"id": meeting_id, "readable": False}
            return JSONResponse(result, headers={"Cache-Control": "no-store"})

        meta = detail["meta"]
        result["meeting"] = {
            "id": meeting_id,
            "name": meta["name"],
            "topic": meta["topic"],
            "ended_at": meta.get("ended_at"),
            "paused": paused,
            "in_progress": in_progress,
            "readable": True,
        }
        merged = {row["source_id"]: row for row in detail["sentences"]}
        if current_id == meeting_id:
            merged.update({row["source_id"]: row for row in rows})
        sentences = [
            public_sentence(row) for _, row in sorted(merged.items()) if not row.get("deleted")
        ]
        result["sentences"] = sentences
        if current_id == meeting_id and preview and preview.get("meeting_id") == meeting_id:
            result["current_preview"] = {
                **public_decision(preview),
                "text": preview.get("text", ""),
                "start": preview.get("start"),
                "end": preview.get("end"),
            }
        if current_id == meeting_id:
            result["live"] = {key: status[key] for key in live_fields if key in status}
            result["live"]["analysis_backlog"] = backlog
        else:
            result["live"] = {"state": "stopped", "seconds": meta.get("duration_s")}
        result["live"]["duration_s"] = meta.get("duration_s")
        entries = detail.get("rolling_summaries", [])
        result["latest_minutes"] = public_minutes(entries[-1]) if entries else None
        transcript = Path(detail["path"]) / "transcript.json"
        result["saved"] = {
            "sentences": len(detail["sentences"]),
            "at": datetime.fromtimestamp(transcript.stat().st_mtime).isoformat(timespec="seconds")
            if transcript.is_file()
            else None,
            "ended": bool(meta.get("ended_at")),
        }
        result["stats"] = {
            "sentences": len(sentences),
            "action_items": sum(current_action(row) for row in sentences),
        }
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return router
