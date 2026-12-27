"""Actual runner on the isolated Flask app: block scripts/external network,
accept duration telemetry only, game is playable when telemetry is denied."""
import os
from arcade_fixture import arcade_server
from playwright.sync_api import sync_playwright,expect

with arcade_server() as (base,sessions), sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
    page=browser.new_page(viewport={'width':360,'height':640})
    page.add_init_script("""(() => {
        Math.random=()=>.9;
        // Invalid local passport/record values cannot buy an achievement,
        // authorize a restaurant action or interrupt the game.
        try {
            localStorage.setItem('restopark:runner:route-stamps','999999');
            localStorage.setItem('restopark:runner:route-loops','Infinity');
            localStorage.setItem('restopark:runner:best','999999');
            localStorage.setItem('totalSkandiCoins','999999');
        } catch (_) {}
    })();""")
    foreign=[];api=[];errors=[]
    page.on('pageerror',lambda e: errors.append(str(e)))
    def observe(route):
        req=route.request
        if not req.url.startswith(base+'/'):
            foreign.append(req.url);route.abort();return
        if '/api/' in req.url:
            api.append((req.url.split(base)[1],req.post_data_json))
        route.continue_()
    page.route('**/*',observe)
    response=page.goto(base+'/game-3d')
    assert response.ok and "worker-src 'none'" in response.headers['content-security-policy']
    assert sessions()==[] and api==[]
    assert '0/3' in page.locator('#savedPassport').inner_text()
    assert '0/3' in page.locator('#passportCount').inner_text()
    assert page.locator('#scoreSpan').inner_text()=='0'
    assert page.locator('#bestSpan').inner_text()=='999999'
    # Script insertion is blocked by CSP, and an external resource never
    # reaches the route interceptor. This is not a request to a real target.
    page.evaluate("""() => {
        window.__injected=false;
        document.addEventListener('securitypolicyviolation',e=>{
            window.__violations=(window.__violations||[]).concat(e.violatedDirective);
        });
        const script=document.createElement('script');
        script.textContent='window.__injected=true';
        document.head.append(script);
        const style=document.createElement('style');style.textContent='body{background:rgb(255,0,255)!important}';
        document.head.append(style);
        const img=new Image(); img.src='https://invalid.invalid/pixel';
        document.body.append(img);
        const framed=document.createElement('iframe');framed.src='https://invalid.invalid/frame';
        document.body.append(framed);
    }""")
    for _ in range(50):
        if page.evaluate("Boolean(window.__violations && window.__violations.length>=3)"):
            break
        page.wait_for_timeout(20)
    else:
        raise AssertionError('Expected script/style/external resource CSP violations')
    assert page.evaluate('window.__injected') is False
    assert page.evaluate("getComputedStyle(document.body).backgroundColor")!='rgb(255, 0, 255)'
    assert foreign==[]
    page.evaluate("document.querySelectorAll('iframe,body > img').forEach(n=>n.remove())")
    # Local best and coins are not submitted as money, orders or scores.
    with page.expect_response('**/api/game/start') as started:
        page.locator('#startButton').click()
    assert started.value.ok
    expect(page.locator("#scoreSpan")).not_to_have_text("0",timeout=10000)
    assert 0<int(page.locator('#scoreSpan').inner_text())<999999
    assert '0/3' in page.locator('#passportCount').inner_text()
    assert api==[('/api/game/start',{'game_id':'game-3d'})],api
    own=sessions('game3d')[0]
    with page.expect_response('**/api/game/end') as ended:
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    assert ended.value.ok
    assert api[-1]==('/api/game/end',{'session_id':own[0]})
    assert sessions('game3d')==[(own[0],'game3d',True)]
    # When a server rejects telemetry (quota, outage), play still works.
    page.route('**/api/game/start',lambda route:route.fulfill(status=429,content_type='application/json',body='{}'))
    with page.expect_response('**/api/game/start') as rejected:
        page.locator('#restartButton').click()
    assert rejected.value.status==429
    expect(page.locator("#scoreSpan")).not_to_have_text("0",timeout=10000)
    assert page.locator('#gameOverlay').is_hidden()
    assert len(sessions('game3d'))==1
    assert foreign==[] and errors==[],(foreign,errors)
    browser.close()
print('Runner live CSP, same-origin duration only, no external traffic, rejected telemetry stays playable PASS')
