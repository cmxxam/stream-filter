import asyncio
import json
import socket

import httpx
import pytest
import pytest_asyncio
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from stream_filter.config import load_config
from stream_filter.decision.cascade_router import SegmentDecision
from stream_filter.server.app import create_app
from stream_filter.server.pairing import COOKIE_NAME, lan_addresses


@pytest_asyncio.fixture
async def paired_service(tmp_path):
    addresses = lan_addresses()
    if not addresses:
        raise RuntimeError("真实局域网测试需要至少一个已连接的 IPv4 局域网接口")
    lan_address = addresses[0]
    listener = socket.socket()
    listener.bind(("0.0.0.0", 0))
    listener.listen()
    port = listener.getsockname()[1]
    config = load_config()
    config["llm"]["provider"] = "ollama"
    config["meetings_directory"] = str(tmp_path / "Meetings")
    config["preferences_directory"] = str(tmp_path / "Preferences")
    config["asr"]["recording_directory"] = str(tmp_path / "Recordings")
    app = create_app(config)
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False)
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("配对服务未启动")
                await asyncio.sleep(0.01)
        yield app, f"http://127.0.0.1:{port}", f"http://{lan_address}:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        listener.close()


async def test_real_lan_pairing_controls_http_websocket_and_revoked_stream(paired_service):
    app, local_url, lan_url = paired_service
    async with (
        httpx.AsyncClient(base_url=local_url, timeout=10, trust_env=False) as desktop,
        httpx.AsyncClient(base_url=lan_url, timeout=10, trust_env=False) as device,
    ):
        assert (await desktop.get("/api/pairing/status")).json()["local"] is True
        addresses = (await desktop.get("/api/pairing/addresses")).json()["addresses"]
        assert lan_url in addresses
        wrong_port = await desktop.post(
            "/api/pairing/token", json={"base_url": "http://127.0.0.1:1"}
        )
        assert wrong_port.status_code == 422
        assert (await desktop.post("/api/strength", json={"strength": 50})).status_code == 200
        invitation_response = await desktop.post("/api/pairing/token", json={"base_url": lan_url})
        assert invitation_response.status_code == 200
        assert invitation_response.headers["cache-control"] == "no-store"
        invitation = invitation_response.json()
        assert invitation["url"].startswith(lan_url + "/pair#token=")
        assert "?token=" not in invitation["url"]
        # qr_svg 是本机 qrcode 库生成的 SVG，这里只做结构断言，避免引入 XML 实体解析
        svg = invitation["qr_svg"]
        assert svg.startswith("<svg")
        assert 'xmlns="http://www.w3.org/2000/svg"' in svg
        assert "<path" in svg

        assert (await device.get("/api/pairing/status")).json() == {"local": False, "paired": False}
        assert (await device.get("/")).status_code == 303
        assert (await device.get("/api/state")).status_code == 401
        session_id = app.state.pipeline.state()["session_id"]
        record = app.state.pipeline.session.record(
            "周五前提交标注。", SegmentDecision("normal", "项目进度", 4.0, 0.2, False), 123.0
        )
        source_url = f"/api/sessions/{session_id}/segments?seq={record.seq}"
        assert (await device.get(source_url)).status_code == 401
        assert (await device.get("/events")).status_code == 401
        assert (await device.get("/static/app.js")).status_code == 401
        assert (await device.get("/pair")).status_code == 200
        assert (await device.get("/static/pair.js")).status_code == 200
        assert (await device.get("/api/pairing/addresses")).status_code == 403
        for path in ("/api/audio/sources", "/api/audio/live"):
            assert (await device.get(path)).status_code == 403
        for path in ("/api/audio/live", "/api/audio/permission"):
            assert (await device.post(path, json={"pid": 0})).status_code == 403
        assert (await desktop.get("/api/audio/live")).json()["state"] == "idle"
        for pid in (-1, "0", None):
            assert (await desktop.post("/api/audio/live", json={"pid": pid})).status_code == 422
        forged = await device.get("/api/state", headers={"X-Forwarded-For": "127.0.0.1"})
        assert forged.status_code == 401
        with pytest.raises(InvalidStatus) as error:
            async with connect(lan_url.replace("http", "ws", 1) + "/ws/audio"):
                raise AssertionError("未配对的音频连接不应建立")
        assert error.value.response.status_code == 403

        redemption = await device.post("/api/pairing/redeem", json={"token": invitation["token"]})
        assert redemption.status_code == 200
        assert redemption.json() == {"paired": True}
        cookie = redemption.headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=strict" in cookie
        assert COOKIE_NAME in device.cookies
        repeated = await device.post("/api/pairing/redeem", json={"token": invitation["token"]})
        assert repeated.status_code == 401

        assert (await device.get("/api/state")).status_code == 200
        assert (await desktop.get("/api/state")).json()["session_id"] == session_id
        source = await device.get(source_url)
        assert source.status_code == 200
        assert source.json() == {
            "session_id": session_id,
            "segments": [{"seq": 1, "text": "周五前提交标注。", "created_at": 123.0}],
        }
        assert (await device.get(f"/api/sessions/{session_id}/segments?seq=999")).status_code == 404
        assert (await device.get("/api/sessions/another-session/segments?seq=1")).status_code == 404
        assert (await device.get(f"/api/sessions/{session_id}/segments?seq=0")).status_code == 422
        missing_file = await desktop.post(
            "/api/file", json={"path": "fixtures/nonexistent-rules-audit.wav"}
        )
        assert missing_file.status_code == 404
        assert missing_file.json() == {"detail": "音频文件不存在"}
        changed = await device.post("/api/strength", json={"strength": 70})
        assert changed.status_code == 403
        assert (await desktop.get("/api/state")).json()["strength"] == 50
        changed = await desktop.post("/api/strength", json={"strength": 70})
        assert changed.status_code == 200
        assert changed.json()["strength"] == 70
        assert (await desktop.get("/api/state")).json()["strength"] == 70
        assert (
            await device.post("/api/pairing/token", json={"base_url": lan_url})
        ).status_code == 403
        assert (
            await device.post("/api/file", json={"path": "fixtures/meeting.aiff"})
        ).status_code == 403
        assert (
            await desktop.get("/api/state", headers={"Host": "attacker.example"})
        ).status_code == 400
        cross_origin = await device.post(
            "/api/strength", json={"strength": 1}, headers={"Origin": "https://attacker.example"}
        )
        assert cross_origin.status_code == 403
        assert (await desktop.post("/api/strength", data={"strength": "1"})).status_code == 415

        ws_url = lan_url.replace("http", "ws", 1) + "/ws/events"
        async with connect(ws_url, additional_headers={"Cookie": cookie.split(";", 1)[0]}) as ws:
            first = json.loads(await ws.recv())
            assert "event_id" in first
            resumed_id = first["event_id"]
        async with connect(
            ws_url + "?last_event_id=" + resumed_id,
            additional_headers={"Cookie": cookie.split(";", 1)[0]},
        ) as ws:
            # 启动期初始广播（strength=50 等）与续传回放交错；读到本次设置的 70 为止
            resumed = json.loads(await ws.recv())
            for _ in range(10):
                if resumed.get("type") == "strength" and resumed.get("strength") == 70:
                    break
                resumed = json.loads(await ws.recv())
            assert resumed["type"] == "strength"
            assert resumed["strength"] == 70

        async with device.stream("GET", "/events") as stream:
            lines = stream.aiter_lines()
            for _ in range(2):
                assert (await anext(lines)).startswith("id: ")
                assert (await anext(lines)).startswith("data: ")
                assert await anext(lines) == ""
            async with connect(
                ws_url, additional_headers={"Cookie": cookie.split(";", 1)[0]}
            ) as ws:
                await ws.recv()
                await ws.recv()
                assert (await desktop.post("/api/pairing/revoke", json={})).status_code == 200
                app.state.pipeline.bus.publish({"type": "strength", "strength": 71})
                # 系统事件（context_version 等）可能与撤销推送交错；读到 pairing_required 为止
                event = {}
                for _ in range(20):
                    assert (await anext(lines)).startswith("id: ")
                    event = json.loads((await anext(lines)).removeprefix("data: "))
                    assert await anext(lines) == ""
                    if event["type"] == "pairing_required":
                        break
                assert event["type"] == "pairing_required"
                # 关闭在下一次事件发送前检测：再发一条事件驱动失效检查；
                # 撤销前的积压事件会先到达，循环读取直到连接关闭
                app.state.pipeline.bus.publish({"type": "strength", "strength": 72})
                with pytest.raises(ConnectionClosedError) as error:
                    while True:
                        await ws.recv()
                assert error.value.rcvd.code == 1008
        assert (await device.get("/api/state")).status_code == 401


@pytest.fixture
def connection_network(monkeypatch):
    from types import SimpleNamespace

    from stream_filter.server import pairing

    mapping = {
        "WLAN": [SimpleNamespace(family=socket.AF_INET, address="192.168.1.20")],
        "电脑热点": [SimpleNamespace(family=socket.AF_INET, address="192.168.137.1")],
        "未连接": [SimpleNamespace(family=socket.AF_INET, address="10.0.0.9")],
        "链路本地": [SimpleNamespace(family=socket.AF_INET, address="169.254.1.2")],
    }
    monkeypatch.setattr(pairing.psutil, "net_if_addrs", lambda: mapping)
    monkeypatch.setattr(
        pairing.psutil,
        "net_if_stats",
        lambda: {name: SimpleNamespace(isup=name != "未连接") for name in mapping},
    )


def connection_app(binding=None):
    from pathlib import Path

    from fastapi import FastAPI

    from stream_filter.server.auth import PairingMiddleware
    from stream_filter.server.pairing import PairingManager, create_pairing_router

    manager = PairingManager()
    app = FastAPI()
    app.add_middleware(PairingMiddleware, manager=manager)
    app.include_router(
        create_pairing_router(manager, Path("src/stream_filter/server/static"), binding)
    )
    return app, manager


@pytest.mark.parametrize("mode", ["unknown", "loopback", "lan"])
async def test_connection_guidance_modes_and_legacy_contract(connection_network, mode):
    from stream_filter.server.pairing import PairingConnection

    binding = (
        None
        if mode == "unknown"
        else PairingConnection(
            "127.0.0.1" if mode == "loopback" else "0.0.0.0",
            8427,
            "windows",
            "windows-source",
            True,
        )
    )
    app, _ = connection_app(binding)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)),
        base_url="http://127.0.0.1:8427",
    ) as local:
        response = await local.get("/api/pairing/connection")
        info = response.json()
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert info["mode"] == mode and info["port"] == 8427
        assert set(info) == {
            "mode",
            "host",
            "port",
            "server_platform",
            "entry",
            "candidates",
            "guarded",
            "can_generate",
        }
        assert (await local.get("/api/pairing/status")).json() == {"local": True, "paired": False}
        assert (await local.get("/api/pairing/addresses")).json() == {
            "addresses": [
                "http://10.0.0.9:8427",
                "http://169.254.1.2:8427",
                "http://192.168.1.20:8427",
                "http://192.168.137.1:8427",
            ]
        }
        result = await local.post(
            "/api/pairing/token", json={"base_url": "http://192.168.137.1:8427", "target": "mobile"}
        )
        assert result.status_code == (409 if mode == "loopback" else 200)
        if mode != "loopback":
            assert [item["interface"] for item in info["candidates"]] == ["WLAN", "电脑热点"]
            assert result.json()["url"].startswith(
                "http://192.168.137.1:8427/pair?target=mobile#token="
            )
        if mode == "unknown":
            # A legacy caller still accepts loopback invitations with the original response shape.
            old = await local.post("/api/pairing/token", json={"base_url": "http://127.0.0.1:8427"})
            assert old.status_code == 200 and set(old.json()) == {
                "token",
                "url",
                "expires_in",
                "qr_svg",
            }
        if mode == "lan":
            assert (
                await local.post("/api/pairing/token", json={"base_url": "http://127.0.0.1:8427"})
            ).status_code == 422
            assert (
                await local.post(
                    "/api/pairing/token", json={"base_url": "http://192.168.137.1:8301"}
                )
            ).status_code == 422


async def test_connection_metadata_local_only_and_bound_address_scope(connection_network):
    from stream_filter.server.pairing import PairingConnection, connection_addresses

    assert [item["address"] for item in connection_addresses("192.168.137.1", 8427, "http")] == [
        "192.168.137.1"
    ]
    app, manager = connection_app(
        PairingConnection("0.0.0.0", 8427, "windows", "windows-source", True)
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.168.137.8", 1)),
        base_url="http://127.0.0.1:8427",
    ) as phone:
        assert (await phone.get("/api/pairing/connection")).status_code == 403
        credential = manager.redeem(manager.issue("http://127.0.0.1:8427")["token"])
        phone.cookies.set(COOKIE_NAME, credential)
        assert (await phone.get("/api/pairing/connection")).status_code == 403
        assert (await phone.get("/api/pairing/status")).json() == {"local": False, "paired": True}
