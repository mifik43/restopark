"""Racing controls, pause and collision in Chromium on an isolated database."""
import os
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

with arcade_server() as (base,sessions):
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
        for mobile in (True,False):
            ctx=browser.new_context(viewport={'width':393,'height':852} if mobile else {'width':1280,'height':800},
                                    has_touch=mobile,is_mobile=mobile)
            ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
            page=ctx.new_page();errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.add_init_script('Math.random=()=>.5')
            page.goto(base+'/racing')
            expect(page.locator('#overlayTitle')).to_have_text('Готов к старту?')
            before=len(sessions('racing'))
            with page.expect_response('**/api/game/start') as started:
                page.locator('#playButton').click()
            assert started.value.ok
            expect(page.locator('#scoreDisplay')).not_to_have_text('0')
            page.locator('#pauseButton').click()
            paused=page.locator('#scoreDisplay').inner_text()
            page.wait_for_timeout(300)
            expect(page.locator('#scoreDisplay')).to_have_text(paused)
            page.locator('#playButton').click()
            page.keyboard.down('ArrowLeft');page.wait_for_timeout(360);page.keyboard.up('ArrowLeft')
            assert page.evaluate("""() => {let c=document.querySelector('canvas').getContext('2d');let left=c.getImageData(65,540,95,40).data;let center=c.getImageData(180,540,40,40).data;let red=x=>Array.from({length:x.length/4},(_,i)=>x.slice(i*4,i*4+3)).some(([r,g,b])=>r>180&&g<130&&b<130);return red(left)&&!red(center)}""")
            if mobile:
                box=page.locator('#gameCanvas').bounding_box()
                page.touchscreen.tap(box['x']+box['width']*.85,box['y']+box['height']*.8)
                page.wait_for_timeout(600)
                assert page.evaluate("""() => {let c=document.querySelector('canvas').getContext('2d').getImageData(310,540,65,40).data;return Array.from({length:c.length/4},(_,i)=>c.slice(i*4,i*4+3)).some(([r,g,b])=>r>180&&g<130&&b<130)}""")
            with page.expect_response('**/api/game/start') as restarted:
                page.locator('#restartButton').click()
            assert restarted.value.ok
            rows=sessions('racing')
            assert len(rows)==before+2 and rows[-2][2] and not rows[-1][2],rows
            assert int(page.evaluate("localStorage.getItem('racingHighScore')"))>0
            with page.expect_response('**/api/game/end',timeout=12000) as closed:
                expect(page.locator('#overlayTitle')).to_have_text('Авария!',timeout=10000)
            assert closed.value.ok
            assert int(page.locator('#bestDisplay').inner_text())>=int(page.locator('#scoreDisplay').inner_text())
            assert sessions('racing')[-1][2]
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors,errors
            ctx.close()
        browser.close()
        print('PASS: Racing mobile + desktop, steering, pause, collision, restart, retained record, real telemetry.')
