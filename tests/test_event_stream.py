import asyncio
import json
import socket

import httpx
import pytest
import pytest_asyncio
import uvicorn
from fastapi import FastAPI

from stream_filter.pipeline import EventBus
from stream_filter.server.events import create_event_router


@pytest_asyncio.fixture
async def event_server():
    bus = EventBus()
    app = FastAPI()
    app.include_router(create_event_router(bus))
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(5):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("事件服务未启动")
                await asyncio.sleep(0.01)
        yield bus, f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5)
        listener.close()


async def test_http_reconnect_resumes_after_last_event_id(event_server):
    bus, url = event_server
    bus.publish({"type": "decision", "seq": 1, "text": "周五交付报告。"})
    async with httpx.AsyncClient(base_url=url, timeout=5) as client:
        async with client.stream("GET", "/events") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            assert response.headers["cache-control"] == "no-cache"
            lines = response.aiter_lines()
            id_line = await anext(lines)
            assert id_line.startswith("id: ")
            cursor = id_line.removeprefix("id: ")
            data_line = await anext(lines)
            event = json.loads(data_line.removeprefix("data: "))
            assert event["event_id"] == cursor
            assert event["text"] == "周五交付报告。"
            assert await anext(lines) == ""

        bus.publish({"type": "decision", "seq": 2})
        async with client.stream("GET", "/events", headers={"Last-Event-ID": cursor}) as response:
            lines = response.aiter_lines()
            assert await anext(lines) != id_line
            event = json.loads((await anext(lines)).removeprefix("data: "))
            assert event["seq"] == 2
            assert await anext(lines) == ""
            bus.publish({"type": "decision", "seq": 3})
            assert (await anext(lines)).startswith("id: ")
            event = json.loads((await anext(lines)).removeprefix("data: "))
            assert event["seq"] == 3


async def test_http_unknown_cursor_resets_id_and_reports_missing_history(event_server):
    bus, url = event_server
    bus.publish({"type": "decision", "seq": 1})
    async with httpx.AsyncClient(base_url=url, timeout=5) as client:
        async with client.stream(
            "GET", "/events", headers={"Last-Event-ID": "previous-service:9"}
        ) as response:
            lines = response.aiter_lines()
            assert await anext(lines) == "id: "
            event = json.loads((await anext(lines)).removeprefix("data: "))
            assert event == {"type": "stream_gap", "reason": "cursor_unavailable", "retained": 1}
            assert await anext(lines) == ""
            assert (await anext(lines)).startswith("id: ")
            event = json.loads((await anext(lines)).removeprefix("data: "))
            assert event["seq"] == 1


async def test_http_new_device_can_receive_all_500_retained_events(event_server):
    bus, url = event_server
    for seq in range(1, 601):
        bus.publish({"type": "decision", "seq": seq})
    async with httpx.AsyncClient(base_url=url, timeout=5) as client:
        async with client.stream("GET", "/events") as response:
            lines = response.aiter_lines()
            for expected in range(101, 601):
                assert (await anext(lines)).startswith("id: ")
                event = json.loads((await anext(lines)).removeprefix("data: "))
                assert event["seq"] == expected
                assert await anext(lines) == ""


@pytest.mark.asyncio
async def test_idle_stream_sends_heartbeat_and_then_live_event(event_server):
    bus, url = event_server
    async with httpx.AsyncClient(base_url=url, timeout=20) as client:
        async with client.stream("GET", "/events") as response:
            lines = response.aiter_lines()
            assert await anext(lines) == ": keepalive"
            assert await anext(lines) == ""
            bus.publish({"type": "decision", "seq": 1})
            assert (await anext(lines)).startswith("id: ")
            event = json.loads((await anext(lines)).removeprefix("data: "))
            assert event["seq"] == 1
