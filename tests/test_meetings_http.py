import asyncio
import os
import socket
import time
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import uvicorn
from playwright.async_api import async_playwright

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.server.app import create_app

DEFAULT_AUDIO = Path(__file__).resolve().parents[1] / "fixtures/meeting.wav"
AUDIO = Path(os.environ.get("STREAM_FILTER_TEST_AUDIO") or DEFAULT_AUDIO).resolve()


@pytest_asyncio.fixture
async def service(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    config = load_config()
    config["llm"]["provider"] = "api"
    config["meetings_directory"] = str(tmp_path / "Meetings")
    config["preferences_directory"] = str(tmp_path / "Preferences")
    config["asr"]["recording_directory"] = str(tmp_path / "Recordings")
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
        yield f"http://127.0.0.1:{port}", tmp_path / "Meetings", app
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=30)
        listener.close()


@pytest.mark.skipif(
    not AUDIO.is_file(), reason="缺少真实测试音频，可用 STREAM_FILTER_TEST_AUDIO 指定"
)
async def test_file_transcription_becomes_meeting_with_full_record(service):
    url, meetings_root, _ = service
    async with httpx.AsyncClient(base_url=url, timeout=30, trust_env=False) as client:
        settings = (await client.get("/api/settings")).json()
        assert settings["key_configured"] is False

        started = await client.post("/api/file", json={"path": str(AUDIO)})
        started.raise_for_status()
        deadline = time.monotonic() + 240
        meeting = None
        while time.monotonic() < deadline:
            topics = (await client.get("/api/meetings")).json()["topics"]
            if topics and topics[0]["meetings"]:
                meeting = topics[0]["meetings"][0]
                detail = await client.get(f"/api/meetings/{meeting['id']}")
                # 自动保存会先写出中间快照；归档契约以最终态为准：句子齐、逐句评判齐、音频已归档
                data = detail.json() if detail.status_code == 200 else {}
                if (
                    data.get("sentences")
                    and all(s["decisions"] for s in data["sentences"])
                    and list((meetings_root / "未分类" / meeting["id"] / "audio").glob("*.wav"))
                ):
                    break
            await asyncio.sleep(2)
        assert meeting is not None, "转写完成后没有生成会议"
        detail = (await client.get(f"/api/meetings/{meeting['id']}")).json()
        assert detail["sentences"], "会议缺少原稿"
        assert all(s["decisions"] for s in detail["sentences"]), "原稿缺少 Laya 逐句评判"
        audio_dir = meetings_root / "未分类" / meeting["id"] / "audio"
        assert list(audio_dir.glob("*.wav")), "会议文件夹没有原始音频"
        assert (audio_dir.parent / "transcript.txt").read_text() == "".join(
            s["text"] for s in detail["sentences"]
        )

        revision = await client.put(
            f"/api/meetings/{meeting['id']}/transcript",
            json={
                "sentences": [
                    {"source_id": detail["sentences"][0]["source_id"], "text": "人工修订后的句子"}
                ]
            },
        )
        revision.raise_for_status()
        detail = (await client.get(f"/api/meetings/{meeting['id']}")).json()
        assert detail["sentences"][0]["revised"] == "人工修订后的句子"

        await client.post(f"/api/meetings/{meeting['id']}/lock", json={"password": "pass-1234"})
        denied = await client.get(f"/api/meetings/{meeting['id']}")
        assert denied.status_code == 404 and "密码" in denied.json()["detail"]
        unlocked = await client.get(
            f"/api/meetings/{meeting['id']}", params={"password": "pass-1234"}
        )
        assert unlocked.status_code == 200

        assert settings["summary_ready"] is False
        first_ids = {s["source_id"] for s in detail["sentences"]}
        started = await client.post("/api/file", json={"path": str(AUDIO)})
        started.raise_for_status()
        deadline = time.monotonic() + 120
        second = None
        while time.monotonic() < deadline:
            topics = (await client.get("/api/meetings")).json()["topics"]
            other = [m for t in topics for m in t["meetings"] if m["id"] != meeting["id"]]
            if other:
                second = (await client.get(f"/api/meetings/{other[0]['id']}")).json()
                if second.get("sentences") and second["meta"]["audio"]:
                    break
            await asyncio.sleep(1)
        assert second and second["sentences"]
        assert first_ids.isdisjoint({s["source_id"] for s in second["sentences"]})
        name = second["meta"]["audio"][0]
        audio = await client.get(
            f"/api/meetings/{second['id']}/audio/{name}", headers={"Range": "bytes=0-43"}
        )
        assert audio.status_code == 206
        assert audio.content[:4] == b"RIFF"
        assert len(audio.content) == 44
        assert "本地按原句摘录" in second["summary"]
        regenerated = await client.post(f"/api/meetings/{second['id']}/summarize", json={})
        regenerated.raise_for_status()
        added = await client.put(
            f"/api/meetings/{second['id']}/transcript",
            json={"sentences": [{"source_id": 0, "text": "补充说明：白菜放入清汤，蒸十分钟。"}]},
        )
        added.raise_for_status()
        edited = (await client.get(f"/api/meetings/{second['id']}")).json()
        addition = edited["sentences"][-1]
        assert addition["manual"] and addition["decisions"]
        removed = await client.put(
            f"/api/meetings/{second['id']}/transcript",
            json={
                "sentences": [
                    {
                        "source_id": addition["source_id"],
                        "text": addition["revised"],
                        "deleted": True,
                    }
                ]
            },
        )
        removed.raise_for_status()
        moved = await client.patch(f"/api/meetings/{second['id']}", json={"topic": "使用者乙"})
        moved.raise_for_status()
        locked = await client.post(
            "/api/meetings/topics/使用者乙/lock", json={"password": "topic-1234"}
        )
        locked.raise_for_status()
        assert (await client.get(f"/api/meetings/{second['id']}")).status_code == 404
        assert (await client.get(f"/api/meetings/{second['id']}/audio/{name}")).status_code == 404
        topics = (await client.get("/api/meetings")).json()["topics"]
        assert next(t for t in topics if t["name"] == "使用者乙")["meetings"] == []
        unlocked = await client.post(
            "/api/meetings/topics/使用者乙/unlock", json={"password": "topic-1234"}
        )
        unlocked.raise_for_status()
        assert (await client.get(f"/api/meetings/{second['id']}")).status_code == 200
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True,
                executable_path=os.environ.get("STREAM_FILTER_TEST_BROWSER_EXECUTABLE"),
            )
            try:
                page = await browser.new_page(viewport={"width": 1280, "height": 820})
                await page.goto(url)
                await page.get_by_role("button", name="口播稿", exact=True).first.click()
                expected = (await client.get("/api/transcript")).json()["sentences"]
                await page.wait_for_function(
                    "document.querySelectorAll('.verbatim-text').length > 0"
                )
                assert "".join(await page.locator(".verbatim-text").all_text_contents()) == "".join(
                    s["text"] for s in expected
                )
                assert await page.locator(".verbatim-density").count() == len(expected)
                await page.locator("#view-sentences").click()
                await page.wait_for_function(
                    "document.querySelectorAll('#transcript .sentence-text').length > 0"
                )
                assert await page.locator("#transcript .sentence-text").count() == len(expected)
                row = page.locator(f'.tree-meeting[data-meeting-id="{second["id"]}"]')
                await row.click()
                await page.wait_for_function("document.body.dataset.page === 'meeting'")
                assert await page.locator("body").get_attribute("data-page") == "meeting"
                assert await page.locator("#meeting-detail").is_visible()
                assert await row.get_attribute("aria-current") == "page"
                assert await page.locator(".meeting-sentence textarea").count() > 0
                assert await page.locator(".meeting-summary").is_visible()
                page.once("dialog", lambda dialog: dialog.accept("整理后的课堂"))
                await page.get_by_role("button", name="重命名会议", exact=True).click()
                await row.filter(has_text="整理后的课堂").wait_for()
                folder = page.locator(".folder-branch").filter(
                    has=page.locator(".folder-name", has_text="使用者乙")
                )
                await folder.locator(".folder-menu").click()
                page.once("dialog", lambda dialog: dialog.accept("课程资料"))
                await folder.get_by_role("button", name="重命名文件夹").click()
                await page.locator(".folder-name", has_text="课程资料").wait_for()
                await page.wait_for_function(
                    "document.querySelector('#meeting-detail').textContent.includes('课程资料')"
                )
                assert not (meetings_root / "使用者乙").exists()
                actual = (await client.get(f"/api/meetings/{second['id']}")).json()
                assert actual["meta"]["topic"] == "课程资料"
                assert actual["meta"]["name"] == "整理后的课堂"
                assert Path(actual["path"]).parent == meetings_root / "课程资料"
                assert (Path(actual["path"]) / "audio" / name).is_file()
                page.once("dialog", lambda dialog: dialog.accept("课堂归档"))
                await page.get_by_role("button", name="移动主题", exact=True).click()
                await page.locator(".folder-name", has_text="课堂归档").wait_for()
                await page.wait_for_function(
                    "document.querySelector('#meeting-detail').textContent.includes('课堂归档')"
                )
                actual = (await client.get(f"/api/meetings/{second['id']}")).json()
                assert Path(actual["path"]).parent == meetings_root / "课堂归档"
                destination = page.locator(".folder-branch").filter(
                    has=page.locator(".folder-name", has_text="未分类")
                )
                await row.drag_to(destination.locator("summary"))
                await page.wait_for_function(
                    "document.querySelector('#meeting-detail').textContent.includes('未分类')"
                )
                actual = (await client.get(f"/api/meetings/{second['id']}")).json()
                assert Path(actual["path"]).parent == meetings_root / "未分类"
            finally:
                await browser.close()


async def test_workspace_navigation_and_real_folder_creation(service):
    url, root, _ = service
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("STREAM_FILTER_TEST_BROWSER_EXECUTABLE")
        )
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 820})
            await page.add_init_script("localStorage.setItem('stream-filter.tutorial.done', '1')")
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(url)
            async with httpx.AsyncClient(base_url=url) as client:
                rejected = await client.post("/api/audio/live", json={"pid": 0})
                assert rejected.status_code == 422
                assert "具体软件" in rejected.json()["detail"]
            await page.locator('#audio-source option[value="microphone"]').wait_for(
                state="attached"
            )
            assert await page.locator("#audio-source").input_value() == ""
            assert await page.locator('#audio-source option[value="0"]').count() == 0
            await page.locator("#audio-source").select_option("microphone")
            assert await page.locator("#start-listening").is_enabled()
            await page.get_by_role("button", name="会议文件夹", exact=True).click()
            assert await page.locator("#library-page").is_visible()
            assert not await page.locator(".live-workspace").is_visible()
            await page.locator("#new-topic-name").fill("主题文件夹核验")
            await page.locator("#topic-create-form button").click()
            await (
                page.locator("#meetings-list summary").filter(has_text="主题文件夹核验").wait_for()
            )
            assert (root / "主题文件夹核验").is_dir()
            assert await page.locator(
                "#folder-tree .folder-name", has_text="主题文件夹核验"
            ).is_visible()
            assert str(root) in await page.locator("#library-location").text_content()
            await page.get_by_role("button", name="实时录制", exact=True).click()
            await page.locator("#recording-topic").select_option("主题文件夹核验")
            assert await page.locator("#recording-topic").input_value() == "主题文件夹核验"
            await page.get_by_role("button", name="服务设置", exact=True).click()
            assert await page.locator(
                "#folder-tree .folder-name", has_text="主题文件夹核验"
            ).is_visible()
            await page.locator(".folder-menu").click()
            page.once("dialog", lambda dialog: dialog.accept("重新命名的主题"))
            await page.get_by_role("button", name="重命名文件夹", exact=True).click()
            await page.locator("#folder-tree .folder-name", has_text="重新命名的主题").wait_for()
            assert (root / "重新命名的主题").is_dir()
            assert not (root / "主题文件夹核验").exists()
            assert await page.locator("#settings-page").is_visible()
            assert await page.locator("#api-key-input").is_visible()
            assert await page.locator("#online-summary").is_visible()
            assert not await page.locator("#online-summary").is_checked()
            await page.locator("#test-service").click()
            await page.wait_for_function(
                "document.querySelector('#service-test-result').textContent.includes('未配置')"
            )
            await page.set_viewport_size({"width": 390, "height": 844})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
        finally:
            await browser.close()


async def test_live_guidance_and_reading_space_remain_usable(service):
    url, _, _ = service
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("STREAM_FILTER_TEST_BROWSER_EXECUTABLE")
        )
        try:
            page = await browser.new_page()
            for width, height in [(1280, 800), (1024, 700), (390, 844)]:
                await page.set_viewport_size({"width": width, "height": height})
                await page.add_init_script(
                    "localStorage.setItem('stream-filter.tutorial.done', '1')"
                )
                await page.goto(url)
                await page.locator("#prepare-settings").click()
                assert await page.locator("#context-form").is_visible(), (
                    "本场设置入口没有展示场景引导"
                )
                assert await page.locator("#workspace-drawer-close").is_visible()
                await page.locator("#workspace-drawer-close").click()
                await page.get_by_role("button", name="使用教程", exact=True).click()
                await page.locator("#help-tour").click()
                await page.locator(".tour-card").get_by_role("button", name="下一步").click()
                await page.locator(".tour-card").get_by_role("button", name="下一步").click()
                await page.locator(".tour-card").get_by_role("button", name="下一步").click()
                await page.locator(".tour-card").get_by_role("button", name="下一步").click()
                assert await page.locator("#workspace-tabs").is_visible()
                reading = await page.locator("#transcript").bounding_box()
                assert reading["height"] >= 240, f"{width}宽度下全文阅读区域被挤压：{reading}"
                assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert await page.locator("#workspace-transcript").is_visible()
                assert await page.locator("#workspace-minutes").is_hidden()
                assert await page.locator("#workspace-structure").is_hidden()
                await page.keyboard.press("Escape")
        finally:
            await browser.close()


async def test_compact_selection_survives_live_updates(service):
    url, _, app = service
    pipeline = app.state.pipeline
    first = "请在周四下午五点前提交接口测试报告。"
    second = "音频采用十六千赫兹单声道格式。"
    await pipeline.push_asr_event(
        AsrEvent(kind="line", text=first, start=0, end=5, final_sentence=True)
    )
    await pipeline.finish_input()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True, executable_path=os.environ.get("STREAM_FILTER_TEST_BROWSER_EXECUTABLE")
        )
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 820})
            await page.add_init_script("localStorage.setItem('stream-filter.tutorial.done', '1')")
            await page.goto(url)
            await page.get_by_role("button", name="使用教程", exact=True).click()
            await page.locator("#compact-window").click()
            await page.wait_for_function(
                "text => document.getElementById('compact-text').textContent === text", arg=first
            )
            selected = await page.evaluate(
                """() => {
                    const text = document.getElementById('compact-text').firstChild;
                    const range = document.createRange();
                    range.setStart(text, 0); range.setEnd(text, 6);
                    const selection = window.getSelection();
                    selection.removeAllRanges(); selection.addRange(range);
                    return selection.toString();
                }"""
            )
            await pipeline.push_asr_event(
                AsrEvent(kind="line", text=second, start=5, end=10, final_sentence=True)
            )
            await pipeline.finish_input()
            await page.wait_for_function(
                "document.querySelectorAll('#transcript .line').length === 2"
            )
            assert await page.evaluate("window.getSelection().toString()") == selected
            assert await page.locator("#compact-text").text_content() == first
            await page.evaluate("window.getSelection().removeAllRanges()")
            await page.wait_for_function(
                "text => document.getElementById('compact-text').textContent === text", arg=second
            )
        finally:
            await browser.close()
