"""Browser verification with an isolated database/settings; never edits user settings."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import socket
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def check(root: Path):
    from app import config
    config.DATA_DIR = root / "data"
    config.DEFAULT_WORKSPACE = root / "workspace"
    config.SETTINGS_PATH = config.DATA_DIR / "settings.json"
    config.ensure_app_dirs()
    from app import db
    from app.main import app
    import uvicorn
    from playwright.async_api import async_playwright

    config.save_settings(config.AppSettings(model_provider="openai", web_search_provider="builtin_duckduckgo"))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.05)
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1360, "height": 1000})
                    errors, alerts = [], []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    async def dialog(item):
                        alerts.append(item.message)
                        await item.dismiss()
                    page.on("dialog", dialog)
                    await page.route("**/api/models", lambda route: route.fulfill(json={"ok": True, "models": []}))
                    await page.route("**/api/model-server/connection", lambda route: route.fulfill(json={"ok": True, "provider": "openai", "model": "fixture"}))
                    await page.goto(f"http://127.0.0.1:{port}/")
                    await page.wait_for_load_state("networkidle")
                    await page.locator("#settingsButton").click()
                    await page.get_by_text("Godot and Blender paths", exact=True).click()
                    packs = page.get_by_label("Godot Storepacks folder")
                    assert await packs.get_attribute("placeholder") == str(config.DEFAULT_STOREPACKS)
                    await packs.fill(str(root / "My art packs"))
                    await page.get_by_label("Blender executable").fill(str(root / "My Blender" / "blender.exe"))
                    await page.locator("#stagedCompletionTokenLimitInput").fill("72000")
                    await page.locator("#stagedCompletionTokenLimitInput").press("Tab")
                    assert await page.locator("#stagedCompletionTokenLimitInput").input_value() == "71680"

                    # Include nonaligned upper bounds, decimal steps, zero and optional blanks.
                    values = {"openaiContextInput": ("2000000", "1999872"),
                              "openaiTimeoutInput": ("77", "90"),
                              "imageModelEdgeInput": ("1300", "1280"),
                              "pdfVisualDpiInput": ("220", "216"),
                              "contextRolloverThresholdInput": ("120", "95"),
                              "valyuSearchMaxPriceInput": ("0.016", "0.02"),
                              "valyuContentsMaxPriceInput": ("0.0056", "0.006"),
                              "maxToolRoundsInput": ("-4", "1")}
                    await page.locator("#webProviderInput").select_option("valyu")
                    for name, (value, expected) in values.items():
                        await page.locator(f"#{name}").evaluate("(el, value) => { el.value = value; el.dispatchEvent(new Event('change', {bubbles:true})); }", value)
                        assert await page.locator(f"#{name}").input_value() == expected, name
                        assert await page.locator(f"#{name}").evaluate("el => el.validity.valid"), name
                    await page.locator("#webProviderInput").select_option("local_mcp")
                    await page.locator("summary").filter(has_text="Web-search settings").click()
                    assert await page.locator("#localMcpFields").is_visible()
                    await page.locator("#localMcpScriptInput").fill(str(ROOT / "tests" / "fixtures" / "search_mcp.mjs"))
                    await page.locator("#testLocalMcp").click()
                    await page.wait_for_function("document.getElementById('localMcpStatus').textContent.startsWith('Connected.')")
                    # Setting a value without blur exercises Save's own normalization.
                    await page.locator("#stagedCompletionTokenLimitInput").evaluate("el => el.value = '72000'")
                    await page.locator("#saveSettings").click()
                    await page.locator("#settingsDialog").wait_for(state="hidden")
                    saved = config.load_settings()
                    assert saved.godot_storepacks_dir == str(root / "My art packs")
                    assert saved.blender_executable == str(root / "My Blender" / "blender.exe")
                    assert saved.staged_completion_token_limit == 71680
                    assert saved.openai_context_tokens == 1999872
                    assert saved.web_search_provider == "local_mcp"
                    assert saved.local_web_mcp_script.endswith("search_mcp.mjs")
                    await page.locator("#settingsButton").click()
                    await page.locator("#stagedCompletionTokenLimitInput").evaluate("el => el.value = '72000'")
                    await page.locator('#settingsDialog button[aria-label="Close"]').click()
                    await page.locator("#settingsDialog").wait_for(state="hidden")
                    assert config.load_settings().staged_completion_token_limit == 71680
                    await page.locator("#settingsButton").click()
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.locator("#localMcpFields").scroll_into_view_if_needed()
                    await page.screenshot(path=str(root / "settings-narrow.png"))
                    overflow = await page.locator("#settingsDialog").evaluate("el => ({width:el.clientWidth,scroll:el.scrollWidth,items:[...el.querySelectorAll('*')].filter(x=>x.getBoundingClientRect().right > el.getBoundingClientRect().right + 1).map(x=>({id:x.id,tag:x.tagName,width:x.getBoundingClientRect().width})).slice(0,15)})")
                    assert overflow['scroll'] <= overflow['width'] + 1, overflow
                    assert not errors, errors
                    assert not alerts, alerts
                    print(json.dumps({"browser": "passed", "numeric_cases": len(values) + 1, "mcp_connection": "passed", "close_without_save": "passed"}))
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="local-agent-settings-") as directory:
        asyncio.run(check(Path(directory)))
