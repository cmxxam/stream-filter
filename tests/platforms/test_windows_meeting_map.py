"""Offline contracts: fake model replies and PCM are not content-quality acceptance."""

import asyncio
import json
import runpy
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from stream_filter.config import REPO_ROOT, load_config
from stream_filter.decision.cascade_router import CascadeRouter
from stream_filter.llm.meeting_map import MapAudit, MeetingMap
from stream_filter.platforms.windows.meeting_map import WindowsMeetingMap, _WindowsAuditAdapter
from stream_filter.server import app as server_app
from stream_filter.server import live_audio
from stream_filter.server.model_store import ModelStore


def point(**changes):
    return {
        "title": "报告提交",
        "detail": "周五提交报告。",
        "kind": "action",
        "source_ids": [1],
        **changes,
    }


def audit(*, status="accepted", additions=()):
    return {
        "verdicts": [point(point_id="s1p1", status=status, reason="按原句复核。")],
        "additions": list(additions),
    }


def invalid_audit():
    return audit(
        additions=[
            point(kind="uncertain", title="提交渠道", detail="报告发到群里。"),
            point(kind="uncertain", title="确认人", detail="经理负责确认。"),
        ]
    )


def sources():
    text = "周五提交报告，报告发到群里，经理负责确认。"
    return [{"source_id": 1, "text": text, "revised": text}]


class Replies:
    model = "deepseek-flash"
    max_tokens = 41

    def __init__(self, *audits):
        self.audits = list(audits)
        self.calls = []

    def chat(self, system, user, schema):
        self.calls.append((system, user, schema))
        kind = schema["title"]
        if kind == "MapPart":
            value = {"sections": [{"title": "报告提交", "points": [point()]}]}
        elif kind == "MapAudit":
            value = self.audits.pop(0)
        elif kind == "MapOutline":
            points = json.loads(user)["points"]
            value = {
                "sections": [
                    {
                        "title": points[0]["title"],
                        "groups": [
                            {"title": row["title"], "point_ids": [row["point_id"]]}
                            for row in points
                        ],
                    }
                ]
            }
        else:
            raise AssertionError(kind)
        if isinstance(value, Exception):
            raise value
        return json.dumps(value, ensure_ascii=False)


def records(directory):
    paths = list(directory.glob("structure-audit-windows-*.jsonl"))
    assert len(paths) == 1
    return [json.loads(line) for line in paths[0].read_text(encoding="utf-8").splitlines()]


def test_normal_and_uncertain_verdicts_keep_one_call_and_non_audit_is_unchanged(tmp_path):
    base = Replies(audit(status="uncertain"))
    adapter = _WindowsAuditAdapter(base, tmp_path)
    adapter.max_tokens = 8192
    adapter.chat("draft-system", "{}", {"title": "MapPart"})
    raw = adapter.chat("audit-system", "{}", MapAudit.model_json_schema())
    assert MapAudit.model_validate_json(raw).verdicts[0].status == "uncertain"
    assert base.calls[0][:2] == ("draft-system", "{}")
    assert "uncertain只能填写在verdicts.status" in base.calls[1][0]
    assert len(base.calls) == 2 and adapter.correction_requests == 0
    assert base.max_tokens == 8192 and adapter.model == base.model
    assert not list(tmp_path.iterdir())


def test_repair_reuses_old_draft_cache_and_does_not_promote_uncertain_additions(
    monkeypatch, tmp_path
):
    checkpoint = tmp_path / "structure-progress.json"
    base = Replies(invalid_audit(), invalid_audit(), audit())
    monkeypatch.setattr(MeetingMap, "adapter", lambda self: base)
    # A pre-existing failed shared run has a validated draft but an invalid audit.
    with pytest.raises(ValidationError):
        MeetingMap({}).generate(sources(), "会议", "", checkpoint=checkpoint)
    assert len(base.calls) == 2
    assert "uncertain只能填写在verdicts.status" not in base.calls[1][0]
    generated = WindowsMeetingMap({}).generate(sources(), "会议", "", checkpoint=checkpoint)
    assert generated["requests"] == 3 and generated["reused_requests"] == 1
    assert len(base.calls) == 5
    assert len(generated["sections"][0]["points"]) == 1
    assert generated["sections"][0]["points"][0]["kind"] == "action"
    attempts = records(tmp_path)
    assert attempts[0]["raw"] == json.dumps(invalid_audit(), ensure_ascii=False)
    assert len(attempts[0]["errors"]) == 2 and attempts[1]["format_valid"]
    correction = json.loads(base.calls[3][1])
    assert json.loads(correction["original_request_json"])["sources"][0]["source_id"] == 1
    cached = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert set(cached) == {"requests"}
    assert cached["requests"]["whole-meeting-audit"]["validated"]
    assert MapAudit.model_validate_json(cached["requests"]["whole-meeting-audit"]["raw"])
    reused = WindowsMeetingMap({}).generate(sources(), "会议", "", checkpoint=checkpoint)
    assert reused["requests"] == 0 and reused["reused_requests"] == 3
    assert len(base.calls) == 5
    assert len(list(tmp_path.glob("structure-audit-windows-*.jsonl"))) == 1


@pytest.mark.parametrize("second", [invalid_audit(), RuntimeError("synthetic transport failure")])
def test_failed_correction_stops_after_two_calls_and_preserves_attempts(tmp_path, second):
    base = Replies(invalid_audit(), second)
    adapter = _WindowsAuditAdapter(base, tmp_path)
    with pytest.raises(ValueError, match="纠正.*(未完成|未通过)"):
        adapter.chat("system", "{}", MapAudit.model_json_schema())
    assert len(base.calls) == 2
    attempts = records(tmp_path)
    assert [row["attempt"] for row in attempts] == [1, 2]
    if isinstance(second, dict):
        assert attempts[1]["raw"] == attempts[0]["raw"]
    else:
        assert attempts[1]["error_type"] == "RuntimeError"
    # Another explicit user retry produces a new record, never overwriting failures.
    base.audits = [invalid_audit(), invalid_audit()]
    with pytest.raises(ValueError):
        adapter.chat("system", "{}", MapAudit.model_json_schema())
    assert len(list(tmp_path.glob("structure-audit-windows-*.jsonl"))) == 2


def test_mixed_schema_errors_do_not_retry(tmp_path):
    bad = invalid_audit()
    bad["verdicts"][0]["status"] = "invalid-status"
    base = Replies(bad)
    with pytest.raises(ValidationError):
        _WindowsAuditAdapter(base, tmp_path).chat("system", "{}", MapAudit.model_json_schema())
    assert len(base.calls) == 1
    assert records(tmp_path)[0]["attempt"] == 1


def test_repaired_invalid_sources_still_fail_shared_audit(monkeypatch, tmp_path):
    base = Replies(invalid_audit(), audit(additions=[point(source_ids=[999])]))
    monkeypatch.setattr(MeetingMap, "adapter", lambda self: base)
    checkpoint = tmp_path / "structure-progress.json"
    with pytest.raises(ValueError, match="引用了无效或重复原句"):
        WindowsMeetingMap({}).generate(sources(), "会议", "", checkpoint=checkpoint)
    cache = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert not cache["requests"]["whole-meeting-audit"]["validated"]
    assert len(base.calls) == 3  # draft, initial audit, correction; no outline
    assert records(tmp_path)[1]["format_valid"]  # format success is not evidence approval


def test_concurrent_meetings_use_separate_repair_contexts(monkeypatch, tmp_path):
    barrier = threading.Barrier(2)
    adapters = []

    def factory(self):
        base = Replies(invalid_audit(), audit())
        original = base.chat

        def chat(system, user, schema):
            if schema["title"] == "MapPart":
                barrier.wait(timeout=5)
            return original(system, user, schema)

        base.chat = chat
        adapters.append(base)
        return base

    monkeypatch.setattr(MeetingMap, "adapter", factory)
    generator = WindowsMeetingMap({})

    def generate(name):
        folder = tmp_path / name
        folder.mkdir()
        result = generator.generate(
            sources(), name, "", checkpoint=folder / "structure-progress.json"
        )
        assert result["requests"] == 4
        attempts = records(folder)
        assert len(attempts) == 2
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(generate, ["one", "two"]))
    assert [row["title"] for row in results] == ["one", "two"]
    assert len(adapters) == 2
    assert all(len(base.calls) == 4 and base.max_tokens == 8192 for base in adapters)


@pytest.mark.parametrize("injected", [False, True])
async def test_default_and_injected_instance_cover_manual_and_automatic_generation(
    monkeypatch, tmp_path, injected
):
    config = load_config()
    config["speaker"]["enabled"] = False
    config["asr_hybrid"]["mode"] = "off"
    config["quality"]["enabled"] = False
    config["meetings_directory"] = str(tmp_path / "meetings")
    config["preferences_directory"] = str(tmp_path / "preferences")
    config["asr"]["recording_directory"] = str(tmp_path / "recordings")
    monkeypatch.delenv("STREAM_FILTER_ONLINE_SERVICES", raising=False)
    engine = SimpleNamespace(load=lambda: None, unload=lambda: None)
    monkeypatch.setattr(server_app.LayaEngine, "from_config", lambda config: engine)
    monkeypatch.setattr(CascadeRouter, "validate_context", lambda *args: None)
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: pytest.fail("unexpected network"))
    defaults = []

    class RecordingMap:
        def __init__(self):
            self.calls = []

        def __bool__(self):
            return False  # injection must use an explicit None check

        def generate(self, sentences, title, focus, *args):
            self.calls.append(title)
            return {"title": title, "sections": []}

    def default_factory(config):
        result = RecordingMap()
        defaults.append(result)
        return result

    monkeypatch.setattr(server_app, "MeetingMap", default_factory)
    chosen = RecordingMap()
    models = ModelStore([tmp_path], tmp_path)
    monkeypatch.setattr(models, "installed", lambda model_id: True)
    options = {"meeting_map": chosen} if injected else {}
    app = server_app.create_app(config, enable_summary=False, model_store=models, **options)
    assert len(defaults) == (0 if injected else 1)
    if not injected:
        chosen = defaults[0]
    app.state.quality.available = lambda: True

    class Source:
        device_info = {}

        def __init__(self):
            self.stopped = asyncio.Event()

        async def start(self):
            pass

        async def chunks(self):
            yield b"\x01\x00" * 1600
            await self.stopped.wait()

        def request_stop(self):
            self.stopped.set()

        async def close(self):
            self.stopped.set()

    source = Source()
    monkeypatch.setattr(live_audio, "create_audio_source", lambda *args, **kwargs: source)
    monkeypatch.setattr(server_app, "validate_audio_source", lambda source: None)
    monkeypatch.setattr(
        server_app, "system_output", AsyncMock(return_value={"index": 1, "name": "Synthetic"})
    )

    async def consume(journal, offset):
        async for _ in journal.chunks(3200):
            pass

    live = app.state.live
    live._consume = consume
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        assert (await client.post("/api/audio/live", json={"source": "system"})).status_code == 202
        try:
            async with asyncio.timeout(5):
                while live.journal is None or not live.journal.written:
                    await asyncio.sleep(0.01)
            snapshot = (await client.get("/api/mobile/snapshot")).json()
            meeting_id = snapshot["meeting"]["id"]
            assert (await client.post("/api/audio/stop", json={})).status_code == 200
            async with asyncio.timeout(5):
                while True:
                    status = (await client.get("/api/structure")).json()
                    if status.get("structure") and not status["generating"]:
                        break
                    await asyncio.sleep(0.01)
            assert len(chosen.calls) == 1  # automatic generation after archiving
            response = await client.post("/api/structure", json={"meeting_id": meeting_id})
            assert response.status_code == 200, response.text
            assert len(chosen.calls) == 2  # manual generation uses the same instance
        finally:
            await live.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="实际 Windows 启动入口")
def test_windows_entry_explicitly_injects_repair_without_changing_launch_options(
    monkeypatch, tmp_path
):
    import uvicorn

    from stream_filter import config as config_module
    from stream_filter.platforms.windows import models as windows_models

    config = load_config()
    original_asr = {
        key: value for key, value in config["asr"].items() if key != "recording_directory"
    }
    captured = {}
    application, model_store = object(), object()
    monkeypatch.setattr(config_module, "load_config", lambda: config)
    monkeypatch.setattr(config_module, "load_user_env", lambda: None)
    monkeypatch.setattr(windows_models, "create_model_store", lambda path: model_store)

    def create(config, **options):
        captured.update(config=config, **options)
        return application

    def run(app, **options):
        captured.update(app=app, run_options=options)

    monkeypatch.setattr(server_app, "create_app", create)
    monkeypatch.setattr(uvicorn, "run", run)
    monkeypatch.setattr(
        sys,
        "argv",
        ["serve.py", "--lan", "--port", "8317", "--data-dir", str(tmp_path / "data")],
    )
    runpy.run_path(str(REPO_ROOT / "scripts/windows/serve.py"), run_name="__main__")
    assert isinstance(captured["meeting_map"], WindowsMeetingMap)
    assert captured["meeting_map"].config is config
    assert captured["model_store"] is model_store
    assert captured["app"] is application and captured["wait_for_pause"] is False
    assert captured["run_options"] == {"host": "0.0.0.0", "port": 8317, "proxy_headers": False}
    assert {key: config["asr"][key] for key in original_asr} == original_asr
