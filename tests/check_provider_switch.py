"""Opt-in local verification: isolated app data, Edge UI, and a live compatible server.

Run from the app directory: python -B tests/check_provider_switch.py [--live]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


async def check(output: Path, live: bool) -> None:
    # Import the app only after redirecting its settings, database, and workspace.
    from app import config
    config.DATA_DIR = output / "data"
    config.DEFAULT_WORKSPACE = output / "workspace"
    config.SETTINGS_PATH = config.DATA_DIR / "settings.json"
    config.ensure_app_dirs()
    from app import db
    from app.agent_loop import run_agent
    from app.main import app
    from app.lmstudio_client import ModelClient
    import uvicorn
    from PIL import Image, ImageDraw
    from playwright.async_api import async_playwright

    initial = config.AppSettings(lmstudio_base_url="http://127.0.0.1:1/v1", model="keep-lm-model",
                                 lmstudio_api_key="test-lm-token", model_context_tokens=262144,
                                 confirm_writes=False, active_mode="build", allow_image_tools=False,
                                 max_tool_rounds=12, agent_completion_token_limit=4096,
                                 staged_completion_token_limit=8192)
    config.save_settings(initial)
    db.init_db()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.05)
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    errors, alerts = [], []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    async def dialog(item):
                        alerts.append(item.message)
                        await item.dismiss()
                    page.on("dialog", dialog)
                    await page.route("**/api/models", lambda route: route.fulfill(json={"ok": True, "models": [{"id": "keep-lm-model"}]}))
                    await page.goto(f"http://127.0.0.1:{port}/")
                    await page.wait_for_load_state("networkidle")
                    await page.locator("#settingsButton").click()
                    await page.locator("#modelProviderOpenai").check()
                    assert not await page.locator("#lmstudioConnectionFields").is_visible()
                    assert await page.locator("#openaiConnectionFields").is_visible()
                    assert "DuckDuckGo" in await page.locator("#effectiveWebProvider").text_content()
                    await page.screenshot(path=str(output / "settings-desktop.png"))
                    await page.locator("#saveSettings").click()
                    await page.locator("#settingsDialog").wait_for(state="hidden")
                    await page.wait_for_function("state.serverConnection?.model", timeout=15000)
                    assert not await page.locator("#modelInput").is_visible()
                    assert "OpenAI-compatible" in await page.locator("#genericModelStatus").text_content()
                    assert config.load_settings().lmstudio_api_key == "test-lm-token"
                    assert config.load_settings().model == "keep-lm-model"

                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.reload()
                    await page.wait_for_load_state("networkidle")
                    await page.locator("#settingsButton").click()
                    await page.locator("#modelProviderOpenai").wait_for(state="visible")
                    assert await page.locator("#openaiBaseUrlInput").input_value() == "http://127.0.0.1:8080/v1"
                    await page.screenshot(path=str(output / "settings-narrow.png"))
                    bounds = await page.locator(".provider-switch").bounding_box()
                    assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= 391
                    await page.locator("#modelProviderLmstudio").check()
                    assert await page.locator("#settingsModelSelect").input_value() == "keep-lm-model"
                    assert await page.locator("#modelContextTokensInput").input_value() == "262144"
                    await page.locator("#saveSettings").click()
                    await page.locator("#settingsDialog").wait_for(state="hidden")
                    await page.wait_for_function("state.settings.model_provider === 'lmstudio'")
                    await page.locator("#modelInput").wait_for(state="visible")
                    assert not errors, errors
                    assert not alerts, alerts
                    print(json.dumps({"ui": "passed", "screenshots": [str(output / "settings-desktop.png"), str(output / "settings-narrow.png")]}), flush=True)
                finally:
                    await browser.close()

            if live:
                settings = initial.model_copy(update={"model_provider": "openai"})
                config.save_settings(settings)
                client = ModelClient(settings)
                print(json.dumps({"connection": await client.connection_info()}), flush=True)
                streamed = await client.chat_completion([{"role": "user", "content": "Reply with STREAM_OK."}],
                                                        progress=quiet, max_completion_tokens=512)
                print(json.dumps({"streaming": streamed["choices"][0]["finish_reason"], "content": streamed["choices"][0]["message"].get("content")}), flush=True)
                workspace = config.DEFAULT_WORKSPACE
                (workspace / "instructions.txt").write_text("Verification token: STRATA_COMPAT_OK\n", encoding="utf-8")
                picture = Image.new("RGB", (256, 128), "red")
                ImageDraw.Draw(picture).rectangle((128, 0, 255, 127), fill="blue")
                picture.save(workspace / "colors.png")
                chat = db.create_chat("Provider verification")
                events = []
                async def progress(event):
                    if event.get("type") in {"usage", "status"}:
                        events.append(event)
                        print(json.dumps({"progress": event}), flush=True)
                prompt = (
                    "This is a small integration check in a disposable workspace. Do exactly these steps: "
                    "1. Read instructions.txt and inspect colors.png with read_file. "
                    "2. Create result.txt containing the verification token and the two image colors. "
                    "3. Use apply_patch or replace_in_file to append a line PATCH_OK to result.txt after writing it. "
                    "4. Create check.html using start_file_write and the staged content instructions. "
                    "It only needs a complete HTML document with title Provider Check and a heading STAGED_OK. "
                    "5. Read both outputs to verify them, then give a short result. Do not create extra files or ask questions."
                )
                try:
                    result = await asyncio.wait_for(run_agent(chat["id"], prompt, [], settings, progress), timeout=180)
                    (output / "live-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
                    print(json.dumps({"live_tools": [{"tool": item.get("tool"), "ok": item.get("result", {}).get("ok")} for item in result.get("tool_log", [])],
                                      "files": {name: (workspace / name).read_text(encoding="utf-8") if (workspace / name).exists() else None for name in ("result.txt", "check.html")},
                                      "assistant": result.get("assistant")}), flush=True)
                except Exception as exc:
                    print(json.dumps({"live_error": str(exc), "type": type(exc).__name__}), flush=True)
                    raise
        finally:
            server.should_exit = True
            await task


async def quiet(event):
    pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Also run a bounded task against the server on port 8080.")
    args = parser.parse_args()
    runs = ROOT.parent / ".test-runs"
    runs.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="provider-switch-", dir=runs))
    print(f"Isolated verification directory: {output}", flush=True)
    asyncio.run(check(output, args.live))
