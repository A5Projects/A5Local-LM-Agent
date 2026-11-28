"""Disposable preview isolation and same-session human takeover integration test."""
import asyncio
import json
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    import uvicorn
    from playwright.async_api import async_playwright, expect
    from app import config
    from app.main import app, RUNNING_CHAT_TASKS
    from app.browser_agent import browser_manager
    from app.workspace.sandbox import WorkspaceError

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        preview_port = free.getsockname()[1]
    case.settings.preview_port = preview_port
    case.settings.preview_network_policy = "local-only"
    case.settings.allow_browser_tools = True
    case.settings.browser_allowed_local_origins = [f"http://127.0.0.1:{preview_port}"]
    config.save_settings(case.settings)
    source = ROOT / "app/coding/story-gen-local.html"
    (case.workspace / "story.html").write_bytes(source.read_bytes())
    (case.workspace / "controls.html").write_text('''<!doctype html><title>Manual fixture</title>
<input id="text" aria-label="Test text"><button id="button" onclick="localStorage.test=document.querySelector('input').value;document.querySelector('p').textContent=localStorage.test">Apply</button><p>waiting</p>''', encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done(): await task
                await asyncio.sleep(.05)
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1500, "height": 1000})
                    errors, requests = [], []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    async def models(route):
                        requests.append(route.request.url)
                        await route.fulfill(json={"data": [{"id": "test-model"}]}, headers={"Access-Control-Allow-Origin": "*"})
                    await page.context.route("**/v1/models", models)
                    await page.goto(base + "/?tab=preview", wait_until="networkidle")
                    await page.locator('.tree-row[data-path="story.html"]').click()
                    embedded = page.frame_locator(".html-preview-frame")
                    assert await embedded.locator("body").evaluate("() => {localStorage.test='stored';return localStorage.test}") == "stored"
                    assert await embedded.locator("body").evaluate("() => {try {parent.document.title;return false;}catch{return true;}}")
                    # The story's tall dialog is easiest to operate in its full-tab view.
                    async with page.expect_popup() as popup:
                        await page.get_by_role("link", name="Open full tab").click()
                    frame = await popup.value
                    await frame.wait_for_load_state("networkidle")
                    await frame.locator("#settingsBtn").click()
                    await frame.locator("#settingsSaveBtn").click()
                    await expect(frame.locator("#settingsDlg")).not_to_be_visible()
                    await frame.locator("#settingsBtn").click()
                    await frame.locator("#settingsTestBtn").click()
                    await expect(frame.locator("#statusMsgEl")).to_contain_text("reachable")
                    assert requests
                    assert await frame.locator("body").evaluate("() => {localStorage.test='stored';return localStorage.test}") == "stored"
                    # Even unrestricted pages cannot use the agent API.
                    assert (await page.request.get(base + "/api/ping", headers={"Origin": f"http://127.0.0.1:{preview_port}"})).status == 403
                    assert (await page.request.post(base + "/api/app/shutdown", headers={"Origin": "null"}, data={})).status == 403
                    assert (await page.request.get(f"http://127.0.0.1:{preview_port}/api/settings")).status == 404
                    await frame.locator("#settingsCloseBtn").click()
                    await frame.close()
                    shots = ROOT.parent / ".test-runs/preview-takeover-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shots / "preview.png"))
                    metadata = await (await page.request.get(base + "/api/workspace/file?path=controls.html")).json()
                    await page.locator('[data-tab="browser"]').click()
                    await page.locator("#browserAddress").fill(metadata["preview_url"])
                    await page.locator("#browserAddressForm button").click()
                    await expect(page.locator("#browserTitle")).to_have_text("Manual fixture")
                    running = asyncio.get_running_loop().create_future()
                    RUNNING_CHAT_TASKS[case.chat] = running
                    try:
                        rejected = await page.request.post(base + f"/api/browser/chats/{case.chat}/manual", headers={"X-Local-Agent-Control": "1"}, data={"action": "takeover"})
                        assert rejected.status == 409
                    finally:
                        RUNNING_CHAT_TASKS.pop(case.chat, None)
                        running.cancel()
                    await page.locator("#browserManual [data-takeover]").click()
                    await expect(page.locator("#browserManual [data-takeover]")).to_have_text("Return control")
                    try:
                        await browser_manager.observe(case.chat, case.settings)
                        raise AssertionError("Model must not control a manually owned session")
                    except WorkspaceError:
                        pass
                    session = browser_manager.sessions[case.chat]
                    initial_page = session.active_page
                    # Click through the rendered screenshot using the real page's element bounds.
                    async def click_element(selector):
                        await page.locator("#browserScreenshot").scroll_into_view_if_needed()
                        await expect(page.locator("#browserScreenshot")).to_be_visible()
                        await page.wait_for_function("document.getElementById('browserScreenshot').naturalWidth === 1440")
                        box = await initial_page.locator(selector).bounding_box()
                        shot = await page.locator("#browserScreenshot").bounding_box()
                        scale = min(shot["width"] / 1440, shot["height"] / 900)
                        x = shot["x"] + (shot["width"] - 1440 * scale) / 2 + (box["x"] + box["width"] / 2) * scale
                        y = shot["y"] + (shot["height"] - 900 * scale) / 2 + (box["y"] + box["height"] / 2) * scale
                        async with page.expect_response(lambda r: r.url.endswith("/manual") and r.request.post_data_json.get("action") == "click") as response:
                            await page.mouse.click(x, y)
                        result = await (await response.value).json()
                        assert "detail" not in result, result
                    await click_element("#text")
                    await expect(initial_page.locator("#text")).to_be_focused()
                    await page.locator("#browserManual input").fill("human state retained")
                    async with page.expect_response(lambda r: r.url.endswith("/manual") and r.request.post_data_json.get("action") == "text"):
                        await page.locator("#browserManual [data-text]").click()
                    await expect(initial_page.locator("#text")).to_have_value("human state retained")
                    await click_element("#button")
                    await expect(initial_page.locator("p")).to_have_text("human state retained")
                    await page.screenshot(path=str(shots / "manual.png"))
                    await page.locator("#browserManual [data-takeover]").click()
                    await expect(page.locator("#browserManual [data-takeover]")).to_have_text("Take control")
                    observation = await browser_manager.observe(case.chat, case.settings)
                    assert "human state retained" in observation["visible_text"]
                    assert session.active_page is initial_page
                    blocked = await browser_manager.open(case.chat, case.settings, "https://example.com")
                    assert not blocked["ok"]
                    await page.goto(base + f"/browser.html?chat_id={case.chat}", wait_until="networkidle")
                    await page.locator("#dashboardManual [data-takeover]").click()
                    await expect(page.locator("#dashboardManual [data-takeover]")).to_have_text("Return control")
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.screenshot(path=str(shots / "narrow.png"))
                    assert not errors, errors
                    print(json.dumps({"story_save_and_connection": "passed (mock server)", "preview_isolation": "passed", "manual_handoff": "passed", "network_policy": "passed", "screenshots": str(shots)}))
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    case = SkillsCase()
    case.setUp()
    try:
        with patch("app.main.ModelClient.server_reachable", new=AsyncMock(return_value=False)):
            asyncio.run(check(case))
    finally:
        case.doCleanups()
