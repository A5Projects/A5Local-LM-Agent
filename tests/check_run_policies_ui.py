"""Isolated favorites/settings/continuation UI checks, with no model traffic."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    from app import config, db, main
    import uvicorn
    from playwright.async_api import async_playwright, expect

    db.rename_chat(case.chat, "Favorite candidate")
    newer = db.create_chat("Newer conversation", case.ws["id"])
    prompt = db.add_message(case.chat, "user", "Original project request")
    paused = db.add_message(case.chat, "assistant", "Run paused. Drafts retained.", {
        "run_checkpoint": {"resumable": True, "prompt_id": prompt["id"], "reason": "Round limit"}})
    with socket.socket() as listener:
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
                    page = await browser.new_page(viewport={"width": 1440, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(base, wait_until="networkidle")
                    chat = page.locator(f'[data-chat="{case.chat}"]')
                    await chat.click(button="right")
                    await page.get_by_role("menuitem", name="Add to favorites", exact=True).click()
                    await expect(page.locator("#chatList [data-chat]").first).to_have_attribute("data-chat", case.chat)
                    await expect(chat.locator(".chat-favorite")).to_be_visible()
                    assert db.get_chat(case.chat)["favorite"]
                    await page.reload(wait_until="networkidle")
                    await expect(chat.locator(".chat-favorite")).to_be_visible()
                    await chat.click(button="right")
                    await page.get_by_role("menuitem", name="Remove from favorites", exact=True).click()
                    await expect(chat.locator(".chat-favorite")).to_have_count(0)
                    await chat.click(button="right")
                    await page.get_by_role("menuitem", name="Add to favorites", exact=True).click()
                    await chat.click()

                    await page.locator("#settingsButton").click()
                    await expect(page.locator("#allowDeleteAgentCreatedInput")).to_be_checked()
                    await expect(page.locator("#allowDeleteInput")).not_to_be_checked()
                    await expect(page.locator("#autoExtendToolRoundsInput")).to_be_checked()
                    await page.locator("#maxToolRoundsInput").fill("200")
                    await page.locator("#toolRoundHardLimitInput").fill("650")
                    await page.locator("#autoExtendToolRoundsInput").uncheck()
                    await page.locator("#allowDeleteAgentCreatedInput").uncheck()
                    await page.locator("#saveSettings").click()
                    await expect(page.locator("#settingsDialog")).not_to_be_visible()
                    saved = config.load_settings()
                    assert saved.max_tool_rounds == 200 and saved.tool_round_hard_limit == 650
                    assert not saved.auto_extend_tool_rounds and not saved.allow_delete_agent_created
                    await page.reload(wait_until="networkidle")
                    await chat.click()
                    await page.locator("#messageInput").fill("Keep my unsent draft")
                    await page.evaluate("state.contextFiles = ['keep.png']; renderContext()")
                    sends = []
                    async def capture(route):
                        sends.append(route.request.post_data_json)
                        await route.fulfill(content_type="text/event-stream", body='data: {"type":"final","result":{"assistant":"Continued","tool_log":[]}}\n\n')
                    await page.route("**/send-stream", capture)
                    await page.locator('[data-message-action="continue"]').click()
                    await expect(page.locator("#sendButton")).to_have_attribute("aria-label", "Send")
                    await expect(page.locator("#messageInput")).to_have_value("Keep my unsent draft")
                    assert sends[0]["continue_message_id"] == paused["id"]
                    assert sends[0]["existing_message_id"] is None and sends[0]["context_files"] == []
                    assert sends[0]["message"] != "Original project request"
                    assert await page.evaluate("state.contextFiles") == ["keep.png"]
                    shots = ROOT.parent / ".test-runs/run-policies-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shots / "desktop.png"))
                    await page.locator("#collapseSidebar").click()
                    await page.locator("#collapseInspector").click()
                    for width in [800, 390]:
                        await page.set_viewport_size({"width": width, "height": 850})
                        await page.locator("#settingsButton").click()
                        await page.locator("#maxToolRoundsInput").scroll_into_view_if_needed()
                        await expect(page.locator("#maxToolRoundsInput")).to_have_value("200")
                        await expect(page.locator("#autoExtendToolRoundsInput")).not_to_be_checked()
                        await page.screenshot(path=str(shots / f"settings-{width}.png"))
                        await page.keyboard.press("Escape")
                        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                    assert not errors, errors
                    print("Passed: favorite context menu/order/reload, independent delete controls, budget settings persistence, continuation metadata/draft preservation, desktop/800/390 layouts.")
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
