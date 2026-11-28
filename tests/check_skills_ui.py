"""Real browser checks against isolated app data; no model generation or user-library edits."""
from __future__ import annotations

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
    from app import config, skills
    from app.main import app
    from playwright.async_api import async_playwright, expect
    import uvicorn

    folder = case.make_skill("code-review", body="Review the code. Reference: references/checklist.md", extra="argument-hint: '[file]'\n")
    case.make_skill("manual-check", extra="disable-model-invocation: true\n")
    case.make_skill("background-check", extra="user-invocable: false\n")
    case.make_skill("fork-check", extra="context: fork\n")
    imported = case.make_skill("import-example", parent=case.root / "imports")
    package = case.archive([("archive-example/SKILL.md", "---\nname: archive-example\ndescription: Archive fixture\n---\nInspect the input.")])
    archive = case.root / "fixture.skill"
    archive.write_bytes(package)
    screenshots = ROOT.parent / ".test-runs" / "skills-ui"
    screenshots.mkdir(parents=True, exist_ok=True)
    case.settings.model_provider = "openai"
    config.save_settings(case.settings)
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
                await asyncio.sleep(.05)
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("dialog", lambda d: d.accept())
                    await page.route("**/api/models", lambda r: r.fulfill(json={"ok": True, "models": []}))
                    await page.route("**/api/model-server/connection", lambda r: r.fulfill(json={"ok": True, "provider": "openai", "model": "fixture"}))
                    await page.goto(f"http://127.0.0.1:{port}/?tab=skills")
                    await page.wait_for_load_state("networkidle")
                    await expect(page.locator("#skillList .skill-row")).to_have_count(4)
                    await page.locator('[data-skill-detail]').filter(has_text="code-review").click()
                    await expect(page.locator("#skillUse")).to_be_disabled()
                    await page.locator(".skill-sources summary").click()
                    source_id = skills.path_id(folder.parent)
                    await page.locator(f'[data-source="{source_id}"]').check()
                    await expect(page.locator("#skillStatus")).to_contain_text("3 available")
                    await page.locator('[data-skill-detail]').filter(has_text="code-review").click()
                    await page.locator("#skillArguments").fill("app.py")
                    await page.locator("#skillUse").click()
                    await expect(page.locator("#activeSkillsBar")).to_contain_text("/code-review")
                    assert skills.active_skills(case.chat)[0]["arguments"] == "app.py"
                    await page.reload(wait_until="networkidle")
                    await expect(page.locator("#activeSkillsBar")).to_contain_text("/code-review")
                    await page.locator('[data-skill-remove]').click()
                    await expect(page.locator("#activeSkillsBar")).to_be_empty()
                    await page.locator("#messageInput").fill("/code")
                    await expect(page.locator("#skillsPicker [role=option]")).to_have_count(1)
                    await page.locator("#messageInput").press("Enter")
                    await expect(page.locator("#messageInput")).to_have_value("/code-review ")
                    await page.locator("#messageInput").fill("")
                    await page.locator("#skillPickerButton").click()
                    await expect(page.locator("#skillsPicker [role=option]")).to_have_count(2)
                    await page.locator("#messageInput").press("Escape")
                    await page.locator('[data-skill-detail]').filter(has_text="fork-check").click()
                    await expect(page.locator("#skillUse")).to_be_disabled()
                    await expect(page.locator("#skillDetail")).to_contain_text("forked")
                    await page.locator('[data-skill-detail]').filter(has_text="code-review").click()
                    await page.locator("#skillDetail summary").click()
                    assert await page.locator(".composer").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                    assert await page.locator("#sendButton").evaluate("e => e.getBoundingClientRect().right <= document.querySelector('.main').getBoundingClientRect().right")
                    await page.screenshot(path=str(screenshots / "skills-wide.png"))

                    await page.locator("#skillImport").click()
                    await page.locator("#skillImportLocation").fill(str(imported))
                    await page.locator("#skillImportPreview").click()
                    await expect(page.locator("#skillImportCandidates [data-import-key]")).to_have_count(1)
                    await page.locator("#skillImportInstall").click()
                    await expect(page.locator("#skillImportDialog")).not_to_be_visible()
                    assert (case.home / ".agents/skills/import-example/SKILL.md").is_file()
                    await page.locator('[data-skill-detail]').filter(has_text="import-example").click()
                    await page.locator('[data-skill-uninstall]').click()
                    await expect(page.locator("#skillList .skill-row")).to_have_count(4)
                    assert not (case.home / ".agents/skills/import-example").exists()

                    await page.locator("#collapseSidebar").click()
                    await page.set_viewport_size({"width": 700, "height": 900})
                    await page.locator("#showInspector").click()
                    await page.locator("#skillImport").click()
                    await page.locator("#skillImportType").select_option("archive")
                    await page.locator("#skillImportScope").select_option("workspace")
                    await page.locator("#skillImportArchive").set_input_files(str(archive))
                    await page.locator("#skillImportPreview").click()
                    await expect(page.locator("#skillImportCandidates [data-import-key]")).to_have_count(1)
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.screenshot(path=str(screenshots / "skills-import-narrow.png"))
                    assert await page.locator("#skillImportDialog").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                    await page.locator("#skillImportInstall").click()
                    await expect(page.locator("#skillImportDialog")).not_to_be_visible()
                    assert (case.workspace / ".agents/skills/archive-example/SKILL.md").exists()
                    await page.set_viewport_size({"width": 700, "height": 900})
                    await page.screenshot(path=str(screenshots / "skills-narrow.png"))
                    assert await page.locator("#skillsTab").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                    assert not errors, errors
                    print(json.dumps({"skills_ui": "passed", "source_approval": "passed", "activation_persistence": "passed", "slash_picker": "passed", "folder_and_archive_import": "passed", "managed_uninstall": "passed", "screenshots": str(screenshots)}))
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
