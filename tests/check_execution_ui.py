"""Isolated sandbox settings/approval UI checks; no model-server traffic."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    from app import config, db, execution, main
    import uvicorn
    from playwright.async_api import async_playwright, expect

    @execution.execution_run
    async def simulated_run(chat_id, message, files, settings, progress=None, **_):
        db.add_message(chat_id, "user", message)
        result = await execution.request_permission("internet", "Fetch documentation for this test run")
        if result["ok"]:
            for _ in range(100):
                if not execution.CURRENT.get().public_internet:
                    break
                await asyncio.sleep(.1)
        db.add_message(chat_id, "assistant", "Permission test finished.")
        return {"assistant": "Permission test finished.", "tool_log": []}

    with socket.socket() as listener, patch.object(main, "run_agent", simulated_run):
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(main.app, log_level="error"))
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
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(base, wait_until="networkidle")
                    await page.locator(f'[data-chat="{case.chat}"]').click()
                    await page.locator("#settingsButton").click()
                    await page.get_by_text("Execution settings", exact=True).click()
                    await expect(page.locator("#executionModeInput")).to_have_value("sandboxed")
                    await expect(page.locator("#executionNetworkInput")).to_have_value("approved-local")
                    await page.locator("#executionOriginsInput").fill("http://localhost:3000")
                    await page.locator("#executionCopyLimitInput").fill("12")
                    await page.locator("#saveSettings").click()
                    await expect(page.locator("#settingsDialog")).not_to_be_visible()
                    saved = config.load_settings()
                    assert saved.execution_allowed_local_origins == ["http://localhost:3000"]
                    assert saved.execution_copy_limit_gib == 12
                    await page.reload(wait_until="networkidle")
                    await page.locator(f'[data-chat="{case.chat}"]').click()
                    await page.locator("#messageInput").fill("Exercise permission approval")
                    await page.locator("#sendButton").click()
                    await expect(page.locator("#pendingNotice [data-approve-first-pending]")).to_be_visible()
                    await page.locator("#pendingNotice [data-review-pending]").click()
                    await expect(page.get_by_text("Fetch documentation for this test run", exact=True)).to_be_visible()
                    await page.locator("#pendingNotice [data-approve-first-pending]").click()
                    await expect(page.locator("#pendingNotice [data-revoke-execution]")).to_be_visible()
                    assert await page.evaluate("state.isGenerating")
                    await page.locator("#pendingNotice [data-revoke-execution]").click()
                    await expect(page.locator("#sendButton")).to_have_attribute("aria-label", "Send")
                    assert not execution.RUNS
                    await page.locator("#collapseSidebar").click()
                    await page.locator("#collapseInspector").click()
                    shots = ROOT.parent / ".test-runs/execution-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    for width in (1440, 800, 390):
                        await page.set_viewport_size({"width": width, "height": 1000})
                        await page.locator("#settingsButton").click()
                        await page.locator("#executionModeInput").evaluate("el => { el.closest('details').open = true; }")
                        await page.locator("#executionModeInput").scroll_into_view_if_needed()
                        await expect(page.locator("#executionModeInput")).to_be_visible()
                        await expect(page.locator("#executionOriginsInput")).to_have_value("http://localhost:3000")
                        await page.screenshot(path=str(shots / f"settings-{width}.png"))
                        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                        await page.keyboard.press("Escape")
                    assert not errors, errors
                    print("Passed: sandbox settings persistence, live permission approval/revocation, streaming UI continuity, 1440/800/390 layouts.")
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    case = SkillsCase()
    case.setUp()
    try:
        with patch("app.main.ModelClient.server_reachable", new=AsyncMock(return_value=True)), \
             patch("app.main.ModelClient.list_models", new=AsyncMock(return_value=[])), \
             patch("app.main.ModelClient.connection_info", new=AsyncMock(return_value={"ok": True, "model": "test", "context_limit": 100000})):
            asyncio.run(check(case))
    finally:
        case.doCleanups()
