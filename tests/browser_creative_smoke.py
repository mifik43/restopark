"""Actual responsive creative workshop through RestoPark, with synthetic DB only."""
import os
import xml.etree.ElementTree as ET
from PIL import Image
from playwright.sync_api import sync_playwright, expect
from arcade_fixture import arcade_server

with arcade_server() as (base,sessions):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,
                                      args=['--no-sandbox'])
        context = browser.new_context(viewport={'width':280,'height':750},has_touch=True,is_mobile=True,
                                      accept_downloads=True)
        requested, writes, errors = [], [], []
        def check_route(route):
            if not route.request.url.startswith(base+'/'):
                requested.append(route.request.url); route.abort()
            else:
                if route.request.method != 'GET': writes.append((route.request.method,route.request.url))
                route.continue_()
        context.route('**/*',check_route)
        page=context.new_page()
        page.on('pageerror',lambda error: errors.append(str(error)))
        page.on('console',lambda message: errors.append(message.text) if message.type=='error' else None)
        page.goto(base+'/games')
        page.locator('a[href="/creative"]').click()
        expect(page.locator('h1')).to_have_text('Творческая мастерская')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        expect(page.locator('#pictures button')).to_have_count(4)
        expect(page.locator('#palette button')).to_have_count(13)
        def select_color(key):
            page.locator('#palette [data-color='+key+']').tap()
        def choose_picture(key):
            page.locator('[data-picture='+key+']').tap()
        # Real tap on a tomato; keyboard to fill background.
        tomato=page.locator('#drawing [data-name="Кружок томата 1"]')
        select_color('red'); tomato.tap(); expect(tomato).to_have_attribute('fill','#ec525c')
        bg=page.locator('#drawing [data-name="Фон"]')
        select_color('blue'); bg.press('Enter'); expect(bg).to_have_attribute('fill','#6095ec')
        expect(page.locator('#paintedCount')).to_contain_text('Раскрашено 2/')
        page.locator('#undoColor').tap(); expect(bg).to_have_attribute('fill','#ffffff')
        page.locator('#redoColor').tap(); expect(bg).to_have_attribute('fill','#6095ec')
        # All authored scenes render and preserve independent memory.
        for key in ('cat','balloon','rocket'):
            choose_picture(key)
            assert page.locator('#drawing [data-area]').count()>=10
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            bg.press('Space'); expect(bg).to_have_attribute('fill','#6095ec')
            select_color('white'); bg.press('Enter'); expect(bg).to_have_attribute('fill','#ffffff')
            select_color('blue')
        choose_picture('pizza')
        expect(tomato).to_have_attribute('fill','#ec525c')
        expect(bg).to_have_attribute('fill','#6095ec')
        page.locator('#resetDrawing').tap()
        expect(page.locator('#resetDialog')).to_be_visible()
        page.get_by_role('button',name='Нет',exact=True).tap()
        expect(bg).to_have_attribute('fill','#6095ec')
        page.locator('#resetDrawing').tap()
        page.locator('#resetDialog button[value=reset]').tap()
        expect(page.locator('#resetDialog')).to_be_hidden()
        expect(bg).to_have_attribute('fill','#ffffff')
        expect(tomato).to_have_attribute('fill','#ffffff')
        page.locator('#undoColor').tap(); expect(bg).to_have_attribute('fill','#6095ec')
        expect(tomato).to_have_attribute('fill','#ec525c')
        # Explicit local download, no persistence or server traffic.
        with page.expect_download() as downloaded:
            page.locator('#downloadSvg').tap()
        download=downloaded.value
        assert download.suggested_filename=='restopark-pizza.svg'
        svg=ET.parse(download.path()).getroot()
        assert svg.tag=='{http://www.w3.org/2000/svg}svg'
        assert not any('data-area' in part.attrib or 'tabindex' in part.attrib for part in svg.iter())
        assert not any(part.tag.endswith('script') for part in svg.iter())
        assert any(part.attrib.get('fill')=='#ec525c' for part in svg.iter())
        assert any(part.attrib.get('fill')=='#6095ec' for part in svg.iter())
        with page.expect_download() as downloaded:
            page.locator('#downloadPng').tap()
        download=downloaded.value
        assert download.suggested_filename=='restopark-pizza.png'
        with Image.open(download.path()) as image:
            assert image.format=='PNG' and image.size==(1200,960)
            assert image.convert('RGB').getpixel((18,18))==(96,149,236)
            assert image.convert('RGB').getpixel((471,333))==(236,82,92)
        page.set_viewport_size({'width':1100,'height':800})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.getenv('RESTO_CREATIVE_SCREENSHOT'):
            page.screenshot(path=os.environ['RESTO_CREATIVE_SCREENSHOT'],full_page=True)
        assert not errors,errors
        assert not requested,requested
        assert not writes,writes
        assert not sessions()
        page.locator('a[href="/games"]').click()
        expect(page.locator('a[href="/creative"]')).to_be_visible()
        browser.close()
        print('PASS: 4 original vector pictures, 13 colors, mobile/touch/keyboard, per-picture state, undo/redo/reset, valid SVG and PNG actual pixel colors; no external traffic or telemetry.')
