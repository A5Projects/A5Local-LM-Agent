"""Real local preview/export UI, isolated settings/workspace and no model traffic."""
import asyncio
from pathlib import Path
import socket
import sys
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_skills import SkillsCase


async def check(case):
    import uvicorn
    from playwright.async_api import async_playwright, expect
    from app import config, main, video
    case.settings.allow_video_tools = True
    config.save_settings(case.settings)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0)); listener.listen()
        server = uvicorn.Server(uvicorn.Config(main.app, log_level='error'))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done(): await task
                await asyncio.sleep(.05)
            base = f'http://127.0.0.1:{listener.getsockname()[1]}'
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(executable_path=video.runtime_status()['browser'], headless=True, chromium_sandbox=True)
                try:
                    page = await browser.new_page(viewport={'width': 1600, 'height': 1000})
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    await page.goto(base, wait_until='networkidle')
                    await page.locator(f'[data-chat="{case.chat}"]').click()
                    await page.locator('[data-tab="video"]').click()
                    await expect(page.locator('#videoRuntimeStatus')).to_contain_text('Remotion')
                    await page.locator('#videoCreate').click()
                    await expect(page.locator('#videoJobs')).to_contain_text('completed', timeout=30000)
                    project = case.workspace / 'video-project'
                    entry = project / 'src/index.tsx'
                    entry.write_text(entry.read_text().replace('{150}', '{24}'))
                    await page.locator('#videoPreview').click()
                    await expect(page.locator('#videoViewer iframe')).to_be_visible(timeout=90000)
                    frame = page.frame_locator('#videoViewer iframe')
                    await expect(frame.locator('body')).to_contain_text('Main', timeout=30000)
                    await page.locator('#videoFrame').fill('15')
                    await page.locator('#videoStill').click()
                    await expect(page.locator('#videoViewer img')).to_be_visible(timeout=90000)
                    await expect(page.locator('#videoViewer img')).to_have_js_property('naturalWidth', 1280)
                    await page.locator('#videoSkill').click()
                    await expect(page.locator('#videoStatus')).to_contain_text('skill approved')
                    await page.locator('#collapseInspector').click()
                    await expect(page.locator('#showInspector')).to_be_visible()
                    assert await page.locator('#showInspector rect').count() == 1
                    await page.locator('#showInspector').click()
                    shots = ROOT.parent / '.test-runs/video-ui'; shots.mkdir(parents=True, exist_ok=True)
                    for width in (1600, 900, 390):
                        await page.set_viewport_size({'width': width, 'height': 950})
                        if width == 390 and not await page.locator('#videoStill').is_visible():
                            await page.locator('#showInspector').click()
                        await page.screenshot(path=str(shots / f'video-{width}.png'))
                        assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
                        await expect(page.locator('#videoStill')).to_be_visible()
                        await page.locator('#videoModeEdit').click()
                        await expect(page.locator('#videoInputs')).to_be_visible()
                        await page.screenshot(path=str(shots / f'edit-{width}.png'))
                        await page.locator('#videoModeRemotion').click()
                    assert not errors, errors
                    print('Passed: real project creation, Studio preview, JPEG inspection, skill approval, sidebar icon and 1600/900/390 layouts.')
                finally:
                    await browser.close()
        finally:
            server.should_exit = True
            await task


if __name__ == '__main__':
    case = SkillsCase(); case.setUp()
    try:
        with patch('app.main.ModelClient.server_reachable', new=AsyncMock(return_value=True)), \
             patch('app.main.ModelClient.list_models', new=AsyncMock(return_value=[])), \
             patch('app.main.ModelClient.connection_info', new=AsyncMock(return_value={'ok': True, 'model': 'test', 'context_limit': 100000})):
            asyncio.run(check(case))
    finally:
        case.doCleanups()
