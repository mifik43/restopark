"""Real guest menu/kiosk regression with a synthetic editable category hierarchy."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-menu-categories-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db', SECRET_KEY='browser-tests-only',
                      SESSION_COOKIE_SECURE='false', UPLOAD_FOLDER=tmp, ADMIN_USERNAME='', ADMIN_PASSWORD='',
                      DISABLE_CAMERAS='1', ALLOW_UNASSIGNED_GUEST_ORDERS='true', PUBLIC_BASE_URL='')
    from app import app
    from models import db, Category, MenuItem

    with app.app_context():
        db.create_all()
        root = Category(name='Кухня', slug='food', order=1)
        child = Category(name='Горячее', slug='hot', parent=root, order=1)
        deep = Category(name='Гарниры', slug='sides', parent=child, order=1)
        plain = Category(name='Десерты', slug='desserts', order=2)
        empty = Category(name='Пустой раздел', slug='empty', parent=root, order=0)
        db.session.add_all([root, child, deep, plain, empty]); db.session.flush()
        for cat, name in [(root, 'Входное блюдо'), (child, 'Горячее блюдо'),
                          (deep, 'Гарнир блюда'), (plain, 'Десерт блюда')]:
            db.session.add(MenuItem(name=name, price=100, category_id=cat.id, is_available=True))
        db.session.add(MenuItem(name='Скрытое блюдо', price=100, category_id=deep.id, is_available=False))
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
            for width in (320, 390, 1100):
                for path in ('/menu', '/kiosk/guest'):
                    context = browser.new_context(viewport={'width': width, 'height': 820})
                    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                    page = context.new_page()
                    errors = []
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(base+path)
                    print(f'{width} {path}: rendered dishes = {page.locator(".card-title").all_text_contents()}', flush=True)
                    expect(page.get_by_text('Входное блюдо', exact=True)).to_be_visible(timeout=2000)
                    expect(page.locator('#category-food .category-title')).to_contain_text('3 позиций')
                    expect(page.get_by_role('button', name='Кухня', exact=True)).to_have_attribute('aria-pressed','true')
                    page.get_by_role('button', name='Горячее', exact=True).click()
                    expect(page.get_by_text('Горячее блюдо', exact=True)).to_be_visible()
                    expect(page.get_by_role('button', name='Горячее', exact=True)).to_have_attribute('aria-pressed','true')
                    page.get_by_role('button', name='Горячее / Гарниры', exact=True).click()
                    expect(page.get_by_text('Гарнир блюда', exact=True)).to_be_visible()
                    expect(page.get_by_text('Скрытое блюдо', exact=True)).to_have_count(0)
                    expect(page.get_by_role('button', name='Пустой раздел', exact=True)).to_have_count(0)
                    expect(page.get_by_role('button', name='Горячее / Гарниры', exact=True)).to_have_attribute('aria-pressed','true')
                    expect(page.get_by_text('Входное блюдо', exact=True)).not_to_be_visible()
                    expect(page.get_by_text('Горячее блюдо', exact=True)).not_to_be_visible()
                    assert page.locator('#category-food .card-title').count() == 3
                    if path == '/menu':
                        page.locator('.menu-card').filter(has_text='Гарнир блюда').get_by_role('button', name='В корзину').click()
                        page.locator('#cartIcon').click()
                        expect(page.locator('#cartModal')).to_contain_text('Гарнир блюда')
                        page.locator('#closeCartBtn').click()
                    if width < 769 and path == '/menu':
                        page.locator('#mobileMenuBtn').click()
                        page.locator('#mobileCategories').get_by_text('Десерты', exact=True).click()
                    else:
                        page.locator('#categoryNav').get_by_text('Десерты', exact=True).click()
                    expect(page.get_by_text('Десерт блюда', exact=True)).to_be_visible()
                    assert not errors, errors
                    context.close()
            browser.close()
            print('PASS: all available direct/nested dishes, count, tab switching and guest cart on mobile/desktop menu and kiosk.')
    finally:
        server.shutdown(); thread.join(timeout=3)
