"""Real browser cash regression on a fresh synthetic SQLite DB (never live)."""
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
with tempfile.TemporaryDirectory(prefix='rp-cash-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import CashRegister,CashShift,CashMovement,CashOperation,db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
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
                actual=route.fetch();assert actual.status in (200,201)
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            admin=staff('admin');admin.goto(base+'/cash');admin.locator('#registerName').fill('Main cash');admin.locator('#registerForm button').click();expect(admin.locator('#registers')).to_contain_text('Main cash');admin.locator('#registerSelect').select_option(label='Main cash');admin.locator('#registerName').fill('Main cash desk');admin.locator('#registerForm button').click();expect(admin.locator('#registers')).to_contain_text('Main cash desk')
            admin.locator('.register').click();admin.get_by_role('button',name='Открыть смену').click();d=admin.locator('dialog');d.get_by_label('Начальный остаток, ₽').fill('1000');d.get_by_label('Причина').fill('Opening float')
            # A failed browser write must block the financial POST itself.
            # An ambiguous reply after the operation is sent must be recoverable.
            admin.evaluate("""() => {window.originalSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-cash-pending-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};}""")
            admin.route('**/api/cash/registers/*/open',drop_reply,times=1)
            d.get_by_role('button',name='Подтвердить').click()
            expect(admin.locator('#error')).not_to_be_empty()
            with app.app_context():assert CashShift.query.count()==0,'POST reached the ledger despite failed pending-key storage'
            expect(admin.locator('#error')).to_contain_text('Запрос не отправлен')
            expect(admin.locator('#pending')).to_contain_text('Ключ повтора не сохранён')
            admin.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            admin.get_by_role('button',name='Повторить операцию').click()
            expect(admin.locator('#error')).to_contain_text('temporary network failure')
            expect(admin.locator('#pending')).to_be_visible();admin.reload()
            admin.get_by_role('button',name='Повторить операцию').click()
            expect(admin.locator('#detail')).to_contain_text('Начальный остаток')
            with app.app_context(): assert CashShift.query.count()==1
            admin.get_by_role('button',name='Внести наличные').click();d=admin.locator('dialog');d.get_by_label('Сумма, ₽').fill('200');d.get_by_label('Причина').fill('Float top-up')
            def malformed_reply(route):
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=200,content_type='application/json',body='{}')
            admin.route('**/api/cash/shifts/*/movement',malformed_reply,times=1)
            d.get_by_role('button',name='Подтвердить').click()
            expect(admin.locator('#error')).to_contain_text('Ответ операции не подтверждён')
            with app.app_context():assert CashMovement.query.filter_by(kind='deposit').count()==1
            expect(admin.locator('#pending')).to_be_visible();admin.reload()
            admin.get_by_role('button',name='Повторить операцию').click()
            expect(admin.locator('#detail')).to_contain_text('Float top-up')
            with app.app_context():assert CashMovement.query.filter_by(kind='deposit').count()==1
            admin.get_by_role('button',name='Выдать наличные').click();d=admin.locator('dialog');d.get_by_label('Сумма, ₽').fill('100');d.get_by_label('Причина').fill('Cash removal');d.get_by_role('button',name='Подтвердить').click();expect(admin.locator('#detail')).to_contain_text('Cash removal')
            admin.goto(base+'/pos');admin.locator('#roomName').fill('Main');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main');admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableForm button').click();admin.locator('.table').click();admin.get_by_role('button',name='Открыть счёт').click();admin.locator('#catalog button').first.click();admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('1 заказов')
            pay=admin.get_by_role('button',name='Учесть полученные наличные');expect(pay).to_be_disabled();admin.locator('#paymentShift').select_option('1');pay.click();expect(admin.locator('#detail')).to_contain_text('Кассовая смена №1')
            cashier=staff('cashier');cashier.goto(base+'/cash');cashier.locator('.register').click();expect(cashier.get_by_role('button',name='Внести наличные')).to_have_count(0);cashier.get_by_role('button',name='Закрыть смену').click();d=cashier.locator('dialog');expect(d.get_by_label('Фактически пересчитано, ₽')).to_have_value('');d.get_by_label('Фактически пересчитано, ₽').fill('1340');d.get_by_label('Причина').fill('Count discrepancy');d.get_by_role('button',name='Подтвердить').click();expect(cashier.locator('#error')).not_to_be_empty()
            admin.goto(base+'/cash');admin.locator('.register').click();admin.get_by_role('button',name='Закрыть смену').click();d=admin.locator('dialog');d.get_by_label('Фактически пересчитано, ₽').fill('1340');d.get_by_label('Причина').fill('Approved count discrepancy');d.get_by_role('button',name='Подтвердить').click();expect(admin.locator('#detail')).to_contain_text('Закрыта')
            admin.locator('#history button').first.click();expect(admin.locator('#detail')).to_contain_text('Approved count discrepancy')
            with admin.expect_download() as downloaded: admin.get_by_role('link',name='Скачать CSV').click()
            assert downloaded.value.suggested_filename.endswith('.csv')
            with app.app_context():
                shift=CashShift.query.one();assert shift.counted_cash==1340 and shift.difference==-10 and shift.expected_at_close==1350
                assert CashMovement.query.count()==3 and Order.query.one().cash_shift_id==shift.id
            assert not errors,errors
            print('PASS: cash browser storage failure blocks write, malformed receipt retains retry key, register, ambiguous opening retry, deposit/withdrawal, explicit POS shift selection, discrepancy role, history and CSV.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
