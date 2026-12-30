"""Real narrow kiosk header/navigation regression using only synthetic menu data."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-kiosk-header-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db', SECRET_KEY='browser-tests-only',
                      SESSION_COOKIE_SECURE='false', UPLOAD_FOLDER=tmp, ADMIN_USERNAME='', ADMIN_PASSWORD='',
                      DISABLE_CAMERAS='1', ALLOW_UNASSIGNED_GUEST_ORDERS='true', PUBLIC_BASE_URL='')
    from app import app
    from models import db, Category, MenuItem

    with app.app_context():
        db.create_all()
        for i in range(1, 13):
            c = Category(name=f'Раздел {i}', slug=f'cat{i}', order=i)
            db.session.add(c); db.session.flush()
            db.session.add(MenuItem(name=f'Блюдо {i}', price=100, category_id=c.id, is_available=True))
        db.session.commit()

    server = make_server('127.0.0.1', 0, app, threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True); thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            executable = os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
            kwargs = {'headless': True, 'args': ['--no-sandbox']}
            if executable:
                kwargs['executable_path'] = executable
            browser = p.chromium.launch(**kwargs)
            for width in (320, 390, 600, 768, 1100):
                for path in ('/kiosk/guest', '/menu'):
                    context = browser.new_context(viewport={'width': width, 'height': 820})
                    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                    page = context.new_page()
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(base+path)
                    if width <= 768:
                        toggle = page.locator('#mobileMenuBtn')
                        expect(toggle).to_be_visible()
                        print(width, path, toggle.evaluate("""e => {
                          const r=e.getBoundingClientRect();
                          const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                          return {button:[r.x,r.y,r.width,r.height],hit:hit?.outerHTML.slice(0,140)};
                        }"""), flush=True)
                        if path == '/kiosk/guest':
                            rect = toggle.bounding_box()
                            assert rect['width'] >= 48 and rect['height'] >= 48, rect
                            assert toggle.evaluate("""e => {
                              const r=e.getBoundingClientRect();
                              return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
                            }""")
                        toggle.click(timeout=2000)
                        expect(page.locator('#mobileNav')).to_be_visible()
                        page.locator('#mobileCategories').get_by_text('Раздел 12', exact=True).click()
                        expect(page.locator('#mobileNav')).not_to_be_visible()
                    else:
                        expect(page.locator('#mobileMenuBtn')).not_to_be_visible()
                        page.locator('#categoryNav').get_by_text('Раздел 12', exact=True).click()
                    expect(page.get_by_text('Блюдо 12', exact=True)).to_be_visible()
                    if path == '/kiosk/guest':
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                        page.locator('#categoryNav').get_by_text('Раздел 1', exact=True).click()
                        expect(page.get_by_text('Блюдо 1', exact=True)).to_be_visible()
                    assert not errors, errors
                    context.close()
            browser.close()
            print('PASS: responsive kiosk and normal guest menu category navigation.')
    finally:
        server.shutdown(); thread.join(timeout=3)
