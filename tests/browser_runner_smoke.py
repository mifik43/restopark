"""Real Chromium checks against the actual runner template and shared script."""
from pathlib import Path
from threading import Thread
import os
from flask import Flask, render_template, request, jsonify
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
app=Flask(__name__,template_folder=str(ROOT/'templates'),static_folder=str(ROOT/'static'))
events=[]
@app.get('/games')
def games_page():
    return 'Games'
@app.get('/game-3d')
def runner():
    return render_template('game-3d.html')
@app.post('/api/game/start')
def start():
    events.append(('start',request.json['game_id']))
    return jsonify(session_id=len(events))
@app.post('/api/game/end')
def end():
    events.append(('end',request.json['session_id']))
    return jsonify(status='ok')

server=make_server('127.0.0.1',0,app)
thread=Thread(target=server.serve_forever,daemon=True);thread.start()
url=f'http://127.0.0.1:{server.server_port}/game-3d'
try:
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
        for size in ({'width':1024,'height':768},{'width':360,'height':640}):
            mobile=size['width']<400
            context=browser.new_context(viewport=size,has_touch=mobile,is_mobile=mobile)
            page=context.new_page()
            errors=[];blocked=[]
            page.on('pageerror',lambda error: errors.append(str(error)))
            page.route('**/*',lambda route: route.continue_() if route.request.url.startswith(url.rsplit('/',1)[0]) else (blocked.append(route.request.url),route.abort()))
            page.add_init_script('Math.random=()=>.9')
            page.goto(url)
            assert page.locator('#gameOverlay').is_visible()
            assert page.locator('#scoreSpan').inner_text()=='0'
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            assert page.locator('#runnerCanvas').bounding_box()['width']<=size['width']
            controls_box=page.locator('.controls').bounding_box()
            assert controls_box['y']+controls_box['height']<=size['height'],controls_box
            count=len(events)
            page.wait_for_timeout(120)
            assert len(events)==count
            page.locator('[data-game-start]').click()
            page.wait_for_function("document.getElementById('scoreSpan').textContent !== '0'")
            for action in ('left','right','jump','slide'):
                if mobile: page.locator(f'[data-action="{action}"]').tap()
                else: page.keyboard.press({'left':'ArrowLeft','right':'ArrowRight','jump':'ArrowUp','slide':'ArrowDown'}[action])
            page.locator('#pauseButton').click()
            assert page.locator('#overlayTitle').inner_text()=='Пауза'
            score=page.locator('#scoreSpan').inner_text()
            page.wait_for_timeout(200)
            assert page.locator('#scoreSpan').inner_text()==score
            page.locator('[data-game-start]').click()
            page.wait_for_function("document.getElementById('scoreSpan').textContent !== " + repr(score))
            page.evaluate("Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'))")
            assert page.locator('#overlayTitle').inner_text()=='Пауза'
            with page.expect_response('**/api/game/start') as response:
                page.locator('#restartButton').click()
            assert response.value.ok
            page.wait_for_function("document.getElementById('scoreSpan').textContent !== '0'")
            # New start did not clear the local accumulated record.
            assert int(page.locator('#bestSpan').inner_text())>=int(score)
            assert not page.locator('#gameOverlay').is_visible()
            with page.expect_response('**/api/game/end') as response:
                page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
            assert response.value.ok
            assert not errors,errors
            assert not blocked,blocked
            assert events[count][0]=='start' and events[count][1]=='game-3d',events
            context.close()
            print('runner desktop' if not mobile else 'runner mobile', 'PASS')
        # Render the full day/forest/night route on a genuinely small phone
        # under an installed browser clock. Rendering uses the actual canvas,
        # and reduced-motion suppresses decorative movement, not game time.
        context=browser.new_context(viewport={'width':320,'height':568},has_touch=True,is_mobile=True,reduced_motion='reduce')
        page=context.new_page();errors=[];blocked=[]
        page.on('pageerror',lambda error: errors.append(str(error)))
        page.route('**/*',lambda route: route.continue_() if route.request.url.startswith(url.rsplit('/',1)[0]) else (blocked.append(route.request.url),route.abort()))
        page.add_init_script('Math.random=()=>.9')
        page.clock.install()
        page.goto(url)
        assert page.locator('#routeName').inner_text()=='Солнечная деревня'
        assert page.locator('#routeProgress').evaluate('(p)=>p.value')==0
        count=len(events)
        page.locator('#startButton').tap()
        page.clock.run_for(800)
        canvas=page.locator('#runnerCanvas')
        day=canvas.evaluate('(c)=>c.toDataURL()')
        assert page.locator('#routeProgress').evaluate('(p)=>p.value')>0
        page.clock.run_for(9600)
        assert page.locator('#routeName').inner_text()=='Медовый лес'
        forest=canvas.evaluate('(c)=>c.toDataURL()')
        assert forest!=day
        assert 'Новый этап' in page.locator('#worldEvent').inner_text()
        page.locator('#pauseButton').tap()
        paused=canvas.evaluate('(c)=>c.toDataURL()')
        progress=page.locator('#routeProgress').evaluate('(p)=>p.value')
        page.clock.run_for(1200)
        assert canvas.evaluate('(c)=>c.toDataURL()')==paused
        assert page.locator('#routeProgress').evaluate('(p)=>p.value')==progress
        page.locator('#startButton').tap()
        page.clock.run_for(10100)
        assert page.locator('#routeName').inner_text()=='Долина фонариков'
        assert canvas.evaluate('(c)=>c.toDataURL()') not in (day,forest)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        controls_box=page.locator('.controls').bounding_box()
        assert controls_box['y']+controls_box['height']<=568
        with page.expect_response('**/api/game/end') as response:
            page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
        assert response.value.ok
        assert events[count][0]=='start' and events[count][1]=='game-3d'
        assert not errors,errors
        assert not blocked,blocked
        context.close()
        # A smaller mobile viewport keeps all four touch inputs reachable.
        context=browser.new_context(viewport={'width':280,'height':568},has_touch=True,is_mobile=True)
        page=context.new_page();page.goto(url)
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        controls_box=page.locator('.controls').bounding_box()
        assert controls_box['y']+controls_box['height']<=568
        # Offline telemetry failures must not stop or falsely finish a run.
        errors=[];page.on('pageerror',lambda error: errors.append(str(error)))
        page.route('**/api/game/**',lambda route:route.abort())
        page.locator('#startButton').tap()
        page.wait_for_function("document.getElementById('scoreSpan').textContent !== '0'")
        assert not page.locator('#gameOverlay').is_visible()
        assert not errors,errors
        context.close()
        print('runner route preview, reduced motion, narrow touch layout, checkpoint feedback and offline telemetry PASS')
        browser.close()
    assert [row[0] for row in events]==['start','end','start','end']*2+['start','end'],events
finally:
    server.shutdown();thread.join(timeout=2)
