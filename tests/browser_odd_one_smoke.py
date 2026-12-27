"""Chromium checks for the original, untimed odd-card game; temporary synthetic DB."""
import os
import time
from collections import Counter

from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server


def wait_closed(sessions, count):
    until = time.monotonic() + 5
    while time.monotonic() < until:
        result = sessions('odd_one')
        if len(result) == count and all(row[2] for row in result):
            return
        time.sleep(.025)
    raise AssertionError(sessions('odd_one'))


def unique_card(page):
    rule = page.locator('#oddRule').get_attribute('data-rule')
    assert rule in ('shape', 'pattern')
    values = page.locator('button[data-odd-index]').evaluate_all(
        '(cards, rule) => cards.map(card => card.dataset[rule])', rule
    )
    counter = Counter(values)
    assert sorted(counter.values()) == [1, len(values)-1], (rule, counter)
    return next(i for i, value in enumerate(values) if counter[value] == 1)


with arcade_server() as (base, sessions):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,
            args=['--no-sandbox'],
        )
        context = browser.new_context(
            viewport={'width':320,'height':750}, is_mobile=True, has_touch=True,
            reduced_motion='reduce',
        )
        errors, blocked = [], []
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(base + '/')
                      else (blocked.append(route.request.url), route.abort()))
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(base + '/odd-one')
        tiles = page.locator('button[data-odd-index]')
        expect(page.locator('.odd-tile.placeholder')).to_have_count(4)
        assert not sessions('odd_one')

        with page.expect_response('**/api/game/start') as started:
            page.locator('[data-game-start]').tap()
        assert started.value.ok
        expect(tiles).to_have_count(4)
        expect(page.locator('#oddRule')).to_contain_text('форма')
        first = unique_card(page)
        tiles.nth((first+1) % 4).tap()
        expect(page.locator('#oddSolved')).to_have_text('0')
        expect(page.locator('#oddStatus')).to_contain_text('Попробуй другую')

        page.locator('#oddHint').tap()
        expect(page.locator('#oddHint')).to_be_disabled()
        expect(tiles.nth(first)).to_have_attribute('data-hint', 'true')
        page.keyboard.press(str(first+1))
        expect(page.locator('#oddSolved')).to_have_text('1')
        expect(page.locator('#oddUnaided')).to_have_text('0')
        expect(page.locator('#oddNext')).to_be_enabled()

        previous = first
        for solved in range(2, 11):
            page.locator('#oddNext').tap()
            correct = unique_card(page)
            assert correct != previous
            previous = correct
            if solved == 10:
                with page.expect_response('**/api/game/end') as ended:
                    tiles.nth(correct).tap()
                assert ended.value.ok
            else:
                tiles.nth(correct).tap()
            expect(page.locator('#oddSolved')).to_have_text(str(solved))
        expect(page.locator('#oddUnaided')).to_have_text('9')
        expect(page.locator('#oddRule')).to_have_text('Все задания выполнены!')
        wait_closed(sessions, 1)

        # Hard mode: unrelated properties are intentionally varied, rule remains unique.
        page.locator('#oddDifficulty').select_option('hard')
        with page.expect_response('**/api/game/start') as started:
            page.locator('[data-game-start]').tap()
        assert started.value.ok
        expect(tiles).to_have_count(9)
        assert len(set(tiles.evaluate_all('(cards) => cards.map(card => card.dataset.color)'))) == 2
        correct = unique_card(page)
        tiles.nth(0).focus()
        page.keyboard.press('ArrowDown')
        assert page.evaluate('document.activeElement.dataset.oddIndex') == '3'
        page.keyboard.press(str(correct+1))
        expect(page.locator('#oddSolved')).to_have_text('1')
        expect(page.locator('#oddUnaided')).to_have_text('1')
        page.locator('#oddNext').tap()

        # The largest grid remains fully usable on tiny and landscape screens.
        for width, height in ((280,640), (320,640), (390,844), (844,390)):
            page.set_viewport_size({'width':width,'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width,height)
            assert all(tile.bounding_box()['width'] >= 44 and tile.bounding_box()['height'] >= 44
                       for tile in tiles.all())
        page.set_viewport_size({'width':320,'height':750})

        # Switching difficulty closes the current run. Explicit restart opens a new one.
        with page.expect_response('**/api/game/end') as switched:
            page.locator('#oddDifficulty').select_option('normal')
        assert switched.value.ok
        expect(page.locator('.odd-tile.placeholder')).to_have_count(6)
        wait_closed(sessions,2)
        with page.expect_response('**/api/game/start'):
            page.locator('[data-game-start]').tap()
        expect(tiles).to_have_count(6)
        assert unique_card(page) >= 0
        with page.expect_response('**/api/game/start') as restarted:
            page.locator('[data-game-start]').tap()
        assert restarted.value.ok
        assert len(sessions('odd_one'))==4 and sessions('odd_one')[-2][2]

        page.get_by_role('link', name='Все игры').click()
        assert page.url.endswith('/games')
        wait_closed(sessions,4)
        assert not errors, errors
        assert not blocked, blocked
        context.close()
        browser.close()
        print('PASS: odd one 10 untimed rounds, harmless misses, hint once, three difficulties, unique rule, keyboard/touch, 280–844px, real session finish/restart/mode switch/navigation and no third-party requests.')
