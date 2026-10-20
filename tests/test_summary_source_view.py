import asyncio
import os
import socket

import pytest
import uvicorn
from playwright.async_api import async_playwright
from websockets.asyncio.client import connect

from stream_filter.asr.engine import AsrEvent
from stream_filter.config import load_config
from stream_filter.server.app import create_app
from stream_filter.server.pairing import lan_addresses


@pytest.mark.models
async def test_browser_source_view_queries_actual_session_and_reports_missing_sources(tmp_path):
    config = load_config()
    config["llm"]["provider"] = "ollama"
    config["meetings_directory"] = str(tmp_path / "Meetings")
    config["preferences_directory"] = str(tmp_path / "Preferences")
    config["asr"]["recording_directory"] = str(tmp_path / "Recordings")
    config["asr"]["live_backend"] = "zipformer"
    config["session"]["topics"] = {"项目进度": config["session"]["topics"]["项目进度"]}
    app = create_app(config, enable_summary=False)
    pipeline = app.state.pipeline
    texts = ["周五之前提交五百条标注。", "会议原文包含 <会议记录> 与 & 符号。"]
    records = []
    for text in texts:
        decision = await asyncio.to_thread(
            pipeline.router.decide, text, pipeline.tracker.topics, pipeline.policy.effective()
        )
        records.append(pipeline.session.record(text, decision, 123.0))
    listener = socket.socket()
    addresses = lan_addresses()
    if not addresses:
        raise RuntimeError("配对失效验收需要真实 IPv4 局域网接口")
    listener.bind(("0.0.0.0", 0))
    listener.listen()
    url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    lan_url = f"http://{addresses[0]}:{listener.getsockname()[1]}"
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False)
    )
    task = asyncio.create_task(server.serve(sockets=[listener]))
    capture = None
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("来源查询服务启动失败")
                await asyncio.sleep(0.01)
        capture = await connect(url.replace("http", "ws", 1) + "/ws/audio")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True,
                executable_path=os.environ.get("STREAM_FILTER_TEST_BROWSER_EXECUTABLE"),
            )
            try:
                page = await browser.new_page()
                await page.add_init_script(
                    "localStorage.setItem('stream-filter.tutorial.done', '1')"
                )
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(url)
                await page.wait_for_function(
                    "document.querySelector('#conn').textContent === '已连接'"
                )
                await page.locator("#workspace-tab-minutes").click()
                await page.get_by_text("重点摘录与摘要", exact=True).click()
                await page.get_by_role("button", name="模型摘要", exact=True).click()
                await page.locator("#workspace-tab-transcript").click()
                await page.get_by_text("阅读选项", exact=True).click()
                assert await page.get_by_role("button", name="暂停跟随", exact=True).count() == 1
                await page.get_by_role("button", name="暂停跟随", exact=True).click()
                for text in texts:
                    await pipeline.push_asr_event(AsrEvent(kind="line", text=text))
                await pipeline.drain()
                await page.get_by_role("button", name="回到最新（2 个新片段）").wait_for()
                assert await page.locator("#transcript .line").count() == 2
                await page.get_by_label("只看行动项", exact=True).check()
                expected_actions = sum(
                    r.decision.action_item for r in pipeline.session.segments[2:]
                )
                assert await page.locator("#transcript .line:visible").count() == expected_actions
                await page.get_by_label("只看行动项", exact=True).uncheck()
                await page.get_by_role("button", name="回到最新（2 个新片段）").click()
                assert await page.get_by_role("button", name="暂停跟随", exact=True).is_visible()
                assert await page.locator("#return-latest").is_hidden()
                await page.set_viewport_size({"width": 1280, "height": 400})
                # 两句话不足以超出矮视口容器；撑高占位验证滚动与跟随恢复的交互
                await page.locator("#transcript").evaluate(
                    "box => { const pad = document.createElement('div');"
                    " pad.style.height = '600px'; box.appendChild(pad); }"
                )
                assert await page.locator("#transcript").evaluate(
                    "box => box.scrollHeight > box.clientHeight"
                )
                await page.locator("#transcript").evaluate(
                    "box => { box.scrollTop = box.scrollHeight; }"
                )
                await page.evaluate("new Promise(requestAnimationFrame)")
                await page.locator("#transcript").evaluate("box => { box.scrollTop = 0; }")
                await page.get_by_role("button", name="继续跟随", exact=True).wait_for()
                position = await page.locator("#transcript").evaluate("box => box.scrollTop")
                await pipeline.push_asr_event(AsrEvent(kind="line", text=texts[0]))
                await pipeline.drain()
                await page.get_by_role("button", name="回到最新（1 个新片段）").wait_for()
                assert (
                    await page.locator("#transcript").evaluate("box => box.scrollTop") == position
                )
                await page.get_by_role("button", name="回到最新（1 个新片段）").click()
                for width in (1280, 390):
                    await page.set_viewport_size({"width": width, "height": 800})
                    assert await page.evaluate(
                        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
                    )
                await page.set_viewport_size({"width": 1280, "height": 800})
                print("真实事件：暂停跟随、自动暂停、阅读位置保持、行动项筛选和宽度检查通过")
                await page.locator("#workspace-tab-minutes").click()
                await page.evaluate(
                    """async ({sessionId, seqs}) => {
                        const {createSourceView} = await import('/static/summary-sources.js');
                        document.querySelector('#summary').replaceChildren(
                            createSourceView(sessionId, seqs)
                        );
                    }""",
                    {"sessionId": pipeline.session.session_id, "seqs": [r.seq for r in records]},
                )
                async with page.expect_response(lambda r: "/segments?" in r.url) as request:
                    await page.get_by_text("查看原句 #1、#2", exact=True).click()
                response = await request.value
                assert response.status == 200
                assert response.url.endswith("/segments?seq=1&seq=2")
                await page.locator("#summary").get_by_text(texts[0], exact=True).wait_for()
                await page.locator("#summary").get_by_text(texts[1], exact=True).wait_for()
                assert await page.locator(".source-view li").count() == 2
                assert (
                    await page.get_by_role("button", name="在原文中定位 #1", exact=True).count()
                    == 1
                )
                assert await page.locator(".source-view .source-text > *").count() == 0
                await page.get_by_role("button", name="在原文中定位 #1", exact=True).click()
                await page.get_by_text(
                    "原句 #1 不在当前阅读视图中，请在摘要来源中查看。", exact=True
                ).wait_for()
                await page.locator("#workspace-tab-minutes").click()
                assert await page.locator(".source-text").first.text_content() == texts[0]
                await page.get_by_text("查看原句 #1、#2", exact=True).click()
                assert not await page.locator(".source-view ol").is_visible()
                await page.get_by_text("查看原句 #1、#2", exact=True).click()
                assert await page.locator(".source-view ol").is_visible()
                await page.evaluate(
                    """async (sessionId) => {
                        const {createSourceView} = await import('/static/summary-sources.js');
                        document.querySelector('#summary').replaceChildren(
                            createSourceView(sessionId, [3])
                        );
                    }""",
                    pipeline.session.session_id,
                )
                await page.get_by_text("查看原句 #3", exact=True).click()
                await page.get_by_role("button", name="在原文中定位 #3", exact=True).wait_for()
                await page.locator("#workspace-tab-transcript").click()
                await page.get_by_label("只看行动项", exact=True).check()
                await page.get_by_label("显示被过滤内容", exact=True).uncheck()
                await page.locator("#workspace-tab-minutes").click()
                await page.get_by_role("button", name="在原文中定位 #3", exact=True).click()
                target = page.locator('#transcript .line[data-seq="3"]')
                assert await target.is_visible()
                assert await target.evaluate("line => line === document.activeElement")
                assert await page.locator("#transcript .located").count() == 1
                assert not await page.get_by_label("只看行动项", exact=True).is_checked()
                assert await page.get_by_label("显示被过滤内容", exact=True).is_checked()
                assert await page.get_by_role("button", name="继续跟随", exact=True).is_visible()
                print("来源导航：真实原句定位、过滤解除、键盘焦点、暂停跟随与视图外提示通过")
                await page.locator("#workspace-tab-minutes").click()
                await page.evaluate(
                    """async () => {
                        const {createSourceView} = await import('/static/summary-sources.js');
                        document.querySelector('#summary').replaceChildren(
                            createSourceView('another-session', [1])
                        );
                    }"""
                )
                await page.get_by_text("查看原句 #1", exact=True).click()
                await page.get_by_text("会话或来源编号不存在", exact=True).wait_for()
                assert await page.locator(".source-view li").count() == 0
                invitation_response = await page.request.post(
                    url + "/api/pairing/token", data={"base_url": lan_url}
                )
                assert invitation_response.status == 200
                invitation = await invitation_response.json()
                redeemed = await page.request.post(
                    lan_url + "/api/pairing/redeem", data={"token": invitation["token"]}
                )
                assert redeemed.status == 200
                device = await browser.new_page()
                device.on("pageerror", lambda error: errors.append(str(error)))
                # 配对页面没有会议事件连接，单独验证查询组件的权限反馈。
                await device.context.add_cookies(await page.context.cookies(lan_url))
                await device.goto(lan_url + "/pair")
                await device.evaluate(
                    """async (sessionId) => {
                        const {createSourceView} = await import('/static/summary-sources.js');
                        document.body.replaceChildren(createSourceView(sessionId, [1]));
                    }""",
                    pipeline.session.session_id,
                )
                revoked = await page.request.post(url + "/api/pairing/revoke", data={})
                assert revoked.status == 200
                async with device.expect_response(lambda r: "/segments?" in r.url) as request:
                    await device.get_by_text("查看原句 #1", exact=True).click()
                assert (await request.value).status == 401
                await device.get_by_text("设备配对已失效，请重新配对。").wait_for()
                assert (
                    await device.get_by_role("link", name="重新配对").get_attribute("href")
                    == "/pair"
                )
                assert errors == []
                print(
                    "真实浏览器：多个原句、编号查询、文本转义、展开收起、跨会话 404 与撤销配对 401 通过"
                )
            finally:
                await browser.close()
    finally:
        if capture is not None:
            await capture.close()
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        listener.close()
