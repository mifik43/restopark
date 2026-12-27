"""Real guest page on the ephemeral arcade fixture; no real restaurant DB."""
import os
import time
from playwright.sync_api import sync_playwright,expect
from arcade_fixture import arcade_server

def wait_sessions(rows, check):
    limit=time.monotonic()+5
    while time.monotonic()<limit:
        current=rows('tic_tac_toe')
        if check(current): return current
        time.sleep(.04)
    raise AssertionError(rows('tic_tac_toe'))

with arcade_server() as (base, rows), sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
    ctx=browser.new_context(viewport={'width':320,'height':650},has_touch=True,is_mobile=True,reduced_motion='reduce')
    errors=[];blocked=[]
    ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else
              (blocked.append(route.request.url),route.abort()))
    page=ctx.new_page()
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.add_init_script('Math.random=()=>0')
    page.goto(base+'/games')
    page.locator('a.game-card[href="/tic-tac-toe"]').click()
    cells=page.locator('.ttt-cell')
    expect(cells).to_have_count(9)
    assert rows('tic_tac_toe')==[]
    for w,h in [(280,640),(320,650),(390,844),(844,390)]:
        page.set_viewport_size({'width':w,'height':h})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(w,h)
        assert cells.first.bounding_box()['width']>=44
    page.set_viewport_size({'width':320,'height':650})
    with page.expect_response('**/api/game/start') as first:
        cells.nth(4).tap()
    assert first.value.ok
    expect(cells.nth(4)).to_have_attribute('aria-label','Клетка 5, крестик')
    cells.nth(8).evaluate('(b)=>b.click()')
    expect(cells.nth(8)).to_have_text('')
    expect(cells.nth(0)).to_have_attribute('aria-label','Клетка 1, нолик',timeout=2000)
    # The pending computer callback cannot affect the next round.
    cells.nth(1).tap()
    page.locator('#newRoundBtn').tap()
    page.wait_for_timeout(700)
    expect(page.locator('.mark-x,.mark-o')).to_have_count(0)
    wait_sessions(rows,lambda r:len(r)==1 and r[0][2])
    page.locator('#difficulty').select_option('hard')
    with page.expect_response('**/api/game/start') as second:
        cells.nth(0).tap()
    assert second.value.ok
    expect(cells.nth(4)).to_have_attribute('aria-label','Клетка 5, нолик',timeout=2000)
    page.locator('#gameMode').select_option('two')
    expect(page.locator('#difficultyLabel')).to_be_hidden()
    wait_sessions(rows,lambda r:len(r)==2 and all(x[2] for x in r))
    # Play a complete two-player round using touch, keyboard and illegal repeat.
    with page.expect_response('**/api/game/start') as third:
        cells.nth(0).tap()
    assert third.value.ok
    cells.nth(0).evaluate('(b)=>b.click()')
    expect(page.locator('.mark-o')).to_have_count(0)
    cells.nth(0).focus()
    page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    cells.nth(1).tap();cells.nth(4).tap();cells.nth(2).tap()
    expect(page.locator('#gameStatus')).to_have_text('Крестики победили!')
    expect(page.locator('.winning')).to_have_count(3)
    expect(page.locator('#scoreX')).to_have_text('1')
    cells.nth(8).evaluate('(b)=>b.click()')
    expect(page.locator('#scoreX')).to_have_text('1')
    wait_sessions(rows,lambda r:len(r)==3 and all(x[2] for x in r))
    page.locator('#newRoundBtn').tap()
    expect(page.locator('#scoreX')).to_have_text('1')
    for cell in [0,1,2,4,3,5,7,6,8]: cells.nth(cell).tap()
    expect(page.locator('#gameStatus')).to_contain_text('Ничья!')
    expect(page.locator('#scoreDraw')).to_have_text('1')
    expect(page.locator('#scoreX')).to_have_text('1')
    wait_sessions(rows,lambda r:len(r)==4 and all(x[2] for x in r))
    page.locator('#resetScoreBtn').tap()
    expect(page.locator('#scoreX')).to_have_text('0')
    expect(page.locator('#scoreDraw')).to_have_text('0')
    expect(page.locator('.mark-x,.mark-o')).to_have_count(0)
    assert not errors,errors
    assert not blocked,blocked
    browser.close()
    print('PASS: real tic-tac-toe at 280–844px, touch/keyboard, 2 computer difficulties, two players, win/draw, scores, stale AI reset, real session lifecycle, no external requests.')
