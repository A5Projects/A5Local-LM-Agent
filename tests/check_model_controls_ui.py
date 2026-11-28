"""Isolated composer/model-control checks; never unload the user's real model."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase
from app.model_lifecycle import ModelLifecycle


async def check(case):
    from app import config, db, main
    from app.agent_loop import consume_context_rollover_request
    from app.lmstudio_client import ModelClient
    import uvicorn
    from playwright.async_api import async_playwright, expect

    config.update_settings({"model": "test-model"})
    db.add_message(case.chat, "user", "A previous prompt")
    db.add_message(case.chat, "assistant", "A previous response")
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
                    errors, requests = [], []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("request", lambda request: requests.append(request.url))
                    await page.goto(base + "/?collapsed=1&hideRight=1", wait_until="networkidle")
                    auto = page.locator("#autoEjectModel")
                    eject = page.locator("#ejectModel")
                    prompt = page.locator("#messageInput")
                    status = page.locator("#composerCommandStatus")
                    video = page.locator(".top-tool-toggles").get_by_role("checkbox", name="Video", exact=True)
                    await expect(video).to_be_enabled()
                    async with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/settings")) as saving:
                        await video.check()
                    assert (await saving.value).post_data_json == {"allow_video_tools": True}
                    await expect(page.locator("#allowVideoInput")).to_be_checked()
                    await page.reload(wait_until="networkidle")
                    await expect(video).to_be_checked()
                    await page.locator("#settingsButton").click()
                    await expect(page.locator("#allowBlenderInput")).not_to_be_checked()
                    await page.locator("#allowBlenderInput").check()
                    await page.get_by_text("Narration voices", exact=True).click()
                    await expect(page.locator("#scyllaVoiceInput")).to_have_value("felix")
                    await expect(page.locator("#scyllaQualityInput")).to_have_value("detailed")
                    await page.locator("#scyllaQualityInput").select_option("standard")
                    await page.locator("#scyllaVoiceInput").select_option("gwen")
                    await page.locator("#scyllaPaceInput").fill("0")
                    await page.locator("#allowVideoInput").uncheck()
                    await page.locator("#allowExecutionInput").uncheck()
                    await page.locator("#saveSettings").click()
                    await expect(page.locator("#settingsDialog")).not_to_be_visible()
                    saved = config.load_settings()
                    assert saved.allow_blender_tools
                    assert (saved.scylla_voice, saved.scylla_quality, saved.scylla_pace) == ("gwen", "standard", 0)
                    await expect(video).not_to_be_checked()
                    await expect(video).to_be_disabled()
                    assert "Enable execution tools" in await video.locator("..").get_attribute("title")
                    await expect(eject).to_be_enabled()
                    await expect(auto).not_to_be_checked()
                    await auto.check()
                    await expect(auto).to_be_enabled()
                    assert config.load_settings().auto_eject_model_after_run
                    await page.reload(wait_until="networkidle")
                    await expect(auto).to_be_checked()

                    with patch.object(ModelClient, "eject_model", new=AsyncMock(return_value={"ok": True, "unloaded_instance_ids": ["test-model:1"]})) as unload:
                        await eject.click()
                        await expect(page.locator("#serverState")).to_have_text("LM model ejected")
                        unload.assert_awaited_once_with("test-model")
                    assert config.load_settings().model == "test-model"
                    await expect(page.locator("#modelInput")).to_have_value("test-model")

                    await prompt.fill("/com")
                    await expect(page.locator('[data-pick-skill="__compact__"]')).to_be_visible()
                    await prompt.press("Tab")
                    await expect(prompt).to_have_value("/compact")
                    await prompt.press("Enter")
                    await expect(status).to_contain_text("before the next prompt")
                    await expect(prompt).to_have_value("")
                    assert consume_context_rollover_request(case.chat)
                    assert len(db.list_messages(case.chat)) == 2

                    await page.evaluate("state.contextFiles = ['retained.png']; renderContext(); setGenerating(true)")
                    await expect(eject).to_be_disabled()
                    await prompt.fill("/compact")
                    await prompt.press("Control+Enter")
                    await expect(prompt).to_have_value("")
                    assert consume_context_rollover_request(case.chat)
                    assert await page.evaluate("state.queuedPrompt") is None
                    assert await page.evaluate("state.contextFiles") == ["retained.png"]
                    # Send while running must dispatch the command, not stop the run.
                    await prompt.fill("/compact")
                    await page.locator("#sendButton").click()
                    await expect(prompt).to_have_value("")
                    assert consume_context_rollover_request(case.chat)
                    await page.evaluate("setGenerating(false); state.contextFiles = []; renderContext()")
                    assert not any("/send-stream" in url or url.endswith("/stop") for url in requests)

                    # An unavailable endpoint leaves the typed command intact.
                    await page.route("**/compact-context", lambda route: route.fulfill(status=503, json={"detail": "Test offline"}))
                    await prompt.fill("/compact")
                    await prompt.press("Enter")
                    await expect(status).to_contain_text("Compaction failed: Test offline")
                    await expect(prompt).to_have_value("/compact")
                    await page.unroute("**/compact-context")
                    await prompt.press("Enter")
                    await expect(prompt).to_have_value("")

                    shots = ROOT.parent / ".test-runs/model-controls-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shots / "desktop.png"))
                    for width in [800, 390, 320]:
                        await page.set_viewport_size({"width": width, "height": 800})
                        for selector in ["#ejectModel", "#autoEjectModel", "#refreshModels", "#modelInput", "#sendButton"]:
                            await expect(page.locator(selector)).to_be_in_viewport()
                        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
                        assert await page.locator(".top-tool-toggles").evaluate("e => e.scrollWidth <= e.clientWidth")
                        await expect(video).to_be_in_viewport()
                        a, b = await page.locator("#modelInput").bounding_box(), await page.locator(".model-controls").bounding_box()
                        assert a["x"] + a["width"] <= b["x"] or a["y"] + a["height"] <= b["y"], (a, b)
                        await page.screenshot(path=str(shots / f"narrow-{width}.png"))
                    response = await page.request.post(base + "/api/settings", data={"model_provider": "openai"})
                    assert response.ok
                    await page.reload(wait_until="networkidle")
                    await expect(eject).to_be_visible()
                    await expect(auto).to_be_visible()
                    await expect(eject).to_be_disabled()
                    await expect(auto).to_be_disabled()
                    await expect(auto).to_be_checked()
                    await page.screenshot(path=str(shots / "generic.png"))
                    assert (await page.request.post(base + "/api/models/eject", headers={"X-Local-Agent-Control": "1"}, data={})).status == 409
                    await page.request.post(base + "/api/settings", data={"model_provider": "lmstudio"})
                    await page.reload(wait_until="networkidle")
                    await expect(eject).to_be_enabled()
                    await expect(auto).to_be_checked()
                    await prompt.fill("/compact")
                    await prompt.press("Enter")
                    await expect(status).to_contain_text("Compaction queued")
                    other = db.create_chat("Other chat", case.ws["id"])
                    await page.evaluate("id => openChat(id)", other["id"])
                    await expect(status).to_be_empty()
                    assert not errors, errors
                    print("Passed: /compact idle/running/failed requests, no transcript entries or lost attachments, eject, Auto persistence, inactive generic controls, desktop/800/390/320px layouts; no real model calls.")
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
                patch("app.main.ModelClient.connection_info", new=AsyncMock(return_value={"ok": True, "model": "generic-test", "context_limit": 100000})), \
                patch("app.main.model_lifecycle", ModelLifecycle()):
            asyncio.run(check(case))
    finally:
        case.doCleanups()
