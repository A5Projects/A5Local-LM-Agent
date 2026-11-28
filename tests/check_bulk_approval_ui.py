"""Isolated browser verification of batch approval; touches only disposable fixtures."""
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
    from app import config, db
    from app.main import app
    import uvicorn
    from playwright.async_api import async_playwright, expect

    case.settings.allow_delete = True
    config.save_settings(case.settings)
    def pending(name, operation="delete_file"):
        (case.workspace / name).write_text("original", encoding="utf-8")
        return db.create_pending_action(case.chat, operation, {"path": name, "content": "updated"})["id"]
    original = [pending("one.txt"), pending("two.txt"), pending("three.txt", "write_file")]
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
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="msedge", headless=True)
                try:
                    page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                    errors, calls, future = [], [], []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    accept = False
                    async def dialog(d):
                        await (d.accept() if accept else d.dismiss())
                    page.on("dialog", dialog)
                    async def intercept(route):
                        calls.append(route.request.url.split("/")[-2])
                        if len(calls) == 1:
                            future.append(pending("later.txt"))
                            await asyncio.sleep(.15)
                        await route.continue_()
                    await page.route("**/api/actions/*/approve", intercept)
                    await page.goto(f"http://127.0.0.1:{listener.getsockname()[1]}/?tab=actions")
                    await page.wait_for_load_state("networkidle")
                    bulk = page.locator("#pendingNotice [data-approve-all-pending]")
                    await expect(bulk).to_have_text("Approve all (3)")
                    await bulk.click()
                    assert calls == []
                    accept = True
                    await bulk.click()
                    await expect(page.locator('#pendingActions [data-approve]')).to_have_count(1)
                    await expect(page.locator('#pendingActions [data-approve]')).to_be_enabled()
                    assert calls == original, calls
                    assert db.get_pending_action(future[0])["status"] == "pending"
                    assert not (case.workspace / "one.txt").exists()
                    assert not (case.workspace / "two.txt").exists()
                    assert (case.workspace / "three.txt").read_text() == "updated"
                    assert len(db.list_backups()) == 3
                    await expect(page.locator("#messages > .approval-summary")).to_have_count(1)
                    await expect(page.locator("#messages > .approval-summary > .message-content")).to_have_text("Approved 3 actions.")
                    await expect(page.locator(".approval-receipts > .message").first).not_to_be_visible()
                    await expect(page.locator(".approval-summary > .message-changes .changed-file")).to_have_count(3)
                    await page.locator(".approval-receipts > summary").click()
                    await expect(page.locator(".approval-receipts > .message")).to_have_count(3)
                    await expect(page.locator(".approval-receipts .approval-result-details pre").first).not_to_be_visible()
                    await page.locator(".approval-receipts .approval-result-details > summary").first.click()
                    await expect(page.locator(".approval-receipts .approval-result-details pre").first).to_contain_text("backup_path")
                    await page.reload(wait_until="networkidle")
                    await expect(page.locator("#messages > .approval-summary")).to_have_count(1)
                    await expect(page.locator(".approval-receipts > .message").first).not_to_be_visible()
                    # A normal message is a boundary, never merged into an approval group.
                    db.add_message(case.chat, "user", "Keep the next approvals separate.")

                    # A failed second action stops the batch without approving the third.
                    pending("failure.txt")
                    untouched = pending("untouched.txt")
                    await page.unroute("**/api/actions/*/approve", intercept)
                    calls.clear()
                    async def fail_second(route):
                        calls.append(route.request.url.split("/")[-2])
                        if len(calls) == 2:
                            await route.fulfill(status=400, json={"detail": "Fixture failure"})
                        else:
                            await route.continue_()
                    await page.route("**/api/actions/*/approve", fail_second)
                    await page.reload(wait_until="networkidle")
                    await page.locator("#pendingActions [data-approve-all-pending]").click()
                    await expect(page.locator("#pendingNotice")).to_contain_text("Approval stopped after 1 of 3")
                    await expect(page.locator('#pendingActions [data-approve]').first).to_be_enabled()
                    assert len(calls) == 2
                    assert db.get_pending_action(untouched)["status"] == "pending"
                    assert (case.workspace / "untouched.txt").exists()
                    assert (case.workspace / "failure.txt").exists()

                    shots = ROOT.parent / ".test-runs" / "bulk-approval-ui"
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=str(shots / "desktop.png"))
                    await page.locator("#collapseSidebar").click()
                    await page.set_viewport_size({"width": 390, "height": 844})
                    await page.screenshot(path=str(shots / "narrow.png"))
                    assert await page.locator("#pendingNotice").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                    assert not errors, errors
                    print(json.dumps({"bulk_approval": "passed", "cancel_confirmation": "passed", "snapshot_only": "passed", "backup_count": 3, "stop_on_failure": "passed", "screenshots": str(shots)}))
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
