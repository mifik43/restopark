"""Supplier UI: actual posted receipts and exact authored offers in Chromium."""
import os,sys,tempfile,uuid
from pathlib import Path
from datetime import timedelta
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-suppliers-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='suppliers-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser
    from stock_models import StockWarehouse,StockProduct,StockSupplier,StockDocument,StockMovement
    from purchase_models import PurchaseOrder
    from supplier_models import SupplierOffer,SupplierOfferOperation
    from batch_policy import business_date
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        admin=StaffUser(username='admin',role='admin',password_hash=generate_password_hash(password))
        warehouse_user=StaffUser(username='warehouse',role='warehouse',password_hash=generate_password_hash(password))
        main=StockWarehouse(name='Main',name_key='main',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=1000,active=True)
        vendor=StockSupplier(name='Alpha',name_key='alpha',active=True);vendor2=StockSupplier(name='Beta',name_key='beta',active=True)
        db.session.add_all([admin,warehouse_user,main,flour,vendor,vendor2]);db.session.commit()
        mid,pid,sid,sid2=main.id,flour.id,vendor.id,vendor2.id
        today=business_date();end=(today+timedelta(days=5)).isoformat()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
            errors=[]
            def staff(role,width):
                ctx=browser.new_context(viewport={'width':width,'height':844},accept_downloads=True)
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');page.goto(base+'/stock')
                return page
            page=staff('admin',320)
            t=page.locator('meta[name=csrf-token]').get_attribute('content')
            def post(path,payload):
                r=page.request.post(base+path,data=payload,headers={'X-CSRFToken':t,'Idempotency-Key':str(uuid.uuid4())})
                assert r.ok,r.text()
                return r.json()
            # Genuine synthetic purchase receipt, not a seeded phantom price.
            oid=post('/api/purchases/orders',dict(warehouse_id=mid,supplier_id=sid,due_on=today.isoformat(),reason='Fixture',lines=[
                dict(product_id=pid,quantity='1',planned_cost='999')]))['order_id']
            post(f'/api/purchases/orders/{oid}/approve',dict(revision=0,reason='Fixture approval'))
            post(f'/api/purchases/orders/{oid}/receive',dict(revision=1,reason='Received fixture',reference='INV-1',lines=[
                dict(product_id=pid,quantity='1000',unit='g',receipt_cost='8')]))
            page.goto(base+f'/suppliers?product_id={pid}')
            expect(page.locator('.supplier-history-row')).to_contain_text('8,00 ₽')
            expect(page.locator('.supplier-history-row')).not_to_contain_text('999')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            with page.expect_download() as downloaded:
                page.get_by_role('link',name='Скачать CSV истории').click()
            assert '8.00' in Path(downloaded.value.path()).read_text('utf-8-sig')
            page.get_by_role('link',name='Предложения и сравнение').click()
            def add(supplier,q,price,reference):
                form=page.locator('.offer-form')
                form.locator('[name=product_id]').select_option(str(pid))
                form.locator('[name=supplier_id]').select_option(str(supplier))
                form.locator('[name=quantity]').fill(q)
                form.locator('[name=input_unit]').select_option('kg')
                form.locator('[name=total]').fill(price)
                form.locator('[name=reference]').fill(reference)
                form.locator('[name=valid_until]').fill(end)
                form.get_by_role('button',name='Записать предложение').click()
                expect(page.locator('.offer-row').filter(has_text=reference)).to_be_visible()
            add(sid,'1','7','Quote A');add(sid2,'1','6','Quote B');add(sid,'10','20','Quote C')
            page.locator('.supplier-filter [name=quantity]').fill('1')
            page.locator('.supplier-filter').get_by_role('button',name='Показать').click()
            expect(page.locator('.offer-row.best')).to_contain_text('Quote B')
            expect(page.locator('.offer-row').filter(has_text='Quote C')).to_contain_text('Другой объём')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            row=page.locator('.offer-row.best');row.get_by_text('Отозвать',exact=True).click()
            row.locator('[name=reason]').fill('Supplier changed terms')
            row.get_by_role('button',name='Подтвердить отзыв').click()
            expect(page.locator('.offer-row').filter(has_text='Quote B')).to_contain_text('Отозвано')
            page.get_by_role('link',name='Надёжность поставок').click()
            expect(page.locator('.performance-row')).to_contain_text('100,00%')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            worker=staff('warehouse',390)
            assert worker.goto(base+'/suppliers').status==403
            assert not errors,errors
            browser.close()
        with app.app_context():
            assert StockDocument.query.count()==1 and StockMovement.query.count()==1 and PurchaseOrder.query.count()==1
            assert SupplierOffer.query.count()==3 and SupplierOfferOperation.query.count()==4
        print('PASS: supplier browser (320px), actual stock price, CSV, exact offer ranking, withdrawal, reliability, roles, no phantom purchase.')
    finally:
        server.shutdown();thread.join(timeout=3)
