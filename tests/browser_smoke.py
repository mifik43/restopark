"""Optional real browser regression; always uses a temporary synthetic SQLite DB.
Run with `pip install playwright` then `playwright install chromium`.
Set PLAYWRIGHT_CHROMIUM_EXECUTABLE for an existing browser binary.
"""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-browser-fixture-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='browser-tests-only',SESSION_COOKIE_SECURE='false',
                      UPLOAD_FOLDER=tmp, ADMIN_USERNAME='', ADMIN_PASSWORD='', DISABLE_CAMERAS='1',ALLOW_UNASSIGNED_GUEST_ORDERS='true',PUBLIC_BASE_URL='',
                      PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/test-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import CashRegister,CashShift,db,Category,MenuItem,Order,OrderEvent,StaffUser
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all(); c=Category(name='Test',slug='test');db.session.add(c);db.session.flush()
        db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','cashier','kitchen','waiter'):
            db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.flush();actor=StaffUser.query.filter_by(role='admin').one();reg=CashRegister(name='Synthetic register',name_key='synthetic register',active=True);db.session.add(reg);db.session.flush()
        db.session.add(CashShift(register_id=reg.id,register_name=reg.name,opened_by_id=actor.id,opened_by_name=actor.username,opening_cash=0))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs);errors=[]
            def new_page():
                ctx=browser.new_context(viewport={'width':390,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e: errors.append(str(e)));return page
            def staff(role):
                page=new_page();page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state();return page
            guest=new_page();guest.goto(base+'/menu');guest.locator('.add-to-cart').first.click();guest.locator('#cartIcon').click()
            # Server commits the first request but the browser receives an error.
            def drop_reply(route):
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            guest.route('**/api/order/create',drop_reply,times=1)
            guest.locator('#checkoutBtn').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.reload();guest.locator('#cartIcon').click()
            expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            with app.app_context():assert Order.query.count()==1; first=Order.query.one().order_number
            guest.locator('#checkoutBtn').click();guest.locator('.add-to-cart').first.click();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            with app.app_context():assert Order.query.count()==2 and Order.query.filter_by(paid=True).count()==0
            kitchen=staff('kitchen');expect(kitchen.locator('h1')).to_contain_text('Кухня');card=kitchen.locator('.order-card').filter(has_text=first)
            card.get_by_role('button',name='Начать готовить').click();card.get_by_role('button',name='Готово').click();expect(card.locator('.status-ready')).to_be_visible()
            waiter=staff('waiter');waiter.goto(base+'/waiter');ready=waiter.locator('#readyOrders .order-card').filter(has_text=first);expect(ready).to_be_visible()
            cashier=staff('cashier');row=cashier.locator('tbody tr').filter(has_text=first);cashier.on('dialog',lambda dialog:dialog.accept());row.locator('[name=cash_shift_id]').select_option('1');row.get_by_role('button',name='Учесть наличные').click();expect(cashier.locator('tbody tr').filter(has_text=first)).to_contain_text('Наличные учтены');expect(ready).to_be_visible()
            ready.get_by_role('button',name='Выдано').click();expect(ready).to_have_count(0)
            with app.app_context():
                order=Order.query.filter_by(order_number=first).one();assert order.fulfillment_status=='completed' and order.payment_status=='recorded';assert OrderEvent.query.filter_by(order_id=order.id).count()==5
            assert not errors,errors
            print('PASS: real mobile browser; retry/idempotency, second order, kitchen → ready → waiter, manual cash independently of fulfillment.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
