"""Family conversation cards stay entirely local and work at narrow widths."""
import os
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

with arcade_server() as (base, sessions):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,
                                      args=['--no-sandbox'])
        context = browser.new_context(viewport={'width':280,'height':750},has_touch=True,is_mobile=True)
        requested, errors = [], []
        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else
                      (requested.append(route.request.url), route.abort()))
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('console', lambda message: errors.append(message.text) if message.type=='error' else None)
        page.goto(base+'/games')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.locator('[data-filter="Лёгкая"]').tap()
        expect(page.locator('.game-card:visible')).to_have_count(4)
        expect(page.locator('#catalog-count')).to_have_text('Показано: 4 из 12')
        page.locator('[data-filter="all"]').tap()
        expect(page.locator('.game-card:visible')).to_have_count(12)
        page.locator('a[href="/table-cards"]').click()
        expect(page.locator('#position')).to_have_text('1 / 12')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        prompt = page.locator('#prompt')
        previous, next_, reveal = page.locator('#previous'), page.locator('#next'), page.locator('#reveal')
        expect(previous).to_be_disabled()
        expect(page.locator('#reveal-text')).to_be_hidden()
        reveal.tap()
        expect(page.locator('#reveal-text')).to_be_visible()
        assert page.locator('#reveal-text').inner_text().strip()
        expect(reveal).to_have_attribute('aria-expanded','true')
        reveal.tap()
        expect(page.locator('#reveal-text')).to_be_hidden()
        seen = {prompt.inner_text()}
        for i in range(2,13):
            next_.tap()
            expect(page.locator('#position')).to_have_text(f'{i} / 12')
            expect(page.locator('#reveal-text')).to_be_hidden()
            seen.add(prompt.inner_text())
        assert len(seen)==12
        expect(next_).to_be_disabled()
        last = prompt.inner_text()
        page.locator('[data-topic=stories]').tap()
        expect(reveal).to_be_hidden()
        expect(previous).to_be_disabled()
        next_.tap()
        expect(page.locator('#position')).to_have_text('2 / 12')
        page.locator('[data-topic=together]').tap()
        expect(page.locator('#position')).to_have_text('1 / 12')
        page.locator('[data-topic=riddles]').tap()
        expect(prompt).to_have_text(last)
        previous.focus()
        page.keyboard.press('Enter')
        expect(page.locator('#position')).to_have_text('11 / 12')
        page.locator('#shuffle').tap()
        expect(page.locator('#position')).to_have_text('1 / 12')
        expect(previous).to_be_disabled()
        page.set_viewport_size({'width':1280,'height':800})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.getenv('RESTO_CARD_SCREENSHOT'):
            page.screenshot(path=os.environ['RESTO_CARD_SCREENSHOT'],full_page=True)
        assert not errors, errors
        assert not requested, requested
        assert not sessions()
        page.locator('a[href="/games"]').click()
        expect(page.locator('.experience')).to_have_count(3)
        browser.close()
        print('PASS: original 36 family conversation cards; distinct draws, reveal, keyboard, category position, mobile, no tracking, no external requests.')
