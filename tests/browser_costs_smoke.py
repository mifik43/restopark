"""Real browser costs regression on a fresh synthetic SQLite DB (never live)."""
import os
import re
import sys
import tempfile
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-costs-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import CashRegister,CashShift,db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','manager','cashier','kitchen','waiter','warehouse'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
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
                actual=route.fetch();assert actual.status in (200,201)
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')



            admin=staff('admin');admin.goto(base+'/stock');admin.get_by_role('button',name='Справочники').click()
            admin.locator('#productSku').fill('FLOUR');admin.locator('#productName').fill('Flour');admin.locator('#productForm button').click();expect(admin.locator('#productRows')).to_contain_text('Flour')
            for name in ('Main stock','Prep stock'):
                admin.locator('#warehouseName').fill(name);admin.locator('#warehouseForm button').click();expect(admin.locator('#warehouseList')).to_contain_text(name)
            admin.locator('#supplierName').fill('Synthetic supplier');admin.locator('#supplierForm button').click();expect(admin.locator('#supplierList')).to_contain_text('Synthetic supplier')
            def post_doc(kind,qty,cost=None):
                admin.get_by_role('button',name='Документы',exact=True).click();admin.locator('#newDocument').click();admin.locator('#docType').select_option(kind)
                if kind=='receipt':
                    admin.locator('#toWarehouse').select_option(label='Main stock');admin.locator('#docSupplier').select_option(label='Synthetic supplier')
                else:
                    admin.locator('#fromWarehouse').select_option(label='Main stock');admin.locator('#toWarehouse').select_option(label='Prep stock')
                admin.locator('#docReason').fill('Fixture '+kind);admin.locator('#addLine').click();row=admin.locator('#docLines .line').first;row.get_by_label('Товар',exact=True).select_option(label='FLOUR · Flour');row.get_by_label('Количество',exact=True).fill(qty)
                if cost:row.get_by_label('Сумма строки, ₽').fill(cost)
                admin.get_by_role('button',name='Сохранить черновик').click();admin.get_by_role('button',name='Провести документ').click();d=admin.locator('dialog');d.get_by_label('Причина').fill('Confirmed by fixture');d.get_by_role('button',name='Подтвердить').click();expect(admin.locator('#documentDetail')).to_contain_text('Проведён')
            post_doc('receipt','2','200.00');post_doc('receipt','2');post_doc('transfer','1')
            manager=staff('manager');manager.goto(base+'/costs');manager.get_by_role('button',name='Оценка остатков').click();expect(manager.locator('#balanceRows')).to_contain_text('Неизвестно')
            manager.goto(base+'/recipes');manager.locator('#menuItem').select_option(label='Synthetic Soup');manager.locator('#newRecipe').click();manager.locator('#recipeWarehouse').select_option(label='Main stock');manager.locator('#outputLabel').fill('One bowl');manager.locator('#reason').fill('First norm')
            manager.get_by_role('button',name='Добавить ингредиент').click();row=manager.locator('#ingredients .line').first;row.get_by_label('Ингредиент').select_option(label='FLOUR · Flour');row.get_by_label('Брутто').fill('1');row.get_by_label('Нетто').fill('0.8');manager.get_by_role('button',name='Сохранить черновик').click();manager.get_by_role('button',name='Опубликовать',exact=True).click();d=manager.locator('dialog');d.get_by_label('Причина').fill('Published by fixture');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#recipeDetail')).to_contain_text('Опубликована')
            admin.goto(base+'/pos');admin.locator('#roomName').fill('Main');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main');admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableForm button').click();admin.locator('.table').click();admin.get_by_role('button',name='Открыть счёт').click()
            for n in ('1 заказов','2 заказов'):
                admin.locator('#catalog button').first.click();admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text(n)
            kitchen=staff('kitchen');expect(kitchen.locator('.order-card')).to_have_count(2)
            for _ in range(2):
                kitchen.get_by_role('button',name='Начать готовить').first.click();expect(kitchen.locator('.order-card').filter(has_text='Сырьё списано')).to_have_count(_+1)
            cashier=staff('cashier');cashier.goto(base+'/pos');cashier.locator('.table').click();cashier.locator('#paymentShift').select_option('1')
            for _ in range(2):cashier.get_by_role('button',name='Учесть полученные наличные').first.click()
            expect(cashier.locator('#detail').get_by_text('Наличные учтены',exact=True)).to_have_count(2)
            manager.goto(base+'/costs');manager.get_by_role('button',name='Слои FIFO').click();row=manager.locator('#layerRows tr').filter(has_text='Main stock').filter(has_text='Неизвестно');expect(row).to_have_count(1);row.get_by_role('button',name='Оценить остаток').click();d=manager.locator('dialog');expect(d).to_contain_text('Оставшееся количество: 1 кг');d.get_by_label('Стоимость остатка, ₽').fill('120');d.get_by_label('Причина / документ').fill('Fixture remaining value')
            manager.route('**/api/costs/layers/*/value',drop_reply,times=1);d.get_by_role('button',name='Подтвердить оценку').click();expect(manager.locator('#pending')).to_be_visible();manager.reload();manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#pending')).not_to_be_visible();expect(manager.locator('#layerRows')).not_to_contain_text('Оценить остаток')
            manager.get_by_role('button',name='История оценки').click();expect(manager.locator('#valuationRows tr')).to_have_count(1);expect(manager.locator('#valuationRows')).to_contain_text('Fixture remaining value')
            manager.get_by_role('button',name='Оценка остатков').click();expect(manager.locator('#balanceMetrics')).to_contain_text(re.compile(r'220,00'));expect(manager.locator('#balanceRows')).not_to_contain_text('Неизвестно')
            with manager.expect_download() as downloaded: manager.locator('#balanceCsv').click()
            assert downloaded.value.suggested_filename.endswith('.csv')
            manager.get_by_role('button',name='Food Cost и маржа').click();expect(manager.locator('#coverageNote')).to_contain_text('Оценено 1 из 2');expect(manager.locator('#reportMetrics')).to_contain_text('500,00');expect(manager.locator('#costedMetrics')).to_contain_text('100,00');expect(manager.locator('#costedMetrics')).to_contain_text('150,00');expect(manager.locator('#costedMetrics')).to_contain_text('40%');expect(manager.locator('#dishRows')).to_contain_text('Неизвестно')
            with manager.expect_download() as downloaded: manager.locator('#reportCsv').click()
            assert downloaded.value.suggested_filename.endswith('.csv')
            # Consume a third portion from the newly valued remainder, then
            # cancel it without returning ingredients. It is waste, not revenue.
            admin.locator('#refresh').click();admin.locator('#catalog button').first.click();admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('3 заказов')
            kitchen.reload();kitchen.get_by_role('button',name='Начать готовить').click();expect(kitchen.locator('.order-card').filter(has_text='Сырьё списано')).to_have_count(3)
            admin.locator('#refresh').click();unpaid=admin.locator('#detail .order').filter(has_text='Не оплачено');expect(unpaid).to_contain_text('Сырьё списано');unpaid.get_by_role('button',name='Отменить позицию').click();d=admin.locator('dialog');expect(d).to_contain_text('не возвращает ингредиенты');d.get_by_label('Причина',exact=True).fill('Fixture cooked waste');d.get_by_role('button',name='Подтвердить изменение').click();expect(admin.locator('.cancelled-line')).to_contain_text('Fixture cooked waste')
            manager.locator('#refresh').click();expect(manager.locator('#wasteMetrics')).to_contain_text('120,00');expect(manager.locator('#reportMetrics')).to_contain_text('500,00')
            warehouse=staff('warehouse');expect(warehouse.locator('a[href="/costs"]')).to_have_count(0);warehouse.get_by_role('button',name='Движения').click();expect(warehouse.locator('#movementRows')).to_contain_text('Автосписание по техкарте')
            expect(warehouse.locator('#movementRows')).to_contain_text('Неизвестно')
            response=warehouse.goto(base+'/costs');assert response.status==403
            assert not errors,errors
            print('PASS: costing browser receipts, FIFO transfer and consumption, explicit recorded cash, valuation retry, historical unknown subset, exports and role access.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
