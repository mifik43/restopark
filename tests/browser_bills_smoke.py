"""Real browser bill operations regression on a fresh synthetic SQLite DB (never live)."""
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
with tempfile.TemporaryDirectory(prefix='rp-bills-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import BillOperation,CashRegister,CashShift,db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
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
            admin=staff('admin',int(os.getenv('BILLS_VIEWPORT_WIDTH','1100')));admin.goto(base+'/pos')
            admin.locator('#roomName').fill('Main room');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main room')
            for label,x in [('Table 1','1'),('Table 2','2')]:
                admin.locator('#tableLabel').fill(label);admin.locator('#tableX').fill(x);admin.locator('#tableForm button').click();expect(admin.locator('#hall')).to_contain_text(label)
            admin.locator('.table').filter(has_text='Table 1').click();admin.get_by_role('button',name='Открыть счёт').click()
            admin.get_by_role('button',name='QR для гостя').click();qr=admin.get_by_role('textbox',name='Ссылка для гостя');expect(qr).to_be_visible();url=qr.input_value()
            guest=new_page(390);guest.goto(url);expect(guest.locator('body')).to_contain_text('Ваш стол: Table 1')
            admin.locator('#catalog button').first.click();admin.locator('#basket').get_by_role('button',name='+',exact=True).click();admin.locator('#basket').get_by_role('button',name='+',exact=True).click()
            admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('1 заказов')
            # Keep an unsent draft during a lost transfer response, then replay.
            admin.locator('#catalog button').first.click()
            admin.get_by_role('button',name='Перенести счёт').click();dlg=admin.locator('dialog');dlg.get_by_label('Новый стол').select_option(label='Main room · Table 2')
            dlg.get_by_label('Причина',exact=True).fill('Guest requested another table')
            admin.evaluate("""() => {window.originalSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-pos-operation-v1-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};}""")
            admin.route('**/api/pos/visits/*/transfer',drop_reply,times=1);dlg.get_by_role('button',name='Подтвердить изменение').click()
            expect(admin.locator('#detailError')).not_to_be_empty()
            with app.app_context():assert BillOperation.query.count()==0,'POST reached bill ledger without recoverable idempotency key'
            expect(admin.locator('#detailError')).to_contain_text('Запрос не отправлен')
            expect(admin.locator('#pendingBillOperation')).to_contain_text('Ключ повтора не сохранён')
            admin.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            admin.get_by_role('button',name='Повторить операцию').click();expect(admin.locator('#detailError')).to_contain_text('temporary network failure')
            expect(admin.locator('#pendingBillOperation')).to_be_visible();admin.reload();expect(admin.locator('#pendingBillOperation')).to_be_visible()
            admin.get_by_role('button',name='Повторить операцию').click();expect(admin.locator('#visitTitle')).to_contain_text('Table 2');expect(admin.locator('#basket')).to_contain_text('Synthetic Soup')
            admin.locator('#basket').get_by_role('button',name='−',exact=True).click()
            guest.reload();expect(guest.locator('body')).not_to_contain_text('Ваш стол:');guest.goto(url);expect(guest.locator('#message')).to_contain_text('QR недействителен')
            admin.get_by_role('button',name='Разделить заказ').click();dlg=admin.locator('dialog');dlg.locator('input[type=number]').fill('1');dlg.get_by_label('Причина',exact=True).fill('Separate payment')
            def wrong_split_reply(route):
                actual=route.fetch();assert actual.status==200
                data=actual.json();data['visit_id']+=1000
                route.fulfill(status=200,json=data)
            admin.route('**/api/pos/visits/*/orders/*/split',wrong_split_reply,times=1)
            dlg.get_by_role('button',name='Подтвердить изменение').click()
            expect(admin.locator('#detailError')).to_contain_text('Ответ операции не подтверждён')
            with app.app_context():assert Order.query.count()==2 and BillOperation.query.count()==2
            expect(admin.locator('#pendingBillOperation')).to_be_visible();admin.reload()
            # A proxy can return an HTML 409 rather than an application error;
            # that does not prove the prior write failed and cannot erase the key.
            admin.route('**/api/pos/visits/*/orders/*/split',lambda route:route.fulfill(status=409,content_type='text/html',body='<html>proxy conflict</html>'),times=1)
            admin.get_by_role('button',name='Повторить операцию').click()
            expect(admin.locator('#detailError')).to_contain_text('409');expect(admin.locator('#pendingBillOperation')).to_be_visible()
            admin.get_by_role('button',name='Повторить операцию').click();expect(admin.locator('#detail .order')).to_have_count(2)
            expect(admin.locator('#pendingBillOperation')).to_be_hidden()
            child=admin.locator('#detail .order').filter(has_text='Разделён из заказа');expect(child).to_have_count(1)
            child.get_by_role('button',name='Скидка',exact=True).click();dlg=admin.locator('dialog');dlg.get_by_label('Вид скидки').select_option('percent');dlg.get_by_label('Размер',exact=False).fill('20');dlg.get_by_label('Причина',exact=True).fill('Approved courtesy');dlg.get_by_role('button',name='Подтвердить изменение').click();expect(child.locator('.bill-discount')).to_be_visible()
            parent=admin.locator('#detail .order').filter(has_not_text='Разделён из заказа');parent.get_by_role('button',name='Отменить позицию').click();dlg=admin.locator('dialog');dlg.get_by_label('Причина',exact=True).fill('Customer changed mind');dlg.get_by_role('button',name='Подтвердить изменение').click();expect(parent.locator('.cancelled-line')).to_contain_text('Customer changed mind')
            admin.locator('.bill-audit summary').click();expect(admin.locator('.bill-audit')).to_contain_text('История изменений (4)');expect(admin.locator('.bill-audit')).to_contain_text('Separate payment')
            kitchen=staff('kitchen');expect(kitchen.locator('#cancelNotices')).to_contain_text('Customer changed mind');expect(kitchen.locator('.order-card')).to_have_count(1);kitchen.get_by_role('button',name='Начать готовить').click();kitchen.get_by_role('button',name='Готово',exact=True).click()
            waiter=staff('waiter');waiter.goto(base+'/waiter');waiter.get_by_role('button',name='Выдано').click()
            waiter.goto(base+'/pos');waiter.locator('.table').filter(has_text='Table 2').click();expect(waiter.get_by_role('button',name='Скидка',exact=True)).to_have_count(0);expect(waiter.get_by_role('button',name='Отменить позицию')).to_have_count(0)
            cashier=staff('cashier');cashier.goto(base+'/pos');cashier.locator('.table').filter(has_text='Table 2').click();cashier.locator('#paymentShift').select_option('1');cashier.get_by_role('button',name='Учесть полученные наличные').click();expect(cashier.get_by_role('button',name='Закрыть счёт')).to_be_enabled();cashier.get_by_role('button',name='Закрыть счёт').click();expect(cashier.get_by_role('button',name='Открыть счёт')).to_be_visible()
            admin.goto(base+'/pos/bill-history');expect(admin.locator('#records .record')).to_have_count(4);expect(admin.locator('#records')).to_contain_text('Customer changed mind')
            expect(waiter.locator('a[href="/pos/bill-history"]')).to_have_count(0)
            with app.app_context():
                assert Order.query.count()==2 and DiningVisit.query.one().closed_at is not None
                assert sorted(o.total_price for o in Order.query.all())==[0,200]
            assert not errors,errors
            print('PASS: real browser: quota failure blocks transfer, lost transfer and wrong split acknowledgement recover exact key, HTML 409 retains pending, QR revocation, draft, discount, cancel, audit, kitchen/waiter and closed bill.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
