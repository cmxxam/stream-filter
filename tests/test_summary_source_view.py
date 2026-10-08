import asyncio
import socket

import pytest
import uvicorn
from playwright.async_api import async_playwright

from stream_filter.config import load_config
from stream_filter.server.app import create_app
from stream_filter.server.pairing import lan_addresses


@pytest.mark.models
async def test_browser_source_view_queries_actual_session_and_reports_missing_sources():
    config = load_config()
    config["llm"]["provider"] = "ollama"
    app = create_app(config)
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
    try:
        async with asyncio.timeout(10):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("来源查询服务启动失败")
                await asyncio.sleep(0.01)
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(url)
                await page.wait_for_function(
                    "document.querySelector('#conn').textContent === '已连接'"
                )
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
                await page.get_by_text(texts[0], exact=True).wait_for()
                await page.get_by_text(texts[1], exact=True).wait_for()
                assert await page.locator(".source-view li").count() == 2
                assert await page.locator(".source-view li > *").count() == 0
                await page.get_by_text("查看原句 #1、#2", exact=True).click()
                assert not await page.locator(".source-view ol").is_visible()
                await page.get_by_text("查看原句 #1、#2", exact=True).click()
                assert await page.locator(".source-view ol").is_visible()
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
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        listener.close()
