"""Isolated Edge verification; optional real CDN and read-only project checks.

python -B tests/check_workspace_preview.py [--live-assets] [--project PATH]
The in-process server is required to redirect app data/settings before startup.
No model calls, production settings changes, or project edits.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CDN = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"


async def check(output: Path, live_assets: bool, project: Path | None):
    from app import config
    config.DATA_DIR = output / "data"
    config.DEFAULT_WORKSPACE = output / "workspace"
    config.SETTINGS_PATH = config.DATA_DIR / "settings.json"
    config.ensure_app_dirs()
    from app import db
    db.DB_PATH = config.DATA_DIR / "agent.db"
    from app.main import app
    from app.browser_agent import browser_manager
    from app.tools.workspace_tools import WorkspaceToolkit
    import uvicorn
    from playwright.async_api import async_playwright

    config.save_settings(config.AppSettings(
        model_provider="openai", browser_network_policy="local-assets", preview_network_policy="local-assets",
        allow_browser_tools=True, allow_execution_tools=True,
    ))
    fixture = config.DEFAULT_WORKSPACE / "nested space #" / "demo"
    (fixture / "js").mkdir(parents=True)
    for i in range(11):
        (fixture / "js" / f"part-{i}.js").write_text("window.parts=(window.parts||0)+1;", encoding="utf-8")
    (fixture / "js" / "dep.mjs").write_text("export const answer = 42;", encoding="utf-8")
    (fixture / "js" / "main.mjs").write_text("""
import {answer} from './dep.mjs';
const data = await (await fetch(new URL('../data.json', import.meta.url))).json();
document.querySelector('#result').textContent = `${window.parts} scripts / module ${answer} / ${data.status}`;
""", encoding="utf-8")
    (fixture / "data.json").write_text('{"status":"data ready"}', encoding="utf-8")
    (fixture / "style.css").write_text("body { background: #123456; color: white; padding: 20px; }", encoding="utf-8")
    scripts = "".join(f'<script src="js/part-{i}.js"></script>' for i in range(11))
    (fixture / "index.html").write_text(f"""<!doctype html><html><head><title>Preview fixture</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="style.css"></head><body>
<h1>Workspace preview verification</h1><p id="result">pending</p><p id="cdn">pending</p>
{scripts}<script type="module" src="js/main.mjs"></script>
<script src="{CDN}" onload="document.querySelector('#cdn').textContent='three '+THREE.REVISION" onerror="document.querySelector('#cdn').textContent='blocked'"></script>
</body></html>""", encoding="utf-8")
    (fixture / "missing.html").write_text('<link rel="icon" href="data:,"><h1>Missing asset</h1><script src="absent.js"></script>', encoding="utf-8")
    rel = fixture.relative_to(config.DEFAULT_WORKSPACE).as_posix() + "/index.html"

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        os.environ["PORT"] = str(port)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=5))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.05)
            base = f"http://127.0.0.1:{port}"
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1500, "height": 1000})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    await page.route("**/api/models", lambda route: route.fulfill(json={"ok": True, "models": []}))
                    await page.route("**/api/server/connection", lambda route: route.fulfill(json={"ok": True, "provider": "openai", "model": "fixture"}))
                    if not live_assets:
                        await page.context.route(CDN, lambda route: route.fulfill(body="window.THREE={REVISION:'128'}", content_type="text/javascript"))
                    await page.goto(base + "/?preview=" + quote(rel, safe=""))
                    await page.wait_for_load_state("networkidle")
                    frame = page.frame_locator(".html-preview-frame")
                    await frame.locator("#result").filter(has_text="11 scripts / module 42 / data ready").wait_for()
                    await frame.locator("#cdn").filter(has_text="three 128").wait_for()
                    assert await frame.locator("body").evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(18, 52, 86)"
                    # Keep the parent DOM/API/storage inaccessible from the iframe.
                    assert await frame.locator("body").evaluate("""async () => {
                      try { parent.document.title; return false; } catch {}
                      localStorage.setItem('preview-test', 'works');
                      if (localStorage.getItem('preview-test') !== 'works') return false;
                      try { await fetch('/api/settings'); return false; } catch {}
                      return true;
                    }""")
                    await page.screenshot(path=str(output / "preview-desktop.png"))
                    await page.locator("[data-preview-network]").select_option("local-only")
                    await frame.locator("#cdn").filter(has_text="blocked").wait_for()
                    await frame.locator("#result").filter(has_text="11 scripts").wait_for()
                    assert config.load_settings().browser_network_policy == "local-assets"
                    assert config.load_settings().preview_network_policy == "local-only"
                    await page.locator("[data-preview-network]").select_option("local-assets")
                    await frame.locator("#cdn").filter(has_text="three 128").wait_for()
                    await page.locator('[data-html-preview-mode="safe"]').click()
                    await frame.locator("#result").filter(has_text="pending").wait_for()
                    await page.locator('[data-html-preview-mode="interactive"]').click()
                    await frame.locator("#result").filter(has_text="11 scripts").wait_for()
                    await page.locator("[data-preview-settings]").click()
                    await page.locator("#browserAllowedAssetHostsInput").wait_for(state="visible")
                    assert await page.locator("#previewNetworkPolicyInput").input_value() == "local-assets"
                    await page.locator('#settingsDialog button[aria-label="Close"]').click()
                    async with page.expect_popup() as popup_info:
                        await page.get_by_role("link", name="Open full tab").click()
                    popup = await popup_info.value
                    await popup.locator("#result").filter(has_text="11 scripts").wait_for()
                    assert await popup.evaluate("localStorage.getItem('preview-test') === 'works'")
                    await popup.close()
                    await page.set_viewport_size({"width": 900, "height": 900})
                    await page.screenshot(path=str(output / "preview-narrow.png"))
                    assert await page.locator(".html-preview-toolbar").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
                    assert not errors, errors
                    print(json.dumps({"ui": "passed", "local_scripts": 11, "modules_fetch_css": "passed", "sandbox": "passed", "three_js": "live CDN" if live_assets else "mocked CDN", "screenshots": str(output)}), flush=True)

                    # Exercise the actual tool implementations with no model.
                    settings = db.workspace_settings()
                    toolkit = WorkspaceToolkit(settings)
                    # Local-only fixture has no CDN, so this test stays deterministic.
                    local = fixture / "local.html"
                    local.write_text('<link rel="icon" href="data:,"><h1>Local</h1>' + scripts + '<p id="count"></p><script>document.querySelector("#count").textContent=parts</script>', encoding="utf-8")
                    local_rel = local.relative_to(config.DEFAULT_WORKSPACE).as_posix()
                    checked = await toolkit.check_html_file({"path": local_rel})
                    assert checked["ok"] and checked["diagnostics_passed"], checked
                    assert not checked["http_errors"] and not checked["failed_requests"], checked
                    missing = await toolkit.check_html_file({"path": local_rel.replace("local.html", "missing.html")})
                    assert not missing["ok"] and not missing["diagnostics_passed"], missing
                    assert any(item["status"] == 404 for item in missing["http_errors"]), missing
                    chat = db.create_chat("Preview tool verification")
                    opened = await toolkit.execute("browser_open_workspace_file", {"path": local_rel}, chat_id=chat["id"])
                    assert opened["ok"] and not opened["page_errors"] and not opened["failed_requests"], opened
                    assert "11" in opened["visible_text"], opened
                    await browser_manager.close(chat["id"])
                    print(json.dumps({"check_html_file": "passed", "browser_open_workspace_file": "passed", "missing_asset_diagnostic": "passed"}), flush=True)

                    if project:
                        # Register an existing directory only in this disposable DB.
                        db.create_workspace(str(project.parent))
                        config.update_settings({"preview_network_policy": "local-assets"})
                        await page.set_viewport_size({"width": 1600, "height": 1100})
                        await page.goto(base + "/?preview=" + quote(project.name))
                        await page.wait_for_load_state("networkidle")
                        real = page.frame_locator(".html-preview-frame")
                        await real.locator("#boot.gone").wait_for(state="attached", timeout=45000)
                        info = await real.locator("body").evaluate("() => ({three:THREE.REVISION,source:AM.deps.loadedFrom,contextLost:AM.view.renderer.getContext().isContextLost(),drawCalls:AM.view.renderer.info.render.calls})")
                        assert info["three"] == "128" and not info["contextLost"] and info["drawCalls"] > 0, info
                        await page.screenshot(path=str(output / "ambermoon-preview.png"))
                        print(json.dumps({"project_preview": "passed", **info}), flush=True)
                finally:
                    await asyncio.wait_for(browser.close(), timeout=15)
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-assets", action="store_true")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.project and not args.live_assets:
        parser.error("--project requires --live-assets")
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        asyncio.run(check(args.output.resolve(), args.live_assets, args.project.resolve() if args.project else None))
    else:
        with tempfile.TemporaryDirectory(prefix="local-agent-preview-") as directory:
            asyncio.run(check(Path(directory), args.live_assets, args.project.resolve() if args.project else None))
