"""Verify browser handoff controls without opening the user's default browser."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    from app.main import app
    import uvicorn
    from playwright.async_api import async_playwright, expect

    (case.workspace / "demo.html").write_text("<!doctype html><title>Preview test</title><h1>Test page</h1>", encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(.05)
            base = f"http://127.0.0.1:{listener.getsockname()[1]}"
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    with patch("app.main.os.startfile", create=True) as launch:
                        await page.goto(base + "/?tab=preview", wait_until="networkidle")
                        await page.locator('.tree-row[data-path="demo.html"]').click()
                        async with page.expect_response("**/api/system-browser/open") as response:
                            await page.locator("[data-system-browser-path]").click()
                        assert (await response.value).ok
                        await expect(page.locator("[data-system-browser-path]")).to_be_visible()
                        # Wait for the POST to reach the mocked OS launcher.
                        for _ in range(50):
                            if launch.called:
                                break
                            await asyncio.sleep(.05)
                        assert launch.call_count == 1
                        launch.assert_called_with((case.workspace / "demo.html").resolve().as_uri())
                        assert "/preview-sandbox/" in await page.locator(".html-open-link").get_attribute("href")
                        assert "/preview-sandbox/" in await page.locator(".html-preview-frame").get_attribute("src")
                        shots = ROOT.parent / ".test-runs/system-browser-ui"
                        shots.mkdir(parents=True, exist_ok=True)
                        await page.screenshot(path=str(shots / "preview-desktop.png"))
                        await page.locator("#collapseSidebar").click()
                        await page.set_viewport_size({"width": 390, "height": 844})
                        await page.locator("#showInspector").click()
                        await page.locator("[data-system-browser-path]").scroll_into_view_if_needed()
                        await expect(page.locator("[data-system-browser-path]")).to_be_visible()
                        await page.screenshot(path=str(shots / "preview-narrow.png"))
                        await page.set_viewport_size({"width": 1440, "height": 1000})
                        async def state(route):
                            await route.fulfill(json={"active": True, "url": "https://example.com/demo", "title": "Demo"})
                        await page.route("**/api/browser/chats/*", state)
                        await page.goto(base + "/?tab=browser", wait_until="networkidle")
                        await expect(page.locator("#browserSystemOpen")).to_be_enabled()
                        async with page.expect_response("**/api/system-browser/open"):
                            await page.locator("#browserSystemOpen").click()
                        launch.assert_called_with("https://example.com/demo")
                        await page.goto(base + f"/browser.html?chat_id={case.chat}", wait_until="networkidle")
                        async with page.expect_response("**/api/system-browser/open"):
                            await page.locator("#dashboardSystemOpen").click()
                        assert launch.call_count == 3
                        await page.screenshot(path=str(shots / "desktop.png"))
                        await page.set_viewport_size({"width": 390, "height": 844})
                        await page.locator("#dashboardSystemOpen").scroll_into_view_if_needed()
                        await expect(page.locator("#dashboardSystemOpen")).to_be_visible()
                        await page.screenshot(path=str(shots / "narrow.png"))
                        assert not errors, errors
                        print("Passed: HTML preview, Browser inspector and standalone handoff; desktop/narrow; no real OS launches.")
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
