import asyncio
import socket

import httpx
import pytest_asyncio
import uvicorn

from stream_filter.config import load_config
from stream_filter.server.app import create_app


@pytest_asyncio.fixture
async def service(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    config = load_config()
    config["llm"]["provider"] = "ollama"
    app = create_app(config)
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False)
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        async with asyncio.timeout(120):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("服务未启动")
                await asyncio.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=30)
        listener.close()


async def test_model_catalog_reports_real_install_state(service):
    async with httpx.AsyncClient(base_url=service, timeout=20, trust_env=False) as client:
        catalog = (await client.get("/api/models")).json()
        by_id = {item["id"]: item for item in catalog["models"]}
        assert by_id["sensevoice"]["installed"] is True
        assert by_id["laya-fp16"]["installed"] is True
        assert catalog["progress"]["state"] == "idle"
        duplicate = await client.post("/api/models", json={"model": "sensevoice"})
        assert duplicate.status_code == 409
        invalid = await client.post("/api/models", json={"model": "nope"})
        assert invalid.status_code == 422


async def test_model_catalog_marks_roles(service):
    async with httpx.AsyncClient(base_url=service, timeout=20, trust_env=False) as client:
        catalog = (await client.get("/api/models")).json()
        by_id = {item["id"]: item["role"] for item in catalog["models"]}
        assert by_id["campplus"] == "auxiliary"
        assert by_id["zipformer"] == "engine"
        assert by_id["laya-fp16"] == "engine"


async def test_themes_listed_from_static_directory(service):
    async with httpx.AsyncClient(base_url=service, timeout=20, trust_env=False) as client:
        themes = (await client.get("/api/themes")).json()
        by_id = {item["id"]: item for item in themes}
        assert by_id["default"]["name"] == "墨韵"
        assert set(by_id) == {"default"}
        assert by_id["default"]["description"]
        assert (await client.get("/static/themes/default.css")).status_code == 200
        assert (await client.get("/static/themes/assets/ink-mountains.svg")).status_code == 200


async def test_asr_engine_switches_between_backends(service):
    async with httpx.AsyncClient(base_url=service, timeout=60, trust_env=False) as client:
        current = (await client.get("/api/asr/engine")).json()
        assert current["engine"] == "qwen3"
        assert current["recognition_context"] == {"focus": "", "terms": [], "version": 0}
        # Whisper 未装模型时明确提示先下载（契约：不静默回退）
        to_whisper = await client.post("/api/asr/engine", json={"engine": "whisper"})
        assert to_whisper.status_code == 409
        assert "Whisper" in to_whisper.json()["detail"]
        back = await client.post("/api/asr/engine", json={"engine": "sensevoice"})
        assert back.status_code == 200
        assert back.json() == {"engine": "sensevoice"}
        invalid = await client.post("/api/asr/engine", json={"engine": "paddle"})
        assert invalid.status_code == 422


async def test_quality_switch_rejected_without_api_key(service):
    async with httpx.AsyncClient(base_url=service, timeout=20, trust_env=False) as client:
        status = (await client.get("/api/quality")).json()
        assert status["enabled"] is False
        assert status["available"] is False
        denied = await client.post("/api/quality", json={"enabled": True})
        assert denied.status_code == 409
        assert "服务设置" in denied.json()["detail"] and "密钥" in denied.json()["detail"]
        suggest = await client.post("/api/context/suggest", json={})
        assert suggest.status_code == 409
