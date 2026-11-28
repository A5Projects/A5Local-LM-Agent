"""Exercise prompt-area resizing against isolated app data, without model calls."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    from app import db
    from app.main import app
    import uvicorn
    from playwright.async_api import async_playwright, expect

    db.add_message(case.chat, "user", "Layout test: keep the conversation readable while editing a longer prompt.\n\nThe prompt area should collapse without losing text and restore its expanded height.")
    db.add_message(case.chat, "assistant", "The conversation remains visible above the resizable prompt area.")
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
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.goto(base + "/?collapsed=1&hideRight=1", wait_until="networkidle")
                    handle = page.locator("#composerResizer")
                    composer = page.locator("#composer")
                    prompt = page.locator("#messageInput")
                    toggle = page.locator("#composerToggle")
                    async def check_compact_layout():
                        frame = await composer.bounding_box()
                        text_box = await prompt.bounding_box()
                        assert abs(text_box["x"] - frame["x"] - 10) < 2
                        assert abs(text_box["y"] - frame["y"] - 10) < 2
                        assert abs(text_box["width"] - frame["width"] + 20) < 2
                        buttons = [await page.locator("#" + name).bounding_box() for name in
                                   ("attachContextButton", "skillPickerButton", "suggestContext", "composerToggle", "sendButton")]
                        for button in buttons:
                            assert abs(button["y"] - text_box["y"] - text_box["height"] - 6) < 2
                            assert button["width"] == button["height"] == 34
                            assert button["y"] + button["height"] <= frame["y"] + frame["height"]
                        assert buttons[0]["x"] == text_box["x"]
                        assert abs(buttons[-1]["x"] + 34 - text_box["x"] - text_box["width"]) < 2
                        assert not await page.locator("#contextBar").is_visible()
                        assert await page.locator("#messages").evaluate("el => getComputedStyle(el).paddingLeft") == "8px"
                        assert await page.locator(".topbar").evaluate("el => getComputedStyle(el).paddingTop") == "6px"

                    await check_compact_layout()
                    original = await composer.bounding_box()
                    bounds = await handle.bounding_box()
                    x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + 4
                    await page.mouse.move(x, y)
                    await page.mouse.down()
                    await page.mouse.move(x, y - 280, steps=12)
                    await page.mouse.up()
                    expanded = await composer.bounding_box()
                    assert expanded["height"] > original["height"] + 260, (original, expanded)
                    assert (await prompt.bounding_box())["height"] > 300
                    assert await page.locator("body.resizing-composer").count() == 0
                    saved = await page.evaluate("localStorage.getItem('localAgent.composerHeight')")
                    await page.reload(wait_until="networkidle")
                    assert abs((await composer.bounding_box())["height"] - float(saved)) < 2
                    await toggle.click()
                    await expect(toggle).to_have_attribute("aria-expanded", "false")
                    assert (await composer.bounding_box())["height"] <= 101
                    await check_compact_layout()
                    assert await page.evaluate("localStorage.getItem('localAgent.composerHeight')") == saved
                    await page.reload(wait_until="networkidle")
                    await expect(toggle).to_have_attribute("aria-expanded", "false")
                    assert (await composer.bounding_box())["height"] <= 101
                    await toggle.click()
                    await expect(toggle).to_have_attribute("aria-expanded", "true")
                    assert abs((await composer.bounding_box())["height"] - float(saved)) < 2
                    await prompt.fill("\n".join(f"Prompt instruction {i}: preserve this text while resizing." for i in range(100)))
                    text = await prompt.input_value()
                    await toggle.click()
                    assert await prompt.input_value() == text
                    await toggle.click()
                    assert await prompt.input_value() == text
                    await handle.focus()
                    before = (await composer.bounding_box())["height"]
                    await handle.press("ArrowUp")
                    assert (await composer.bounding_box())["height"] >= before + 15
                    await handle.press("End")
                    assert (await page.locator("#messages").bounding_box())["height"] >= 119
                    await expect(page.locator("#sendButton")).to_be_in_viewport()
                    await check_compact_layout()
                    assert await prompt.evaluate("el => el.scrollHeight > el.clientHeight")
                    await prompt.evaluate("el => { el.scrollTop = 0; }")
                    shots = ROOT.parent / ".test-runs/composer-resize-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shots / "desktop.png"))
                    await toggle.click()
                    await page.screenshot(path=str(shots / "desktop-collapsed.png"))
                    await page.set_viewport_size({"width": 390, "height": 650})
                    await check_compact_layout()
                    await page.screenshot(path=str(shots / "narrow-collapsed.png"))
                    await toggle.click()
                    await expect(page.locator("#sendButton")).to_be_in_viewport()
                    await expect(handle).to_be_in_viewport()
                    await page.wait_for_function("document.querySelector('#composer').getBoundingClientRect().bottom <= innerHeight + 1")
                    await check_compact_layout()
                    await page.screenshot(path=str(shots / "narrow.png"))
                    await handle.focus()
                    await handle.press("Home")
                    assert (await composer.bounding_box())["height"] <= 133
                    await check_compact_layout()
                    await handle.press("ArrowUp")
                    assert (await composer.bounding_box())["height"] >= 147
                    await handle.dblclick()
                    assert await page.evaluate("localStorage.getItem('localAgent.composerHeight')") is None
                    assert await prompt.input_value() == text
                    await check_compact_layout()
                    # Resizing while collapsed expands again and updates the saved size.
                    await toggle.click()
                    await handle.focus()
                    await handle.press("ArrowUp")
                    await expect(toggle).to_have_attribute("aria-expanded", "true")
                    await check_compact_layout()
                    # Moving controls must not break their existing handlers.
                    await prompt.fill("")
                    await page.locator("#suggestContext").click()
                    await expect(page.locator("#contextSuggestions")).to_contain_text("Type a prompt first")
                    async with page.expect_file_chooser():
                        await page.locator("#attachContextButton").click()
                    assert not errors, errors
                    print("Passed: collapse/restore and reload persistence, draft retention, compact margins, control handlers, drag, keyboard, reset, desktop/narrow; no model calls.")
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
