"""Render the real message helpers in Edge without an app or model server."""
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright, expect


async def main():
    root = Path(__file__).resolve().parents[1]
    source = (root / "static/app.js").read_text(encoding="utf-8")
    helpers = source[source.index("function escapeHtml("):source.index("function bindDropUpload(")]
    output = root.parent / ".test-runs/reasoning-ui"
    output.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="msedge", headless=True)
        try:
            page = await browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.set_content('<main style="padding:20px;max-width:100%;overflow:auto"><div class="message-content"></div></main>')
            await page.add_style_tag(path=str(root / "static/styles.css"))
            await page.add_script_tag(content=helpers)
            await page.evaluate("""() => {
                document.querySelector('.message-content').innerHTML = renderAssistantContent(
                    'The file was updated. Literal examples remain visible:\\n```html\\n<think>example</think>\\n```\\nUse `<thinking>` in documentation.',
                    'Inspect `</think>` and `<think>` as literal strings, not boundaries.'
                );
            }""")
            for width, height in [(1400, 900), (390, 844)]:
                await page.set_viewport_size({"width": width, "height": height})
                await expect(page.locator(".reasoning-block")).to_have_count(1)
                await expect(page.locator(".reasoning-body")).not_to_be_visible()
                await expect(page.locator(".md-code code")).to_have_text("<think>example</think>")
                await expect(page.locator(".md-code code")).to_be_visible()
                await page.screenshot(path=str(output / f"{width}.png"))
            await page.locator(".reasoning-body").evaluate("e => e.classList.remove('hidden')")
            await expect(page.locator(".reasoning-body")).to_contain_text("Inspect </think> and <think>")
            assert not errors, errors
            print(f"PASS: single thinking block, literal code visible, wide/narrow screenshots: {output}")
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
