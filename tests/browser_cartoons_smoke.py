"""Browser regression for two locally rendered, silent original cartoon stories on the real Flask app."""
import os
import time
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

def main():
    with arcade_server() as (base,sessions), sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None, args=['--no-sandbox'])
        context = browser.new_context(viewport={'width':320,'height':660}, has_touch=True, is_mobile=True, reduced_motion='reduce')
        errors = []; blocked = []; console_errors = []
        context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else (blocked.append(route.request.url), route.abort()))
        assert sessions()==[]
        page = context.new_page()
        page.add_init_script("window.cspViolations=[];document.addEventListener('securitypolicyviolation',e=>window.cspViolations.push(e.violatedDirective))")
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('console', lambda message: console_errors.append(message.text) if message.type=='error' else None)
        response = page.goto(base+'/cartoons')
        assert response.status == 200
        assert "connect-src 'none'" in response.headers.get('content-security-policy','')
        expect(page.locator('.episode-card')).to_have_count(2)
        expect(page.locator('#episodeTitle')).to_have_text('Листри и маленький сад')
        expect(page.locator('#totalTime')).to_have_text('0:44')
        expect(page.locator('#filmCaption')).to_contain_text('облачко Листри')
        assert page.locator('#filmSeek').get_attribute('max')=='44'
        page.wait_for_timeout(350)
        assert page.locator('#filmSeek').input_value()=='0','no autoplay'
        def frame():
            return page.locator('#filmCanvas').evaluate('c=>c.toDataURL()')
        def t():
            return float(page.locator('#filmSeek').input_value())
        def wait_time(predicate, seconds=4):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if predicate(t()): return
                page.wait_for_timeout(40)
            raise AssertionError(f'Unexpected playback time: {t()}')
        def scrub(value):
            page.locator('#filmSeek').evaluate('(e,v)=>{e.value=v;e.dispatchEvent(new Event("input",{bubbles:true}))}',value)
        initial = frame()
        page.locator('#playPause').tap()
        wait_time(lambda value: value>0.2)
        assert frame()!=initial,'real animated frame changed'
        page.locator('#playPause').tap()
        elapsed = t(); paused_frame=frame()
        page.wait_for_timeout(400)
        assert t()==elapsed and frame()==paused_frame
        scrub(18); expect(page.locator('#filmCaption')).to_contain_text('полило')
        rain_frame=frame(); assert rain_frame!=initial
        scrub(32); expect(page.locator('#filmCaption')).to_contain_text('цветок')
        assert frame()!=rain_frame
        scrub(44); expect(page.locator('#playPause')).to_contain_text('Ещё раз')
        expect(page.locator('#filmCaption')).to_contain_text('радуга')
        page.locator('#replayFilm').tap()
        wait_time(lambda value: 0<value<3)
        page.locator('#episodeStar').tap()
        expect(page.locator('#episodeTitle')).to_have_text('Фонарик и потерянная звёздочка')
        expect(page.locator('#totalTime')).to_have_text('0:47')
        expect(page.locator('#episodeStar')).to_have_attribute('aria-pressed','true')
        expect(page.locator('#episodeGarden')).to_have_attribute('aria-pressed','false')
        assert t()==0
        second_initial=frame(); assert second_initial!=initial
        scrub(17); expect(page.locator('#filmCaption')).to_contain_text('осветил')
        assert frame()!=second_initial
        scrub(39);expect(page.locator('#filmCaption')).to_contain_text('взлетела')
        # Play near end, ensuring it actually ends with the final caption without looping.
        scrub(46.4);page.locator('#playPause').tap()
        expect(page.locator('#playPause')).to_contain_text('Ещё раз',timeout=3000)
        expect(page.locator('#filmCaption')).to_contain_text('огоньки')
        assert page.locator('#filmSeek').input_value()=='47'
        page.locator('#playPause').tap()
        wait_time(lambda value: value>0)
        # A hidden-page event must stop timing; nothing restarts automatically.
        page.evaluate("Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.locator('#playPause')).to_contain_text('Смотреть')
        elapsed=t();page.wait_for_timeout(300);assert t()==elapsed
        page.evaluate("delete document.hidden;document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_timeout(200);assert t()==elapsed
        page.locator('.transcript summary').tap()
        expect(page.locator('#storyText li')).to_have_count(6)
        for width,height in ((280,640),(320,660),(390,844),(844,390),(1280,900)):
            page.set_viewport_size({'width':width,'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(width,height)
            assert page.locator('#filmCanvas').bounding_box()['width']>180
            assert page.locator('#playPause').bounding_box()['height']>=44
        # The page must never attempt a remote dependency or audio download.
        assert not errors,errors
        assert not blocked,blocked
        assert not console_errors,console_errors
        assert not page.evaluate('window.cspViolations'),page.evaluate('window.cspViolations')
        assert page.locator('audio,video,iframe').count()==0
        assert page.locator('a[href="/games"]').count()==1
        assert sessions()==[], 'cartoons must not create game telemetry'
        browser.close()
        print('PASS: two animated cartoons, real frames/scene transitions, no autoplay/network/audio, seek, play/pause, natural ending, replay, story switch, hidden-tab pause, 280–1280 px.')

if __name__ == '__main__':
    main()
