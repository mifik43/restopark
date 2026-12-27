"""Chromium check for easy, untimed and 30-second star catching on synthetic DB."""
import os

from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

with arcade_server() as (base, sessions):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,
            args=['--no-sandbox'],
        )
        context = browser.new_context(
            viewport={'width': 320, 'height': 750}, has_touch=True, is_mobile=True,
            reduced_motion='reduce',
        )
        errors, blocked = [], []
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(base + '/')
                      else (blocked.append(route.request.url), route.abort()))
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.clock.install()
        page.goto(base + '/stars')
        tiles = page.locator('[data-star-index]')
        score = page.locator('#starScore')
        active = page.locator('[data-star-index][data-target="true"]')
        expect(tiles).to_have_count(9)
        assert not sessions('stars')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert all(tile.bounding_box()['width'] >= 44 for tile in tiles.all())
        for tile in tiles.all():
            expect(tile).to_be_disabled()

        # Untimed mode: tapping an empty cell is harmless; active tile always changes.
        with page.expect_response('**/api/game/start') as started:
            page.locator('[data-game-start]').tap()
        assert started.value.ok
        expect(active).to_have_count(1)
        first = int(active.get_attribute('data-star-index'))
        tiles.nth((first+1) % 9).tap()
        expect(score).to_have_text('0')
        assert int(active.get_attribute('data-star-index')) == first
        for expected in range(1, 15):
            previous = active.get_attribute('data-star-index')
            active.tap()
            expect(score).to_have_text(str(expected))
            assert active.get_attribute('data-star-index') != previous
        with page.expect_response('**/api/game/end') as ended:
            active.tap()
        assert ended.value.ok
        expect(score).to_have_text('15')
        expect(page.locator('#starStatus')).to_contain_text('15 звёздочек собраны')
        expect(active).to_have_count(0)
        assert len(sessions('stars')) == 1 and sessions('stars')[0][2]

        # A separate timed round, accessible by number/arrow hotkeys, with clock pause.
        page.locator('#starMode').select_option('timed')
        with page.expect_response('**/api/game/start') as started:
            page.locator('[data-game-start]').tap()
        assert started.value.ok
        index = int(active.get_attribute('data-star-index'))
        page.keyboard.press(str(index+1))
        expect(score).to_have_text('1')
        page.keyboard.press('ArrowRight')
        assert page.evaluate('document.activeElement.dataset.starIndex') == str((index+1) % 9)
        page.clock.fast_forward(5000)
        page.locator('#starPause').tap()
        paused_time = page.locator('#starProgress').inner_text()
        assert 0 < int(paused_time) <= 25
        page.clock.fast_forward(15000)
        expect(page.locator('#starProgress')).to_have_text(paused_time)
        expect(active).to_have_count(0)
        page.locator('#starPause').tap()
        active.tap()
        expect(score).to_have_text('2')
        with page.expect_response('**/api/game/end') as ended:
            page.clock.fast_forward(31000)
        assert ended.value.ok
        expect(page.locator('#starProgress')).to_have_text('0')
        expect(page.locator('#starBest')).to_have_text('2')
        expect(page.locator('#starStatus')).to_contain_text('Новый рекорд')
        assert len(sessions('stars')) == 2 and all(r[2] for r in sessions('stars'))

        # The timed record persists through reload; mode change closes the old run.
        page.reload()
        expect(page.locator('#starBest')).to_have_text('2')
        with page.expect_response('**/api/game/start'):
            page.locator('[data-game-start]').tap()
        with page.expect_response('**/api/game/start') as restarted:
            page.locator('[data-game-start]').tap()
        assert restarted.value.ok
        assert len(sessions('stars')) == 4 and sessions('stars')[-2][2]
        with page.expect_response('**/api/game/end') as switched:
            page.locator('#starMode').select_option('timed')
        assert switched.value.ok
        expect(score).to_have_text('0')
        expect(active).to_have_count(0)
        assert all(row[2] for row in sessions('stars'))

        # Smallest screens need neither horizontal scrolling nor tiny tap targets.
        for width, height in ((280,640), (320,640), (390,844), (844,390)):
            page.set_viewport_size({'width':width,'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width,height)
            assert all(tile.bounding_box()['width'] >= 44 and tile.bounding_box()['height'] >= 44
                       for tile in tiles.all())
        assert not errors, errors
        assert not blocked, blocked
        page.get_by_role('link', name='Все игры').click()
        assert page.url.endswith('/games')
        context.close()
        browser.close()
        print('PASS: star game 15 untimed targets, safe misses, timed pause/finish, keyboard, touch, restart/mode change, persistent record, scoped sessions, narrow layouts and no third-party requests.')
