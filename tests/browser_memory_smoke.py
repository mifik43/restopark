"""Memory game against the real local Flask app with an ephemeral database."""
import os
import time
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

def wait_sessions(rows, check):
    limit = time.monotonic() + 5
    while time.monotonic() < limit:
        current = rows('memory')
        if check(current):
            return current
        time.sleep(.04)
    raise AssertionError(rows('memory'))

with arcade_server() as (base, rows), sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,
                                 args=['--no-sandbox'])
    context = browser.new_context(viewport={'width':320,'height':650}, is_mobile=True, has_touch=True,
                                  reduced_motion='reduce')
    errors = []
    external = []
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else
                  (external.append(route.request.url), route.abort()))
    page = context.new_page()
    page.on('pageerror', lambda error: errors.append(str(error)))
    # An ordered deck makes the interaction deterministic without test-only app APIs.
    page.add_init_script('Math.random=()=>0.999999')
    page.goto(base+'/games')
    page.locator('a.game-card[href="/memory"]').click()
    cards=page.locator('.memory-tile')
    expect(cards).to_have_count(12)
    assert rows('memory') == [],'passive visit'
    for width,height in [(280,640),(320,650),(390,844),(844,390)]:
        page.set_viewport_size({'width':width,'height':height})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(width,height)
        assert cards.first.bounding_box()['width'] >= 44
    page.set_viewport_size({'width':320,'height':650})
    with page.expect_response('**/api/game/start') as first:
        cards.nth(0).tap()
    assert first.value.ok
    expect(cards.nth(0)).to_have_attribute('aria-label','Карточка 1, яблоко')
    cards.nth(0).evaluate('(b)=>b.click()')
    expect(page.locator('#movesDisplay')).to_have_text('0')
    cards.nth(1).tap()
    expect(page.locator('#movesDisplay')).to_have_text('1')
    cards.nth(6).evaluate('(b)=>b.click()')
    expect(page.locator('.is-open')).to_have_count(2)
    page.locator('#pauseBtn').tap()
    expect(page.locator('.is-open')).to_have_count(0)
    stamp=page.locator('#timeDisplay').inner_text()
    page.wait_for_timeout(1100)
    expect(page.locator('#timeDisplay')).to_have_text(stamp)
    page.locator('#pauseBtn').tap()
    expect(page.locator('.is-open')).to_have_count(0)
    assert len(rows('memory')) == 1
    cards.nth(0).focus()
    page.keyboard.press('Enter')
    page.keyboard.press('ArrowDown')
    assert page.evaluate('document.activeElement===document.querySelectorAll(".memory-tile")[4]')
    page.keyboard.press('ArrowRight')
    page.keyboard.press('ArrowRight')
    page.keyboard.press('Space')
    expect(page.locator('.is-found')).to_have_count(2)
    expect(page.locator('#movesDisplay')).to_have_text('2')
    # Finish the remaining pairs using real touch controls.
    for i in range(1,6):
        cards.nth(i).tap()
        cards.nth(i+6).tap()
    expect(page.locator('#resultPanel')).to_be_visible()
    expect(page.locator('#pairsDisplay')).to_have_text('6/6')
    expect(page.locator('#movesDisplay')).to_have_text('7')
    expect(page.locator('#bestDisplay')).to_contain_text('7 ход.')
    wait_sessions(rows,lambda current: len(current)==1 and current[0][2])
    page.locator('#againBtn').tap()
    expect(page.locator('#movesDisplay')).to_have_text('0')
    # Restart while the reveal delay is pending: no old callback may flip a fresh card.
    with page.expect_response('**/api/game/start') as second:
        cards.nth(0).tap()
    assert second.value.ok
    cards.nth(1).tap()
    page.locator('#restartBtn').tap()
    cards.nth(0).tap()
    page.wait_for_timeout(900)
    expect(page.locator('.is-open')).to_have_count(1)
    expect(page.locator('#movesDisplay')).to_have_text('0')
    page.locator('#pairCount').select_option('8')
    expect(cards).to_have_count(16)
    expect(page.locator('#bestDisplay')).to_have_text('ещё нет')
    wait_sessions(rows,lambda current:len(current)==3 and all(r[2] for r in current))
    page.locator('#pairCount').select_option('6')
    expect(page.locator('#bestDisplay')).to_contain_text('7 ход.')
    page.reload()
    expect(page.locator('#bestDisplay')).to_contain_text('7 ход.')
    assert len(rows('memory'))==3
    assert not errors,errors
    assert not external,external
    browser.close()
    print('PASS: memory real 280–844px, touch/keyboard, match/mismatch, pause, win, difficulty, restart race, local record and session lifecycle.')
