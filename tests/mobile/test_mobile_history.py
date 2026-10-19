import hashlib
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from stream_filter.pipeline import EventBus
from stream_filter.server.auth import PairingMiddleware
from stream_filter.server.meetings import MeetingError, MeetingStore
from stream_filter.server.mobile_history import (
    create_mobile_history_router,
    public_structure,
    render_mobile_export,
)
from stream_filter.server.pairing import PairingManager, create_pairing_router


def fixture(tmp_path):
    store = MeetingStore(tmp_path / "meetings")
    saved = store.create_meeting("open", "saved")
    locked = store.create_meeting("locked", "protected")
    active = store.create_meeting("open", "active")
    audio = tmp_path / "sample.wav"
    with wave.open(str(audio), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        f.writeframes(b"\0\0" * 1600)
    for meeting in (saved, locked, active):
        name = store.import_audio(meeting["id"], audio)
        store.save_session(
            meeting["id"],
            {
                "sentences": [
                    {
                        "source_id": 1,
                        "text": meeting["meta"]["name"],
                        "revision": 0,
                        "decisions": [],
                    }
                ],
                "new_audio": [name],
                "ended_at": None if meeting is active else "2026-10-19T10:00:00",
            },
        )
    store.lock_topic("locked", "test-only")
    state = SimpleNamespace(active=active)
    pipeline = SimpleNamespace(
        current_meeting_id=active["id"],
        bus=EventBus(),
        transcript=lambda: [
            {
                "source_id": 1,
                "meeting_id": active["id"],
                "text": "live latest",
                "revision": 1,
                "decisions": [],
            }
        ],
    )

    async def edit(mid, sid, text, version, password):
        try:
            return store.update_transcript(
                mid, [{"source_id": sid, "text": text, "expected_revision": version}], password
            )
        except MeetingError as error:
            raise HTTPException(409, str(error)) from error

    manager = PairingManager()
    app = FastAPI()
    app.add_middleware(PairingMiddleware, manager=manager)
    static = Path(__file__).resolve().parents[2] / "src/stream_filter/server/static"
    app.include_router(create_pairing_router(manager, static))
    app.include_router(
        create_mobile_history_router(pipeline, store, manager, lambda: state.active, edit)
    )
    return app, store, manager, pipeline, saved, locked, active


def hashes(root):
    return {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()
    }


@pytest.mark.asyncio
async def test_locked_reads_media_exports_keep_locks_and_pairing_scope(tmp_path):
    app, store, manager, pipeline, saved, locked, active = fixture(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.137.8", 2)),
        base_url="http://127.0.0.1:8301",
    ) as phone:
        route = f"/api/mobile/history/{locked['id']}"
        assert (await phone.get("/api/mobile/history")).status_code == 401
        credential = manager.redeem(manager.issue("http://127.0.0.1:8301")["token"])
        phone.cookies.set("stream_filter_device", credential)
        before = hashes(store.root)
        assert (await phone.post(route + "/read", json={})).status_code == 403
        assert (
            await phone.post("/api/mobile/history/topics/locked/access", json={"password": "wrong"})
        ).status_code == 403
        assert (
            await phone.post(
                "/api/mobile/history/topics/locked/access", json={"password": "test-only"}
            )
        ).status_code == 200
        index = (await phone.get("/api/mobile/history")).json()
        assert "root" not in index
        assert next(t for t in index["topics"] if t["name"] == "locked")["meetings"]
        data = (await phone.post(route + "/read", json={})).json()
        assert data["id"] == locked["id"] and "path" not in data and "contexts" not in data
        media = await phone.get(data["audio"][0]["url"], headers={"Range": "bytes=0-43"})
        assert media.status_code == 206 and len(media.content) == 44
        assert (await phone.get(route + "/audio/other.wav")).status_code == 404
        exported = await phone.post(route + "/export", json={})
        assert (
            exported.status_code == 200
            and "protected" in exported.text
            and "saved" not in exported.text
        )
        assert hashes(store.root) == before and pipeline.current_meeting_id == active["id"]
        manager.revoke_all()
        assert (await phone.get(data["audio"][0]["url"])).status_code == 401
        phone.cookies.set(
            "stream_filter_device", manager.redeem(manager.issue("http://127.0.0.1:8301")["token"])
        )
        assert (await phone.post(route + "/read", json={})).status_code == 403
        assert next(t for t in store.topics() if t["name"] == "locked")["meetings"] == []


@pytest.mark.asyncio
async def test_history_correction_is_scoped_versioned_and_active_read_is_pure(tmp_path):
    app, store, _, pipeline, saved, locked, active = fixture(tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8301"
    ) as client:
        before = hashes(store.root)
        current = (await client.post(f"/api/mobile/history/{active['id']}/read", json={})).json()
        assert current["sentences"][0]["text"] == "live latest" and not current["editable"]
        assert hashes(store.root) == before
        body = {"text": "corrected", "expected_revision": 0}
        assert (
            await client.put(f"/api/mobile/history/{active['id']}/transcript/1", json=body)
        ).status_code == 409
        route = f"/api/mobile/history/{saved['id']}"
        assert (await client.put(route + "/transcript/99", json=body)).status_code == 404
        assert (await client.put(route + "/transcript/1", json=body)).status_code == 200
        result = (await client.post(route + "/read", json={})).json()["sentences"][0]
        assert (
            result["text"] == "saved"
            and result["revised"] == "corrected"
            and result["revision"] == 1
        )
        assert (await client.put(route + "/transcript/1", json=body)).status_code == 409
        assert store.get(active["id"], None)["sentences"][0]["text"] == "active"
        assert pipeline.current_meeting_id == active["id"]


def test_structure_projection_keeps_provenance_and_only_public_evidence():
    value = public_structure(
        {
            "title": "saved",
            "manual": True,
            "revision": 2,
            "private": "hidden",
            "sections": [
                {
                    "title": "topic",
                    "points": [
                        {
                            "title": "point",
                            "kind": "action",
                            "evidence": [
                                {
                                    "source_id": 7,
                                    "quote": "ASR",
                                    "reading": "revised",
                                    "path": "hidden",
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    assert value["manual"] is True and value["revision"] == 2 and "private" not in value
    assert value["sections"][0]["points"][0]["evidence"] == [
        {"source_id": 7, "quote": "ASR", "reading": "revised"}
    ]


def test_export_uses_current_decision_and_marks_saved_summaries(tmp_path):
    _, store, _, _, saved, _, _ = fixture(tmp_path)
    detail = store.get(saved["id"], None)
    detail["meta"]["summary_stale"] = True
    detail["summary"] = "生成时旧摘录"
    row = detail["sentences"][0]
    row.update(
        revision=1,
        revised="已校订",
        decisions=[
            {"source_revisions": {"1": 0}, "density": 99, "text": "old"},
            {"source_revisions": {"1": 1}, "density": 2.75, "text": "current"},
        ],
        revision_decisions=[{"source_revisions": {"1": 0}, "density": 88}],
    )
    text = render_mobile_export(detail)
    assert "已校订" in text and "生成时旧摘录" in text and "原稿已变化" in text
    assert "信息价值 2.75" in text and "信息价值 99" not in text and "信息价值 88" not in text
    assert row["decisions"][0]["density"] == 99  # Rendering does not rewrite stored data.
