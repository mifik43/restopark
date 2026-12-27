"""Exercise all twelve links, first real actions, shared telemetry and mobile layout."""
import os
import time
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

def wait_sessions(sessions, condition):
    until=time.monotonic()+5
    while time.monotonic()<until:
        rows=sessions()
        if condition(rows):
            return rows
        time.sleep(.05)
    raise AssertionError(sessions())

def check_layout(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),page.url

with arcade_server() as (base,sessions):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
        context=browser.new_context(viewport={'width':320,'height':750},has_touch=True,is_mobile=True,reduced_motion='reduce')
        errors=[];blocked=[]
        context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else (blocked.append(route.request.url),route.abort()))
        page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(base+'/games');check_layout(page)
        cards=page.locator('.game-card')
        expect(cards).to_have_count(12)
        paths=cards.evaluate_all('(links)=>links.map(a=>a.getAttribute("href"))')
        for path in paths:
            old=len(sessions())
            page.locator(f'.game-card[href="{path}"]').click()
            page.wait_for_load_state('load')
            page.wait_for_function('!!window.RestoGameStats', timeout=5000)
            check_layout(page)
            assert len(sessions())==old,'Passive visit was counted'
            with page.expect_response('**/api/game/start') as response:
                if path=='/3match':
                    page.locator('#hintBtn').click()
                    hints=page.locator('.cell.hint')
                    expect(hints).to_have_count(2)
                    indices=hints.evaluate_all("(nodes)=>nodes.map(node=>Number(node.dataset.index))")
                    page.locator('.cell').nth(indices[0]).tap();page.locator('.cell').nth(indices[1]).tap()
                elif path=='/maze':
                    direction=page.locator('#mazeCanvas').get_attribute('aria-label').split('Пути: ')[1].rstrip('.').split(', ')[0]
                    selector={'вверх':'#btnUp','вправо':'#btnRight','вниз':'#btnDown','влево':'#btnLeft'}[direction]
                    page.locator(selector).tap()
                else:
                    page.locator('[data-game-start]').first.tap()
            assert response.value.ok,path
            row=wait_sessions(sessions,lambda rows:len(rows)==old+1)[-1]
            assert row[1]==({'/game-3d':'game3d','/tic-tac-toe':'tic_tac_toe','/odd-one':'odd_one'}.get(path,path.lstrip('/'))),row
            # Closing the game by clicking its real return link must end the session.
            page.locator('a[href="/games"]').first.click()
            expect(page.locator('.game-card')).to_have_count(12)
            wait_sessions(sessions,lambda rows:all(r[2] for r in rows))
        assert not errors,errors
        assert not blocked,blocked

        # Stress the actual shared client controller: two immediate starts plus
        # two closes before requests resolve should yield exactly two closed rows.
        page.add_script_tag(url=base+'/static/js/game-stats.js')
        old=len(sessions())
        page.evaluate("""async () => {
            const controller=RestoGameStats.create('snake');
            controller.start(); controller.start();
            controller.end(); await controller.end();
        }""")
        wait_sessions(sessions,lambda rows:len(rows)==old+2 and all(r[2] for r in rows))
        # A simulated transient telemetry failure must not make starting the
        # actual game throw an error or freeze its rendering.
        page.route('**/api/game/start',lambda route:route.fulfill(status=503,content_type='application/json',body='{}'),times=1)
        page.locator('a[href="/snake"]').click()
        with page.expect_response('**/api/game/start') as failure:
            page.locator('[data-game-start]').tap()
        assert failure.value.status==503
        expect(page.locator('#gameStatus')).to_contain_text('Собирайте')
        page.locator('#pauseBtn').tap()
        assert not errors,errors
        browser.close()
        print('PASS: all twelve game routes through real catalog, 320px controls, real start/end, rapid restart race, offline telemetry and zero external requests.')
