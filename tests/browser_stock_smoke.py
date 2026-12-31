"""Real browser stock regression on a fresh synthetic SQLite DB (never live)."""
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
with tempfile.TemporaryDirectory(prefix='rp-stock-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','cashier','kitchen','waiter','warehouse'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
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

            admin=staff('admin',int(os.getenv('STOCK_VIEWPORT_WIDTH','1100')));admin.goto(base+'/stock');admin.get_by_role('button',name='Справочники').click()
            admin.locator('#productSku').fill('FLOUR');admin.locator('#productName').fill('Flour');admin.locator('#productMinimum').fill('2');admin.locator('#productForm button').click();expect(admin.locator('#productRows')).to_contain_text('Flour')
            for name in ('Main stock','Prep stock'):
                admin.locator('#warehouseName').fill(name);admin.locator('#warehouseForm button').click();expect(admin.locator('#warehouseList')).to_contain_text(name)
            admin.locator('#supplierName').fill('Synthetic supplier');admin.locator('#supplierForm button').click();expect(admin.locator('#supplierList')).to_contain_text('Synthetic supplier')
            # Both warehouses are still empty and their balance revisions are
            # equal (0). A failed GET of B used to leave A's count and revision
            # in the form, so the server accepted the wrong warehouse's count.
            from stock_models import StockDocument, StockMovement
            admin.get_by_role('button',name='Документы',exact=True).click()
            admin.locator('#newDocument').click();admin.locator('#docType').select_option('inventory')
            admin.locator('#toWarehouse').select_option(label='Main stock')
            admin.locator('#docReason').fill('Synthetic warehouse-scoped count')
            admin.locator('#addLine').click();row=admin.locator('#docLines .line').first
            row.get_by_label('Товар',exact=True).select_option(label='FLOUR · Flour')
            row.get_by_label('Факт. остаток',exact=True).fill('7')
            def fail_new_warehouse(route):
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary balance read failure"}')
            admin.route(re.compile(r'/api/stock/balances\?warehouse_id=2$'),fail_new_warehouse,times=1)
            admin.locator('#toWarehouse').select_option(label='Prep stock')
            expect(admin.locator('#error')).to_contain_text('temporary balance read failure')
            # Try to save despite the read failure. The new form must refuse
            # even if both server-side revisions happen to match.
            admin.get_by_role('button',name='Сохранить черновик').click()
            try:
                expect(admin.locator('#error')).to_contain_text('Зафиксируйте учётный остаток выбранного склада')
            except AssertionError:
                with app.app_context():
                    # Diagnostic uses only the isolated test database.
                    print('BEFORE FIX: documents=',[(d.to_warehouse_id,[(l.input_quantity,l.expected_revision) for l in d.lines]) for d in StockDocument.query.all()])
                raise
            with app.app_context():assert StockDocument.query.count()==StockMovement.query.count()==0
            expect(row.get_by_label('Факт. остаток',exact=True)).to_have_value('')
            expect(row.get_by_label('Факт. остаток',exact=True)).to_be_disabled()
            # Even a stale DOM event or component restoring the old text must
            # not bypass the independent warehouse-snapshot payload guard.
            row.get_by_label('Факт. остаток',exact=True).evaluate("(input)=>{input.disabled=false;input.value='7';input.dispatchEvent(new Event('input',{bubbles:true}));}")
            admin.get_by_role('button',name='Сохранить черновик').click()
            expect(admin.locator('#error')).to_contain_text('Зафиксируйте учётный остаток выбранного склада')
            with app.app_context():assert StockDocument.query.count()==StockMovement.query.count()==0
            admin.locator('#refresh').click()
            expect(row.get_by_label('Факт. остаток',exact=True)).to_be_enabled()
            expect(row.get_by_label('Факт. остаток',exact=True)).to_have_value('')
            expect(row.locator('.baseline')).to_contain_text('0')
            # A zero count is legitimate and must be entered anew. Save it on
            # the correct warehouse, then void this synthetic draft.
            row.get_by_label('Факт. остаток',exact=True).fill('0')
            def block_storage(page):
                page.evaluate("""() => {window.originalSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-stock-pending-v1-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};}""")
            def restore_storage(page):
                page.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            block_storage(admin)
            admin.route('**/api/stock/documents',drop_reply,times=1)
            admin.get_by_role('button',name='Сохранить черновик').click()
            expect(admin.locator('#error')).not_to_be_empty()
            with app.app_context():assert StockDocument.query.count()==0,'POST created stock document without recoverable retry key'
            expect(admin.locator('#error')).to_contain_text('Запрос не отправлен')
            expect(admin.locator('#pending')).to_contain_text('Ключ повтора не сохранён')
            restore_storage(admin)
            admin.get_by_role('button',name='Повторить операцию').click();expect(admin.locator('#error')).to_contain_text('temporary network failure')
            with app.app_context():assert StockDocument.query.count()==1
            admin.reload();expect(admin.locator('#pending')).to_be_visible()
            admin.get_by_role('button',name='Повторить операцию').click()
            expect(admin.locator('#documentDetail')).to_contain_text('Черновик')
            expect(admin.locator('#message')).to_contain_text('повтор не создал дубль')
            with app.app_context():
                only=StockDocument.query.one();assert only.to_warehouse_id==2
                assert len(only.lines)==1 and only.lines[0].quantity_base==0
                assert StockMovement.query.count()==0
            admin.get_by_role('button',name='Аннулировать черновик').click()
            d=admin.locator('dialog');d.get_by_label('Причина').fill('End synthetic scope test')
            d.get_by_role('button',name='Подтвердить').click()
            expect(admin.locator('#documentDetail')).to_contain_text('Аннулирован')
            with app.app_context():assert StockMovement.query.count()==0
            warehouse=staff('warehouse',int(os.getenv('STOCK_VIEWPORT_WIDTH','1100')));expect(warehouse.locator('h1')).to_contain_text('Склад');expect(warehouse.locator('#productForm')).to_have_count(0)
            def newdoc(page,kind,qty,from_name=None,to_name=None,unit='kg',cost=None):
                page.get_by_role('button',name='Документы',exact=True).click();page.locator('#newDocument').click();page.locator('#docType').select_option(kind)
                if from_name: page.locator('#fromWarehouse').select_option(label=from_name)
                if to_name: page.locator('#toWarehouse').select_option(label=to_name)
                if kind=='receipt':page.locator('#docSupplier').select_option(label='Synthetic supplier')
                page.locator('#docReason').fill('Synthetic '+kind)
                page.locator('#addLine').click();row=page.locator('#docLines .line').first;row.get_by_label('Товар',exact=True).select_option(label='FLOUR · Flour');row.get_by_label('Единица',exact=True).select_option(unit)
                row.get_by_label('Факт. остаток' if kind=='inventory' else 'Количество',exact=True).fill(qty)
                if cost:row.get_by_label('Сумма строки, ₽').fill(cost)
                page.get_by_role('button',name='Сохранить черновик').click();expect(page.locator('#documentDetail')).to_contain_text('Черновик')
            def post(page):
                page.get_by_role('button',name='Провести документ').click();d=page.locator('dialog');d.get_by_label('Причина').fill('Confirmed by fixture');d.get_by_role('button',name='Подтвердить').click()
            newdoc(warehouse,'receipt','5000',to_name='Main stock',unit='g',cost='123.45')
            warehouse.get_by_role('button',name='Редактировать').click();warehouse.locator('#docLines .line').first.get_by_label('Количество',exact=True).fill('6000');warehouse.get_by_role('button',name='Сохранить черновик').click();expect(warehouse.locator('#documentDetail')).to_contain_text('6000')
            # Real posting may commit stock yet return an unrelated document
            # ID. Never erase the key until the exact document is acknowledged.
            def wrong_document_reply(route):
                actual=route.fetch();assert actual.status==200
                data=actual.json();data['document_id']+=1000
                route.fulfill(status=200,json=data)
            block_storage(warehouse)
            warehouse.route('**/api/stock/documents/*/post',wrong_document_reply,times=1);post(warehouse)
            expect(warehouse.locator('#error')).to_contain_text('Запрос не отправлен')
            with app.app_context():assert StockMovement.query.count()==0
            restore_storage(warehouse);warehouse.get_by_role('button',name='Повторить операцию').click()
            expect(warehouse.locator('#error')).to_contain_text('Ответ операции не подтверждён')
            with app.app_context():assert StockMovement.query.count()==1
            expect(warehouse.locator('#pending')).to_be_visible();warehouse.reload()
            warehouse.route('**/api/stock/documents/*/post',lambda route:route.fulfill(status=409,content_type='text/html',body='<html>proxy conflict</html>'),times=1)
            warehouse.get_by_role('button',name='Повторить операцию').click()
            expect(warehouse.locator('#error')).to_contain_text('409');expect(warehouse.locator('#pending')).to_be_visible()
            warehouse.get_by_role('button',name='Повторить операцию').click();expect(warehouse.locator('#documentDetail')).to_contain_text('Проведён')
            expect(warehouse.locator('#message')).to_contain_text('повтор не создал дубль')
            with app.app_context():assert StockMovement.query.count()==1
            warehouse.get_by_role('button',name='Остатки').click();expect(warehouse.locator('#balanceRows')).to_contain_text(re.compile(r'6(?:\.0+)? кг'))
            newdoc(warehouse,'transfer','1.5',from_name='Main stock',to_name='Prep stock');post(warehouse);expect(warehouse.locator('#documentDetail')).to_contain_text('Проведён')
            newdoc(warehouse,'writeoff','0.5',from_name='Main stock');expect(warehouse.get_by_role('button',name='Провести документ')).to_have_count(0)
            admin.goto(base+'/stock');admin.get_by_role('button',name='Документы',exact=True).click();admin.locator('#documentList button').filter(has_text='Списание').first.click();post(admin);expect(admin.locator('#documentDetail')).to_contain_text('Проведён')
            newdoc(admin,'inventory','0',to_name='Prep stock')
            newdoc(warehouse,'transfer','0.5',from_name='Main stock',to_name='Prep stock');post(warehouse);expect(warehouse.locator('#documentDetail')).to_contain_text('Проведён')
            post(admin);expect(admin.locator('#error')).not_to_be_empty();expect(admin.locator('#documentDetail')).to_contain_text('Черновик')
            admin.get_by_role('button',name='Редактировать').click();expect(admin.get_by_text('Остаток изменился!',exact=False)).to_be_visible();admin.get_by_role('button',name='Пересчитать и обновить базу').click();row=admin.locator('#docLines .line').first;expect(row.get_by_label('Факт. остаток')).to_have_value('');row.get_by_label('Факт. остаток').fill('0');admin.get_by_role('button',name='Сохранить черновик').click();expect(admin.locator('#documentDetail')).to_contain_text('Черновик');post(admin);expect(admin.locator('#documentDetail')).to_contain_text('Проведён')
            newdoc(warehouse,'writeoff','1',from_name='Main stock');warehouse.get_by_role('button',name='Аннулировать черновик').click();d=warehouse.locator('dialog');d.get_by_label('Причина').fill('Fixture void');d.get_by_role('button',name='Подтвердить').click();expect(warehouse.locator('#documentDetail')).to_contain_text('Аннулирован')
            warehouse.get_by_role('button',name='Движения').click();expect(warehouse.locator('#movementRows')).to_contain_text('Flour');expect(warehouse.locator('#movementRows tr')).to_have_count(7)
            warehouse.get_by_role('button',name='Остатки').click();warehouse.locator('#balanceWarehouse').select_option(label='Prep stock');expect(warehouse.locator('#balanceRows')).to_contain_text(re.compile(r'0(?:\.0+)? кг'));expect(warehouse.locator('#balanceRows .low-tag')).to_be_visible()
            with warehouse.expect_download() as downloaded: warehouse.get_by_role('link',name='Скачать CSV').click()
            assert downloaded.value.suggested_filename.endswith('.csv')
            # The warehouse filter must never show a previous warehouse's
            # balances / export link when its new request fails. Main and Prep
            # have different actual balances in this isolated fixture.
            expect(warehouse.locator('#balanceRows')).to_contain_text('Prep stock')
            expect(warehouse.locator('#balanceCsv')).to_have_attribute('href','/api/stock/balances/export.csv?warehouse_id=2')
            warehouse.route(re.compile(r'/api/stock/balances\?warehouse_id=1$'),lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary balance filter failure"}'),times=1)
            warehouse.locator('#balanceWarehouse').select_option(label='Main stock')
            expect(warehouse.locator('#error')).to_contain_text('temporary balance filter failure')
            print('Balance-filter failure state:',warehouse.locator('#balanceRows').inner_text(),warehouse.locator('#balanceCsv').get_attribute('href'),flush=True)
            expect(warehouse.locator('#balanceRows')).not_to_contain_text('Prep stock',timeout=2000)
            expect(warehouse.locator('#balanceRows')).to_contain_text('Не удалось загрузить остатки')
            expect(warehouse.locator('#balanceCsv')).to_be_hidden()
            assert warehouse.locator('#balanceCsv').get_attribute('href') is None
            # Local search and minimum filter cannot resurrect stale rows or
            # stale CSV. Retry loads the still-selected warehouse, no reset.
            warehouse.locator('#balanceSearch').fill('Flour')
            warehouse.locator('#lowOnly').check()
            expect(warehouse.locator('#balanceRows')).to_contain_text('Не удалось загрузить остатки')
            expect(warehouse.locator('#balanceRows')).not_to_contain_text('Prep stock')
            expect(warehouse.locator('#balanceCsv')).to_be_hidden()
            warehouse.locator('#refresh').click()
            expect(warehouse.locator('#balanceCsv')).to_have_attribute('href','/api/stock/balances/export.csv?warehouse_id=1')
            expect(warehouse.locator('#balanceWarehouse')).to_have_value('1')
            expect(warehouse.locator('#balanceSearch')).to_have_value('Flour')
            expect(warehouse.locator('#lowOnly')).to_be_checked()
            # Main has more than the minimum, so a valid empty filter is not
            # a load error. Removing low-only displays its real balance.
            expect(warehouse.locator('#balanceRows')).to_contain_text('Нет остатков по выбранным условиям')
            warehouse.locator('#lowOnly').uncheck()
            expect(warehouse.locator('#balanceRows')).to_contain_text('Main stock')
            expect(warehouse.locator('#balanceRows')).not_to_contain_text('Prep stock')
            with warehouse.expect_download() as downloaded: warehouse.get_by_role('link',name='Скачать CSV').click()
            assert downloaded.value.suggested_filename.endswith('.csv')
            assert not errors,errors
            print('PASS: stock browser quota blocks draft/post, lost draft and wrong document acknowledgement safely replay, HTML 409 retains pending, warehouse-bound inventory, receipt/edit/post, transfer, controlled writeoff, zero count, void, balances/movements CSV.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
