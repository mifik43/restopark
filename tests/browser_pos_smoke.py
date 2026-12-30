"""Real browser POS regression on a fresh synthetic SQLite DB (never live)."""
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
with tempfile.TemporaryDirectory(prefix='rp-pos-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import CashRegister,CashShift,db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.flush();actor=StaffUser.query.filter_by(role='admin').one();reg=CashRegister(name='Synthetic register',name_key='synthetic register',active=True);db.session.add(reg);db.session.flush()
        db.session.add(CashShift(register_id=reg.id,register_name=reg.name,opened_by_id=actor.id,opened_by_name=actor.username,opening_cash=0))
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
            admin=staff('admin');admin.goto(base+'/pos')
            admin.locator('#roomName').fill('Main room');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main room')
            admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableX').fill('2');admin.locator('#tableY').fill('2');admin.locator('#tableForm button').click();expect(admin.locator('.table')).to_have_count(1)
            waiter=staff('waiter',390);expect(waiter.locator('h1')).to_contain_text('Залы и счета');expect(waiter.locator('#roomForm')).to_have_count(0)
            waiter.locator('.table').click();waiter.get_by_role('button',name='Открыть счёт').click();expect(waiter.locator('#visitTitle')).to_contain_text('Table 1')
            waiter.get_by_role('button',name='QR для гостя').click();qr=waiter.get_by_role('textbox',name='Ссылка для гостя');expect(qr).to_be_visible();url=qr.input_value();assert urlsplit(url).fragment
            assert not waiter.evaluate("token => JSON.stringify(localStorage).includes(token) || JSON.stringify(sessionStorage).includes(token)",urlsplit(url).fragment)
            guest=new_page(390);guest.goto(base+'/menu');guest.locator('.add-to-cart').first.click();expect(guest.locator('#toast')).to_contain_text('QR-код')
            guest.goto(url);expect(guest).to_have_url(base+'/menu');expect(guest.locator('body')).to_contain_text('Ваш стол: Table 1');assert '#' not in guest.url
            guest.locator('.add-to-cart').first.click();guest.locator('#cartIcon').click()
            guest_keys=[];guest.on('request',lambda r:guest_keys.append(r.headers.get('idempotency-key')) if r.method=='POST' and r.url.endswith('/api/order/create') else None)
            guest.route('**/api/order/create',lambda route:route.fulfill(status=200,json={'order_id':987,'order_number':'FAKE','total_price':250,'request_key':'00000000-0000-4000-8000-000000000000','visit_id':987,'replayed':False}),times=1)
            with guest.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/order/create')):guest.locator('#checkoutBtn').click()
            expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');expect(guest.locator('#checkoutBtn')).to_be_enabled();expect(guest.locator('.cart-item')).to_have_count(1)
            with app.app_context():assert Order.query.count()==0
            guest.route('**/api/order/create',drop_reply,times=1);guest.locator('#checkoutBtn').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.reload();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!');assert len(guest_keys)==3 and guest_keys[0]==guest_keys[1]==guest_keys[2] and guest_keys[0];guest.locator('#checkoutBtn').click()
            guest.locator('#callWaiterBtn').click();guest.locator('#sendHelpBtn').click();expect(guest.locator('#toast')).to_contain_text('Запрос отправлен')
            waiter.locator('#refresh').click();expect(waiter.locator('#detail')).to_contain_text('Гость вызвал официанта');waiter.get_by_role('button',name='Принять вызов').click()
            # POS's own ambiguous network reply survives a full reload too.
            waiter.locator('#catalog button').first.click();waiter.route('**/api/pos/visits/*/orders',drop_reply,times=1);waiter.locator('#send').click();expect(waiter.locator('#send')).to_have_text('Повторить отправку');waiter.reload();expect(waiter.locator('#send')).to_have_text('Повторить отправку');waiter.locator('#send').click();expect(waiter.locator('#detail')).to_contain_text('2 заказов')
            with app.app_context():
                assert Order.query.count()==2 and DiningVisit.query.count()==1 and HelpRequest.query.one().resolved
                visit_id=DiningVisit.query.one().id; assert {o.visit_id for o in Order.query.all()}=={visit_id}
            kitchen=staff('kitchen');expect(kitchen.locator('.order-card')).to_have_count(2);expect(kitchen.locator('.order-card').first).to_contain_text('Table 1')
            for _ in range(2):kitchen.get_by_role('button',name='Начать готовить').first.click();expect(kitchen.get_by_role('button',name='Готово').first).to_be_visible()
            for _ in range(2):kitchen.get_by_role('button',name='Готово').first.click()
            expect(kitchen.locator('.status-ready')).to_have_count(2)
            waiter.goto(base+'/waiter');expect(waiter.locator('#readyOrders .order-card')).to_have_count(2)
            for _ in range(2):waiter.get_by_role('button',name='Выдано').first.click()
            expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            cashier=staff('cashier');cashier.goto(base+'/pos');cashier.locator('.table').click();cashier.locator('#paymentShift').select_option('1');expect(cashier.get_by_role('button',name='Учесть полученные наличные')).to_have_count(2)
            for _ in range(2):cashier.get_by_role('button',name='Учесть полученные наличные').first.click()
            expect(cashier.get_by_role('button',name='Закрыть счёт')).to_be_enabled();cashier.get_by_role('button',name='Закрыть счёт').click();expect(cashier.get_by_role('button',name='Открыть счёт')).to_be_visible()
            guest.reload();expect(guest.locator('body')).not_to_contain_text('Ваш стол: Table 1');guest.goto(url);expect(guest.locator('#message')).to_contain_text('QR недействителен')
            with app.app_context():
                visit=db.session.get(DiningVisit,visit_id);assert visit.closed_at is not None and visit.guest_token_hash is None
                assert Order.query.count()==2 and all(o.fulfillment_status=='completed' and o.payment_status=='recorded' for o in Order.query.all())
                assert OrderEvent.query.filter_by(event_type='payment_recorded').count()==2
            assert not errors,errors
            print('PASS: real browser: hall, QR guest, help call, idempotent guest/POS reload, kitchen/waiter, manual cash, bill closure and revoke.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
