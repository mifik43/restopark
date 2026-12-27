"""Real Chromium tests for both puzzle games. Only synthetic SQLite and localhost."""
import os
import re
import sys
import tempfile
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def solutions(board):
    """Independent solver: stop at two."""
    solutions_found = []
    def options(i):
        r,c=divmod(i,9)
        peers=set(board[9*r:9*r+9]) | {board[c+j*9] for j in range(9)} | {
            board[(r//3*3+y)*9+c//3*3+x] for y in range(3) for x in range(3)}
        return set(range(1,10))-peers
    def search():
        if len(solutions_found)>=2:
            return
        empty=[(options(i),i) for i,v in enumerate(board) if not v]
        if not empty:
            solutions_found.append(board[:])
            return
        opts,i=min(empty,key=lambda p:len(p[0]))
        for n in opts:
            board[i]=n
            search()
            board[i]=0
    search()
    return solutions_found

def seeded_mines(length, percent, first):
    # Test the finite placement algorithm against a fixed random stream.
    r,c=divmod(first,length)
    excluded={y*length+x for y in range(max(0,r-1),min(length,r+2))
              for x in range(max(0,c-1),min(length,c+2))}
    pool=[i for i in range(length*length) if i not in excluded]
    for i in range(len(pool)-1,0,-1):
        j=int(.5*(i+1));pool[i],pool[j]=pool[j],pool[i]
    return set(pool[:length*length*percent//100])

with tempfile.TemporaryDirectory(prefix='rp-puzzles-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db', SECRET_KEY='puzzles-browser-test-only',
                      SESSION_COOKIE_SECURE='false', DISABLE_CAMERAS='1', UPLOAD_FOLDER=tmp,
                      ADMIN_USERNAME='', ADMIN_PASSWORD='', PRINTER_TYPE='file', PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,GameSession
    assert app.config['SQLALCHEMY_DATABASE_URI'] == 'sqlite:///'+tmp+'/test.db'
    with app.app_context():
        db.create_all()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):
                kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs)
            ctx=browser.new_context(viewport={'width':320,'height':750},has_touch=True,is_mobile=True)
            ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
            page=ctx.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/sudoku')
            cells=page.locator('#board .cell');expect(cells).to_have_count(81)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            for level in ('easy','medium','hard'):
                page.locator('#difficulty').select_option(level)
                puzzle=cells.evaluate_all("(nodes)=>nodes.map(n=>n.classList.contains('given')?Number(n.textContent):0)")
                candidates=solutions(puzzle[:]);assert len(candidates)==1,(level,puzzle)
            solution=candidates[0]; first=puzzle.index(0)
            cells.nth(first).tap()
            page.locator('#notesBtn').tap()
            page.locator('#numbers .num-btn').nth(1).tap()
            expect(cells.nth(first).locator('.notes')).to_contain_text('2')
            page.locator('#undoBtn').tap();expect(cells.nth(first).locator('.notes')).to_have_count(0)
            page.locator('#notesBtn').tap()
            cells.nth(first).click()
            cells.nth(first).press(str(solution[first]))
            expect(cells.nth(first)).to_have_text(str(solution[first]))
            page.locator('#pauseBtn').tap();expect(page.locator('#board')).to_have_class('paused')
            expect(page.locator('#numbers .num-btn').first).to_be_disabled()
            page.locator('#pauseBtn').tap()
            page.locator('#clearBtn').tap();expect(cells.nth(first)).to_have_text('')
            # A repeated value is exposed and not mistaken for completion.
            for j,v in enumerate(puzzle):
                if v and j//9==first//9:
                    page.locator('#numbers .num-btn').nth(v-1).tap()
                    expect(cells.nth(first)).to_have_class(re.compile('conflict'))
                    page.locator('#clearBtn').tap();break
            for i,v in enumerate(puzzle):
                if not v:
                    cells.nth(i).click();cells.nth(i).press(str(solution[i]))
            expect(page.locator('#status')).to_contain_text('Судоку решено')
            expect(page.locator('#cellsFilled')).to_have_text('81/81')
            expect(page.locator('#restartBtn')).to_be_enabled()
            page.locator('#restartBtn').tap()
            expect(page.locator('#timerDisplay')).to_have_text('0:00')
            # Saper first click is safe. Check flag mode, actual flood, deterministic board,
            # full completion, and loss after exactly 3 trap hits.
            page.add_init_script('Math.random=()=>0.5')
            page.goto(base+'/saper')
            grid=page.locator('#grid-container .cell')
            page.locator('#difficulty-select').select_option('hard')
            expect(grid).to_have_count(256)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('#difficulty-select').select_option('easy')
            expect(grid).to_have_count(64)
            # Real long-press must toggle one flag, not open or toggle the cell twice.
            target=grid.nth(1).bounding_box(); assert target
            x=target['x']+target['width']/2; y=target['y']+target['height']/2
            cdp=ctx.new_cdp_session(page)
            cdp.send('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[{'x':x,'y':y}]})
            page.wait_for_timeout(600)
            cdp.send('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
            expect(page.locator('#flytrap-counter')).to_have_text('1/6')
            expect(grid.nth(1)).to_have_class(re.compile('flagged'))
            assert page.locator('#grid-container .revealed').count()==0
            grid.nth(1).press('f');expect(page.locator('#flytrap-counter')).to_have_text('0/6')
            page.locator('#flag-mode').tap();grid.nth(1).tap()
            expect(page.locator('#flytrap-counter')).to_have_text('1/6')
            grid.nth(1).tap();expect(page.locator('#flytrap-counter')).to_have_text('0/6')
            page.locator('#flag-mode').tap();grid.nth(0).tap()
            expect(page.locator('#health-display')).to_have_text('3')
            assert page.locator('#grid-container .revealed').count()>4
            mines=seeded_mines(8,10,0)
            for i in range(64):
                if i not in mines and 'revealed' not in (grid.nth(i).get_attribute('class') or ''):
                    grid.nth(i).click()
            expect(page.locator('#game-status')).to_contain_text('Победа')
            page.locator('#reset-game').tap();grid.nth(0).tap()
            for life,i in enumerate(sorted(mines)[:3]):
                grid.nth(i).click()
                expect(page.locator('#health-display')).to_have_text(str(2-life))
            expect(page.locator('#game-status')).to_contain_text('Игра окончена')
            assert not errors,errors
            # At least one real session for each game was recorded.
            page.wait_for_timeout(500)
            with app.app_context():
                for game in ('sudoku','saper'):
                    assert GameSession.query.filter(GameSession.game_id==game,GameSession.end_time.is_not(None)).count()>=1,game
            browser.close()
            print('PASS: Sudoku 3 unique difficulties, notes/undo, keyboard, pause, win and new game; Saper mobile, flag mode, safe first move, flood, win and 3-hit loss; telemetry.')
    finally:
        server.shutdown();thread.join(timeout=3)
