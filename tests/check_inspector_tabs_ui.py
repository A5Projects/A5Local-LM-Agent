"""Read-only layout check against a running app; uses a disposable browser profile."""
from playwright.sync_api import expect, sync_playwright


def check(page):
    strip = page.locator('.inspector .tabs')
    for label in ('Preview', 'Actions', 'Browser', 'Prompts', 'Log', 'Skills'):
        expect(strip.get_by_role('button', name=label, exact=True)).to_have_text(label)
    for label in ('Images', 'Video'):
        button = strip.get_by_role('button', name=label, exact=True)
        expect(button).to_have_attribute('title', label)
        expect(button).to_have_text('')
        expect(button.locator('svg')).to_be_visible()
        button.focus()
        button.press('Enter')
        expect(page.locator(f'#{label.lower()}Tab')).to_be_visible()

    def resize(width):
        page.evaluate("(w) => document.documentElement.style.setProperty('--inspector-width', w+'px')", width)
        return strip.evaluate('e => ({available: e.clientWidth, needed: e.scrollWidth})')

    for width in (500, 360, 320):
        sizes = resize(width)
        assert abs(sizes['available'] - width) <= 1 and sizes['needed'] <= sizes['available'], (width, sizes)
        assert strip.locator('.tab').evaluate_all('tabs => tabs.every(t => t.scrollWidth <= t.clientWidth)')
    # The optional Prompts indicator takes extra space; keep it visible too.
    strip.locator('#promptsTabButton').evaluate("b => { b.dataset.overrideActive='true'; b.querySelector('#promptOverrideDot').classList.remove('hidden'); }")
    sizes = resize(320)
    assert sizes['needed'] <= sizes['available'], sizes
    # At the minimum width some tabs may need to scroll. Keyboard selection
    # should still reveal the final tab without scrolling the entire window.
    sizes = resize(280)
    last = strip.locator('.tab').last
    last.focus()
    last.press('Enter')
    expect(page.locator('#' + last.get_attribute('data-tab') + 'Tab')).to_be_visible()
    assert last.evaluate('t => t.getBoundingClientRect().right <= t.parentElement.getBoundingClientRect().right + 1')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    print(f"Fits at 320px; at 280px the row needs {sizes['needed']}px and the last tab remains reachable.")


if __name__ == '__main__':
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            page.route('**/*', lambda r: r.continue_() if r.request.method == 'GET'
                       and r.request.url.startswith('http://127.0.0.1:8765/') else r.abort())
            page.goto('http://127.0.0.1:8765/', wait_until='networkidle')
            check(page)
        finally:
            browser.close()
