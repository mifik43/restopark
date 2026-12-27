"""Browser regression for the original mini-season through RestoPark's real Flask app."""
import os
import time
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

def main():
    key = 'restopark.cartoonSeason1.v1'
    with arcade_server() as (base,sessions), sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None, args=['--no-sandbox'])
        context = browser.new_context(viewport={'width':320,'height':660}, has_touch=True, is_mobile=True, reduced_motion='reduce')
        errors=[];blocked=[];console_errors=[]
        context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else (blocked.append(route.request.url),route.abort()))
        page=context.new_page()
        page.add_init_script("window.cspViolations=[];document.addEventListener('securitypolicyviolation',e=>window.cspViolations.push(e.violatedDirective))")
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('console',lambda message:console_errors.append(message.text) if message.type=='error' else None)
        response=page.goto(base+'/cartoons')
        assert response.status==200 and "connect-src 'none'" in response.headers.get('content-security-policy','')
        expect(page.locator('.episode-card')).to_have_count(2)
        expect(page.locator('.season-card')).to_have_count(3)
        expect(page.locator('#seasonNav')).to_be_hidden()
        assert sessions()==[]
        def pos(): return float(page.locator('#filmSeek').input_value())
        def scrub(value): page.locator('#filmSeek').evaluate('(e,v)=>{e.value=v;e.dispatchEvent(new Event("input",{bubbles:true}))}',value)
        def frame(): return page.locator('#filmCanvas').evaluate('c=>c.toDataURL()')
        def wait_time(predicate, seconds=4):
            deadline=time.monotonic()+seconds
            while time.monotonic()<deadline:
                if predicate(pos()):return
                page.wait_for_timeout(40)
            raise AssertionError(f'Unexpected playback time: {pos()}')
        def paused_at(value):
            assert abs(pos()-value)<.11,(pos(),value)
            page.wait_for_timeout(220)
            assert abs(pos()-value)<.11,'no autoplay/resume'
        def state():return page.evaluate('(k)=>JSON.parse(localStorage.getItem(k))',key)
        episodes=(
            ('episodeIslandLetter','Письмо от моря',54,[8,17,29,39,48],['лодочку','веточка','письмо','тропинку','спасена']),
            ('episodeIslandBridge','Мостик для друга',57,[9,20,30,41,51],['ручеёк','дощечки','мостик','перешёл','маяк']),
            ('episodeIslandLight','Свет на острове',61,[10,21,33,45,55],['камешек','песка','башня','лодочке','сезона']),
        )
        for idx,(card,title,duration,markers,phrases) in enumerate(episodes):
            page.locator('#'+card).tap()
            expect(page.locator('#episodeTitle')).to_have_text(title)
            expect(page.locator('#'+card)).to_have_attribute('aria-pressed','true')
            expect(page.locator('#seasonPosition')).to_have_text('Серия '+str(idx+1)+' из 3')
            assert page.locator('#filmSeek').get_attribute('max')==str(duration)
            assert page.locator('#previousEpisode').is_disabled()==(idx==0)
            assert page.locator('#nextEpisode').is_disabled()==(idx==2)
            paused_at(0)
            first=frame()
            page.locator('#playPause').tap()
            wait_time(lambda value:value>0.3)
            assert frame()!=first, 'actual artwork changes with playback'
            page.locator('#playPause').tap()
            frames=[first]
            for marker,phrase in zip(markers,phrases):
                scrub(marker+2)
                expect(page.locator('#filmCaption')).to_contain_text(phrase)
                frames.append(frame())
            assert len(set(frames))==6,'distinct narrative scenes'
            scrub(duration-.4)
            page.locator('#playPause').tap()
            expect(page.locator('#playPause')).to_contain_text('Ещё раз',timeout=3000)
            paused_at(duration)
            expect(page.locator('#seasonProgressSummary')).to_have_text(str(idx+1)+' из 3 просмотрено')
            assert state()['completed'][page.locator('#'+card).get_attribute('data-episode')] is True
            if idx<2:
                page.locator('#nextEpisode').tap()
                expect(page.locator('#episodeTitle')).to_have_text(episodes[idx+1][1])
                paused_at(0)
        expect(page.locator('#playerStatus')).to_contain_text('первого сезона')
        expect(page.locator('#nextEpisode')).to_be_disabled()
        page.locator('#previousEpisode').tap()
        expect(page.locator('#episodeTitle')).to_have_text(episodes[1][1]);paused_at(57)
        # Rewatch from a seek point preserves completion, even after navigating away.
        scrub(24.4);page.reload()
        expect(page.locator('#episodeTitle')).to_have_text('Мостик для друга');paused_at(24.4)
        expect(page.locator('#seasonProgressSummary')).to_have_text('3 из 3 просмотрено')
        assert set(state())=={'last','positions','completed'}
        assert set(state()['positions'])=={'island-letter','island-bridge','island-light'}
        expect(page.locator('#episodeIslandBridge .series-progress-text')).to_contain_text('Повтор 0:24')
        page.locator('#episodeGarden').tap()
        expect(page.locator('#seasonNav')).to_be_hidden()
        page.locator('#resumeSeason').tap()
        expect(page.locator('#episodeTitle')).to_have_text('Мостик для друга');paused_at(24.4)
        page.locator('#nextEpisode').tap()
        expect(page.locator('#episodeTitle')).to_have_text('Свет на острове');paused_at(61)
        # The old stories and the season keep separate navigation and local state.
        page.locator('#episodeStar').tap();expect(page.locator('#seasonNav')).to_be_hidden();paused_at(0)
        for width,height in ((280,640),(320,660),(390,844),(844,390),(1280,900)):
            page.set_viewport_size({'width':width,'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(width,height)
        assert not errors,errors
        assert not blocked,blocked
        assert not console_errors,console_errors
        assert not page.evaluate('window.cspViolations')
        # Corrupt/unavailable persistent storage is optional and cannot break playback.
        page.evaluate('(k)=>localStorage.setItem(k,"not JSON")',key);page.reload()
        expect(page.locator('#episodeTitle')).to_have_text('Листри и маленький сад')
        context2=browser.new_context()
        context2.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
        page2=context2.new_page()
        page2.add_init_script("Storage.prototype.setItem=function(){throw new DOMException('Denied','SecurityError')};")
        page2.on('pageerror',lambda e:errors.append(str(e)))
        page2.goto(base+'/cartoons')
        page2.locator('#episodeIslandLetter').click()
        page2.locator('#playPause').click();page2.wait_for_timeout(400)
        assert float(page2.locator('#filmSeek').input_value())>0
        assert not errors,errors
        assert sessions()==[], 'cartoons never create game telemetry'
        browser.close()
        print('PASS: 3 original linked episodes, all 18 narrative scenes, local resume, completed state, no autoplay/network/audio, robust storage, responsive navigation and two older films preserved.')

if __name__=='__main__':main()
