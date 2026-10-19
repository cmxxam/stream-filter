import hashlib
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from stream_filter.pipeline import EventBus
from stream_filter.server.auth import PairingMiddleware
from stream_filter.server.meetings import MeetingStore
from stream_filter.server.mobile import create_mobile_router
from stream_filter.server.pairing import PairingManager, create_pairing_router


def service(tmp_path):
    store = MeetingStore(tmp_path / "meetings")
    old = store.create_meeting("test", "old")
    current = store.create_meeting("test", "current")
    store.save_session(current["id"], {"sentences": [], "ended_at": None})
    row = {
        "source_id": 2,
        "meeting_id": current["id"],
        "text": "current text",
        "revision": 0,
        "decisions": [],
    }
    pipeline = SimpleNamespace(
        current_meeting_id=current["id"],
        session=SimpleNamespace(session_id="session"),
        bus=EventBus(),
        current_preview=None,
        transcript=lambda: [{"source_id": 1, "meeting_id": old["id"], "text": "old secret"}, row],
        backlog_state=lambda: {"pending": 0},
    )
    manager = PairingManager()
    app = FastAPI()
    app.add_middleware(PairingMiddleware, manager=manager)
    static = Path(__file__).resolve().parents[2] / "src/stream_filter/server/static"
    app.include_router(create_pairing_router(manager, static))
    app.include_router(
        create_mobile_router(
            pipeline,
            SimpleNamespace(status={"state": "listening", "run_id": "run"}),
            store,
            lambda: {"id": current["id"]},
            static,
        )
    )
    return app, store, pipeline, current


def hashes(root):
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.mark.asyncio
async def test_pairing_defaults_mobile_target_and_local_controls(tmp_path):
    app, _, _, _ = service(tmp_path)
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
            base_url="http://127.0.0.1:8301",
        ) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("192.168.137.44", 2)),
            base_url="http://127.0.0.1:8301",
        ) as device,
    ):
        assert (await device.get("/api/mobile/snapshot")).status_code == 401
        assert (await device.get("/mobile")).headers["location"] == "/pair?target=mobile"
        assert (await device.get("/")).headers["location"] == "/pair"
        original = (
            await local.post(
                "/api/pairing/token", json={"base_url": str(local.base_url).rstrip("/")}
            )
        ).json()
        assert "/pair#token=" in original["url"]
        mobile = (
            await local.post(
                "/api/pairing/token",
                json={"base_url": str(local.base_url).rstrip("/"), "target": "mobile"},
            )
        ).json()
        assert "/pair?target=mobile#token=" in mobile["url"]
        assert (
            await device.post("/api/pairing/redeem", json={"token": mobile["token"]})
        ).status_code == 200
        assert (await device.get("/mobile")).status_code == 200
        assert (await device.get("/api/mobile/snapshot")).status_code == 200
        for path in [
            "/api/audio/live",
            "/api/audio/response-policy",
            "/api/profile",
            "/api/pairing/revoke",
        ]:
            assert (await device.post(path, json={})).status_code == 403
        await local.post("/api/pairing/revoke", json={})
        assert (await device.get("/api/mobile/snapshot")).status_code == 401


@pytest.mark.asyncio
async def test_snapshot_is_read_only_scoped_and_lock_protected(tmp_path):
    app, store, pipeline, current = service(tmp_path)
    before = hashes(store.root)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
        base_url="http://127.0.0.1:8301",
    ) as client:
        snapshot = (await client.get("/api/mobile/snapshot")).json()
        assert [row["source_id"] for row in snapshot["sentences"]] == [2]
        assert snapshot["cursor"] == pipeline.bus.cursor
        assert "old secret" not in str(snapshot) and str(store.root) not in str(snapshot)
        assert hashes(store.root) == before
        store.lock(current["id"], "test-password-only")
        blocked = (await client.get("/api/mobile/snapshot")).json()
        assert blocked["meeting"]["readable"] is False
        assert blocked["sentences"] == [] and blocked["current_preview"] is None
        assert "current text" not in str(blocked)
