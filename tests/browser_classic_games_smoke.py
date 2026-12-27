"""Real mobile/keyboard regression of the classic games on a temporary SQLite fixture."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

with tempfile.TemporaryDirectory(prefix='rp-classic-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db', SECRET_KEY='browser-tests-only',
                      SESSION_COOKIE_SECURE='false', DISABLE_CAMERAS='true', UPLOAD_FOLDER=tmp,
                      ADMIN_USERNAME='', ADMIN_PASSWORD='', PRINTER_TYPE='file',
                      PRINTER_FILE_PATH=tmp+'/test-receipt.bin')
    from app import app
    from models import db
    with app.app_context():
        db.create_all()
    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs = {'headless': True, 'args': ['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):
                kwargs['executable_path'] = os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser = p.chromium.launch(**kwargs)
            context = browser.new_context(viewport={'width': 320, 'height': 640}, has_touch=True, is_mobile=True)
            context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else route.abort())
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            # Food directly in front of the snake, deterministic first step.
            page.add_init_script('Math.random = () => 208.1 / 397;')
            page.goto(base+'/games')
            page.locator('a[href="/snake"]').click()
            expect(page.locator('#gameStatus')).to_contain_text('Готовы')
            expect(page.locator('[data-direction="up"]')).to_be_disabled()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('[data-game-start]').tap()
            expect(page.locator('#scoreDisplay')).not_to_have_text('0', timeout=2000)
            page.locator('#pauseBtn').tap()
            expect(page.locator('#gameStatus')).to_contain_text('Пауза')
            image = page.locator('#gameCanvas').evaluate('c => c.toDataURL()')
            page.wait_for_timeout(400)
            assert page.locator('#gameCanvas').evaluate('c => c.toDataURL()') == image
            page.locator('#pauseBtn').tap()
            page.locator('[data-direction="up"]').tap()
            page.keyboard.press('ArrowLeft')
            page.keyboard.press('p')
            expect(page.locator('#gameStatus')).to_contain_text('Пауза')
            page.locator('[data-game-start]').tap()
            # No input; wall collision is displayed permanently, no timer left running.
            expect(page.locator('#gameStatus')).to_contain_text('Игра окончена', timeout=6000)
            expect(page.locator('#pauseBtn')).to_be_disabled()
            expect(page.locator('#bestDisplay')).not_to_have_text('0')
            page.reload()
            expect(page.locator('#bestDisplay')).not_to_have_text('0')
            page.get_by_role('link', name='Все игры').click()
            page.locator('a[href="/tetris"]').click()
            expect(page.locator('#gameStatus')).to_contain_text('Готовы')
            # Canvas, preview and every touch button must fit the actual viewport.
            for width,height in ((280,640),(320,640),(320,750),(390,844),(844,390)):
                page.set_viewport_size({'width':width,'height':height})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(width,height)
                assert page.locator('#gameCanvas').bounding_box()['width'] > 100
                assert page.locator('#hardDropBtn').bounding_box()['width'] >= 38
            page.set_viewport_size({'width':320,'height':640})
            page.locator('[data-game-start]').tap()
            page.locator('#moveLeft').tap()
            page.locator('#rotateBtn').tap()
            page.locator('#softDropBtn').tap()
            page.locator('#hardDropBtn').tap()
            expect(page.locator('#scoreDisplay')).not_to_have_text('0')
            first_score = int(page.locator('#scoreDisplay').inner_text())
            page.keyboard.press('p')
            expect(page.locator('#gameStatus')).to_contain_text('Пауза')
            image = page.locator('#gameCanvas').evaluate('c => c.toDataURL()')
            page.wait_for_timeout(800)
            assert page.locator('#gameCanvas').evaluate('c => c.toDataURL()') == image
            page.locator('#pauseBtn').tap()
            page.keyboard.press('ArrowRight')
            page.keyboard.press('Space')
            assert int(page.locator('#scoreDisplay').inner_text()) > first_score
            for _ in range(25):
                if page.locator('#hardDropBtn').is_disabled():
                    break
                page.locator('#hardDropBtn').tap()
            expect(page.locator('#gameStatus')).to_contain_text('Игра окончена')
            expect(page.locator('#hardDropBtn')).to_be_disabled()
            page.locator('[data-game-start]').tap()
            expect(page.locator('#scoreDisplay')).to_have_text('0')
            expect(page.locator('#linesDisplay')).to_have_text('0')
            page.reload()
            expect(page.locator('#bestDisplay')).not_to_have_text('0')
            assert not errors, errors
            context.close()
            browser.close()
            print('PASS: Snake and Tetris real 320px touch/keyboard, start, pause, finish, restart, record persistence, navigation and no errors.')
    finally:
        server.shutdown()
        thread.join(timeout=3)
