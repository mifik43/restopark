"""Actual Chromium, synthetic SQLite: mixed payment, refund and fiscal metadata."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-payments-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='payments-browser-only',
        SESSION_COOKIE_SECURE='false',ALLOW_UNASSIGNED_GUEST_ORDERS='true',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp,
        ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/test-receipt.bin')
    from app import app
    from models import db,CashRegister,CashShift,CashMovement,Category,MenuItem,Order,StaffUser
    from payment_models import PaymentEvent,ExternalFiscalEvidence
    pwd='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all();cat=Category(name='Test',slug='test');db.session.add(cat);db.session.flush()
        db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=cat.id,is_available=True))
        for role in ('admin','cashier','manager','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.flush();actor=StaffUser.query.filter_by(role='admin').one();reg=CashRegister(name='Synthetic register',name_key='synthetic register',active=True);db.session.add(reg);db.session.flush()
        db.session.add(CashShift(register_id=reg.id,register_name=reg.name,opened_by_id=actor.id,opened_by_name=actor.username,opening_cash=1000));db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=pw.chromium.launch(**kwargs);errors=[]
            def new_page(width=320):
                ctx=browser.new_context(viewport={'width':width,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));return page
            def staff(role,width=320):
                page=new_page(width);page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state('load');return page
            guest=new_page();guest.goto(base+'/menu');guest.locator('.add-to-cart').first.click();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            with app.app_context():order=Order.query.one();oid=order.id;number=order.order_number
            cashier=staff('cashier');cashier.goto(base+'/admin/orders')
            cashier.locator('tbody tr').filter(has_text=number).get_by_role('link',name='Оплата и возвраты').click()
            expect(cashier.locator('#detailTitle')).to_contain_text(number)
            assert cashier.evaluate('document.documentElement.scrollWidth <= innerWidth')
            cashier.get_by_role('button',name='Учесть полученные деньги').click();d=cashier.locator('dialog')
            d.get_by_label('Кассовая смена').select_option('1');d.get_by_label('Наличными, ₽').fill('100');d.get_by_label('Картой, ₽').fill('150')
            d.get_by_label('Уникальная ссылка на документ терминала (без номера карты)').fill('SYNTH-T1')
            d.get_by_label('Причина / пояснение (без данных карты)').fill('Manual synthetic test')
            d.get_by_role('checkbox').check()
            # Simulate lost response after actual database commit.
            def lost_reply(route):
                actual=route.fetch();assert actual.status==200,actual.text()
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            cashier.evaluate("""() => {window.originalSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-payments-pending-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};}""")
            cashier.route('**/api/payments/orders/*/sale',lost_reply,times=1);d.get_by_role('button',name='Записать в журнал').click()
            expect(cashier.locator('#error')).not_to_be_empty()
            with app.app_context():
                assert PaymentEvent.query.count()==0 and CashMovement.query.count()==0
                assert not db.session.get(Order,oid).paid
            expect(cashier.locator('#error')).to_contain_text('Запрос не отправлен')
            expect(cashier.locator('#pending')).to_contain_text('Ключ повтора не сохранён')
            cashier.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            cashier.get_by_role('button',name='Повторить запрос').click()
            expect(cashier.locator('#error')).to_contain_text('temporary network failure')
            expect(cashier.locator('#pending')).to_be_visible();cashier.reload()
            cashier.get_by_role('button',name='Повторить запрос').click();expect(cashier.locator('#message')).to_contain_text('Дубль не создан')
            expect(cashier.locator('.payment-card')).to_have_count(1)
            expect(cashier.locator('.payment-card')).to_contain_text('SYNTH-T1')
            expect(cashier.get_by_role('button',name='Учесть фактический возврат')).to_have_count(0)
            expect(cashier.get_by_role('button',name='Внести реквизиты внешнего документа')).to_have_count(0)
            manager=staff('manager');manager.goto(base+'/payments?order_id='+str(oid))
            expect(manager.locator('#detailTitle')).to_contain_text(number)
            manager.get_by_role('button',name='Внести реквизиты внешнего документа').click();d=manager.locator('dialog')
            d.get_by_label('ФН (16 цифр)').fill('1234567890123456');d.get_by_label('ФД',exact=True).fill('11');d.get_by_label('ФПД',exact=True).fill('12345')
            d.get_by_role('checkbox').check();d.get_by_role('button',name='Сохранить реквизиты').click()
            expect(manager.locator('.payment-card')).to_contain_text('ОФД не проверен')
            kitchen=staff('kitchen');expect(kitchen.locator('h1')).to_contain_text('Кухня');card=kitchen.locator('.order-card').filter(has_text=number)
            card.get_by_role('button',name='Начать готовить').click();card.get_by_role('button',name='Готово').click()
            waiter=staff('waiter');waiter.goto(base+'/waiter');ready=waiter.locator('#readyOrders .order-card').filter(has_text=number);expect(ready).to_be_visible();ready.get_by_role('button',name='Выдано').click();expect(ready).to_have_count(0)
            manager.get_by_role('button',name='Обновить',exact=True).click();manager.get_by_role('button',name='Учесть фактический возврат').click();d=manager.locator('dialog')
            d.get_by_label('Кассовая смена').select_option('1');d.get_by_label('Наличными, ₽').fill('50');d.get_by_label('Картой, ₽').fill('100')
            d.get_by_label('Уникальная ссылка на документ терминала (без номера карты)').fill('SYNTH-R1')
            d.get_by_label('Причина / пояснение (без данных карты)').fill('Confirmed synthetic refund')
            d.get_by_role('checkbox').check()
            def invalid_success(route):
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=200,content_type='application/json',body='{}')
            manager.route('**/api/payments/orders/*/refund',invalid_success,times=1)
            d.get_by_role('button',name='Записать в журнал').click()
            expect(manager.locator('#error')).to_contain_text('Ответ операции не подтверждён')
            with app.app_context():assert PaymentEvent.query.filter_by(kind='refund').count()==1
            expect(manager.locator('#pending')).to_be_visible();manager.reload()
            manager.get_by_role('button',name='Повторить запрос').click()
            expect(manager.locator('#message')).to_contain_text('Дубль не создан')
            expect(manager.locator('.payment-card')).to_have_count(2);expect(manager.locator('.payment-card').filter(has_text='SYNTH-R1')).to_contain_text('Возвращено')
            manager.get_by_role('link',name='Кассовые смены').click();manager.locator('.register').click()
            expect(manager.locator('#detail')).to_contain_text('Возврат наличными')
            expect(manager.locator('#detail')).to_contain_text('Возврат на карту')
            with manager.expect_download() as downloaded:manager.get_by_role('link',name='Скачать CSV').click()
            assert 'SYNTH-R1' in downloaded.value.path().read_text('utf-8-sig')
            with app.app_context():
                assert PaymentEvent.query.count()==2 and ExternalFiscalEvidence.query.count()==1 and CashMovement.query.one().amount==100
                assert db.session.get(Order,oid).status=='completed'
                from cash import ledger_totals
                assert ledger_totals(db.session.get(CashShift,1))['ledger_expected_cash']==1050
            assert not errors,errors
            browser.close();print('PASS: 320px actual payment UI, storage failure blocks write, malformed receipt replay, mixed payment, lost response replay, separate card/cash, external document unverified, fulfillment-safe refund and CSV.')
    finally:
        server.shutdown();thread.join(timeout=3)
