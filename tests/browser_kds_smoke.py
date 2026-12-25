"""Real browser KDS regression on a fresh synthetic SQLite DB (never live)."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-kds-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs);errors=[]
            def new_page(width=1100):
                ctx=browser.new_context(viewport={'width':width,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e: errors.append(str(e)));page.on('dialog',lambda d:d.accept());return page
            def staff(role,width=1100):
                page=new_page(width);page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state();return page
            def drop_reply(route):
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            admin=staff('admin');admin.goto(base+'/kds/settings')
            admin.locator('#stationName').fill('Hot');admin.locator('#newStation button').click();expect(admin.locator('#stations input[type=text]')).to_have_count(1)
            admin.locator('#stationName').fill('Bar');admin.locator('#newStation button').click();expect(admin.locator('#stations input[type=text]')).to_have_count(2)
            admin.get_by_label('Станция блюда Synthetic Soup').select_option(label='Hot')
            admin.get_by_role('button',name='Назначить станцию').click();expect(admin.locator('#message')).to_have_text('Сохранено.')
            admin.locator('summary').click();admin.get_by_role('button',name='Добавить группу').click()
            admin.get_by_label('Группа',exact=True).fill('Sauce');admin.get_by_label('Мин.',exact=True).fill('1')
            for label,price in [('Red','10'),('White','20')]:
                admin.get_by_role('button',name='Добавить вариант').click();admin.get_by_label('Вариант',exact=True).last.fill(label);admin.get_by_label('Доплата ₽',exact=True).last.fill(price)
            admin.get_by_role('button',name='Сохранить модификаторы').click();expect(admin.locator('#message')).to_have_text('Сохранено.')
            admin.goto(base+'/pos');admin.locator('#roomName').fill('Main');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main')
            admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableForm button').click();expect(admin.locator('.table')).to_have_count(1)
            admin.locator('.table').click();admin.get_by_role('button',name='Открыть счёт').click();admin.get_by_role('button',name='QR для гостя').click()
            qr=admin.get_by_role('textbox',name='Ссылка для гостя');expect(qr).to_be_visible()
            guest=new_page(390);guest.goto(qr.input_value());expect(guest).to_have_url(base+'/menu')
            def add_variants(page,selector):
                for label in ('Red','White'):
                    page.locator(selector).first.click();expect(page.locator('dialog')).to_be_visible()
                    expect(page.get_by_role('button',name='Добавить в заказ')).to_be_disabled()
                    page.locator('dialog').get_by_text(label,exact=False).click()
                    page.get_by_role('button',name='Добавить в заказ').click()
            add_variants(guest,'.add-to-cart');guest.locator('#cartIcon').click();expect(guest.locator('.cart-item')).to_have_count(2)
            guest.route('**/api/order/create',drop_reply,times=1);guest.locator('#checkoutBtn').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.reload();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            add_variants(admin,'#catalog button');admin.reload();expect(admin.locator('#basket')).to_contain_text('Red');expect(admin.locator('#basket')).to_contain_text('White');admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('2 заказов')
            kitchen=staff('kitchen');expect(kitchen.locator('.order-card')).to_have_count(2);kitchen.locator('#stationFilter').select_option(label='Hot')
            kitchen.get_by_role('button',name='Начать готовить').first.click();kitchen.get_by_role('button',name='Готово',exact=True).first.click()
            waiter=staff('waiter');waiter.goto(base+'/waiter');expect(waiter.locator('#readyOrders .order-card')).to_have_count(1);expect(waiter.locator('#cookingOrders .order-card')).to_have_count(2)
            waiter.locator('#readyOrders').get_by_role('button',name='Выдано').click();expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            kitchen.goto(base+'/kds/settings');expect(kitchen.locator('#newStation')).to_have_count(0);kitchen.get_by_role('button',name='В стоп-лист').click();expect(kitchen.get_by_role('button',name='Вернуть в меню')).to_be_visible();guest.reload();expect(guest.locator('.add-to-cart')).to_have_count(0)
            assert not errors,errors
            print('PASS: actual KDS browser station and modifier configuration, guest/POS variants and retry/reload, partial-ready waiter and stop-list.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
