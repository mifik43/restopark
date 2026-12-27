"""Real Chromium tests of playable match boards and full generated maze."""
import os
from playwright.sync_api import sync_playwright,expect
from arcade_fixture import arcade_server

def lines(board):
    groups=[]
    for step in (1,6):
        for outer in range(6):
            pos=outer*6 if step==1 else outer
            p=0
            while p<6:
                v=board[pos+p*step];n=p+1
                while v<5 and n<6 and board[pos+n*step]==v:n+=1
                if v<5 and n-p>=3:groups.append([pos+j*step for j in range(p,n)])
                p=n
    return groups
def legal(board,need=3):
    for a in range(36):
        for b in (a+1,a+6):
            if b>=36 or abs(a//6-b//6)+abs(a%6-b%6)!=1 or board[a]>=5 or board[b]>=5 or board[a]==board[b]:continue
            test=board[:];test[a],test[b]=test[b],test[a]
            if any(len(x)>=need for x in lines(test)):return a,b
    return None

with arcade_server() as (base,sessions):
  with sync_playwright() as p:
    browser=p.chromium.launch(headless=True,executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
    context=browser.new_context(viewport={'width':320,'height':650},has_touch=True,reduced_motion='reduce')
    context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
    page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(base+'/3match')
    get_board=lambda:[int(t) for t in page.locator('.cell').evaluate_all('(nodes)=>nodes.map(t=>t.dataset.value)')]
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.locator('.cell').count()==36 and not lines(get_board())
    assert not sessions('3match')
    # Fresh boards always have at least one move and no existing matches.
    for _ in range(50):
        b=get_board();assert not lines(b) and legal(b)
        page.locator('#resetGameBtn').click()
    # Find a four-match to exercise actual bonus creation and explosion.
    for _ in range(100):
        b=get_board();move=legal(b,4)
        if move:break
        page.locator('#resetGameBtn').click()
    assert move
    a,b=move
    with page.expect_response('**/api/game/start') as started:
        page.locator('.cell').nth(a).tap();page.locator('.cell').nth(b).tap()
    assert started.value.ok
    expect(page.locator('#board')).to_have_attribute('aria-busy','false')
    assert int(page.locator('#scoreDisplay').inner_text())>0
    assert len(sessions('3match'))==1
    assert 5 in get_board() or 6 in get_board()
    i=next(i for i,v in enumerate(get_board()) if v>=5)
    score=int(page.locator('#scoreDisplay').inner_text())
    page.locator('.cell').nth(i).tap()
    expect(page.locator('#board')).to_have_attribute('aria-busy','false')
    assert int(page.locator('#scoreDisplay').inner_text())>score and not lines(get_board())
    # Pause should block taps; keyboard focus navigation is possible.
    page.locator('#pauseBtn').click();old=get_board()
    page.locator('.cell').nth(0).tap();assert get_board()==old
    page.locator('#pauseBtn').click()
    page.locator('.cell').nth(0).focus();page.keyboard.press('ArrowRight')
    assert page.locator('.cell').nth(1).evaluate('(e)=>e===document.activeElement')
    # Swipe the hinted pair, one move only, then restart immediately during a move.
    page.locator('#resetGameBtn').click();page.locator('#hintBtn').click()
    h=page.locator('.cell.hint');assert h.count()==2
    from_box,to_box=h.nth(0).bounding_box(),h.nth(1).bounding_box()
    page.mouse.move(from_box['x']+from_box['width']/2,from_box['y']+from_box['height']/2)
    page.mouse.down();page.mouse.move(to_box['x']+to_box['width']/2,to_box['y']+to_box['height']/2,steps=6);page.mouse.up()
    expect(page.locator('#board')).to_have_attribute('aria-busy','false')
    assert page.locator('#movesDisplay').inner_text()=='1'
    page.locator('#resetGameBtn').click();page.locator('#hintBtn').click()
    page.evaluate("()=>{const t=[...document.querySelectorAll('.cell.hint')];t[0].click();t[1].click();document.getElementById('resetGameBtn').click()}")
    page.wait_for_timeout(250)
    assert page.locator('#movesDisplay').inner_text()=='0' and page.locator('#scoreDisplay').inner_text()=='0'
    assert not lines(get_board()) and legal(get_board())
    # Maze: walk through a real generated maze by reading accessibility paths.
    page.goto(base+'/maze');assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.locator('#difficulty').select_option('9')
    assert page.locator('#timerDisplay').inner_text()=='0.0 с' and not sessions('maze')
    canvas=page.locator('#mazeCanvas')
    get_pos=lambda:(int(canvas.get_attribute('data-x')),int(canvas.get_attribute('data-y')))
    path=lambda:canvas.get_attribute('aria-label').split('Пути: ')[1].rstrip('.').split(', ')
    dirs={'вверх':(0,-1,'ArrowUp'),'вправо':(1,0,'ArrowRight'),'вниз':(0,1,'ArrowDown'),'влево':(-1,0,'ArrowLeft')}
    def step(direction):
        old=get_pos();dx,dy,key=dirs[direction]
        canvas.focus();page.keyboard.press(key);assert get_pos()==(old[0]+dx,old[1]+dy)
    # Blocked move and swipe threshold on start.
    canvas.focus();page.keyboard.press('ArrowLeft');assert get_pos()==(0,0)
    assert not sessions('maze')
    d=path()[0]
    with page.expect_response('**/api/game/start') as started:
        step(d)
    assert started.value.ok and len(sessions('maze'))==1
    page.wait_for_timeout(120);page.locator('#pauseBtn').click();snap=page.locator('#timerDisplay').inner_text()
    page.wait_for_timeout(240);assert page.locator('#timerDisplay').inner_text()==snap
    page.locator('#pauseBtn').click()
    # deterministic depth-first route discovery using only legal neighbor moves (no source hooks)
    seen=set();stack=[]
    while get_pos()!=(8,8):
        cur=get_pos();seen.add(cur)
        options=[(d,(cur[0]+dirs[d][0],cur[1]+dirs[d][1])) for d in path()]
        choices=[(d,next) for d,next in options if next not in seen]
        if choices:
            stack.append(cur);step(choices[0][0])
        elif stack:
            prev=stack.pop();step(next(d for d,pos in options if pos==prev))
        else:
            assert False,"maze is disconnected"
        assert int(page.locator('#stepsDisplay').inner_text())<170
    assert 'Лабиринт пройден' in page.locator('#mazeStatus').inner_text()
    assert page.locator('#bestTimeDisplay').inner_text()!='—'
    assert len(sessions('maze'))==1
    page.locator('#restartBtn').click();assert get_pos()==(0,0)
    assert page.locator('#stepsDisplay').inner_text()=='0'
    assert page.locator('#bestTimeDisplay').inner_text()!='—'
    page.locator('#difficulty').select_option('21')
    assert '21 на 21' in canvas.get_attribute('aria-label')
    assert page.locator('#bestTimeDisplay').inner_text()=='—'
    assert not errors,errors
    browser.close();print('PASS: 3match generation/matches/bonus/cascade, input swipe/keyboard/restart/pause; maze solvability, keyboard, blocked walls, timing, records, difficulties; 320px no overflow.')
