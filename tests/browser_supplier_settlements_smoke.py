"""Actual Chromium return and documented journal with synthetic records."""
import os,sys,tempfile,uuid
from pathlib import Path
from datetime import timedelta
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-settlements-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='settlements-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser
    from stock_models import StockWarehouse,StockProduct,StockSupplier,StockBalance,StockDocument
    from settlement_models import SupplierReturn,SupplierEntry
    from batch_policy import business_date
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        for role in ('admin','warehouse'):
            db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
        main=StockWarehouse(name='Main',name_key='main',active=True);vendor=StockSupplier(name='Vendor',name_key='vendor',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=3000,active=True,expiry_required=False)
        db.session.add_all([main,vendor,flour]);db.session.commit()
        flour_id,main_id,vendor_id=flour.id,main.id,vendor.id
        expires=(business_date()-timedelta(days=1)).isoformat()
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
                page.on('dialog',lambda dialog:dialog.accept())
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');page.goto(base+'/supplier-returns')
                return page
            admin=staff('admin',390)
            csrf=admin.locator('meta[name=csrf-token]').get_attribute('content')
            def post(path,data):
                r=admin.request.post(base+path,data=data,headers={'X-CSRFToken':csrf,'Idempotency-Key':str(uuid.uuid4())})
                assert r.status==200,r.text()
                return r.json()
            receipt=post('/api/stock/documents',dict(type='receipt',from_warehouse_id=None,to_warehouse_id=main_id,supplier_id=vendor_id,
                reason='Synthetic receipt',reference='INV',lines=[dict(product_id=flour_id,quantity='1',unit='kg',batch_code='OLD',expires_on=expires,receipt_cost='2.01')]))['document_id']
            post('/api/stock/documents/'+str(receipt)+'/post',dict(revision=0,reason='Actually received'))
            admin.reload()
            expect(admin.locator('#layers')).to_contain_text('OLD')
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            admin.get_by_role('button',name='Подготовить возврат').click()
            admin.locator('#returnQuantity').fill('0.5')
            admin.locator('#returnReference').fill('RT synthetic')
            admin.locator('#returnReason').fill('Returned to Vendor')
            def lost_response(route):
                if route.request.method=='POST':
                    r=route.fetch();assert r.status==200,r.text()
                    route.abort()
                else:route.continue_()
            admin.route('**/api/supplier-returns',lost_response)
            admin.get_by_role('button',name='Провести возврат').click()
            expect(admin.locator('#error')).to_contain_text('Нет связи')
            admin.unroute('**/api/supplier-returns')
            admin.reload();expect(admin.locator('#pending')).to_be_visible()
            admin.get_by_role('button',name='Повторить запрос').click()
            expect(admin.locator('#message')).to_contain_text('повтор не создал дубля')
            expect(admin.locator('#returns')).to_contain_text('1,00 ₽')
            expect(admin.locator('#layers')).to_contain_text('0.5 кг')
            admin.locator('#returns a').first.click()
            expect(admin.locator('#documentTitle')).to_contain_text('Возврат поставщику')
            admin.get_by_role('link',name='Возврат поставщику Vendor',exact=False).click()
            expect(admin.locator('#returns')).to_contain_text('RT synthetic')
            admin.get_by_role('link',name='Взаиморасчёты').click()
            admin.locator('#ledgerSupplier').select_option(str(vendor_id))
            expect(admin.locator('#balance')).to_contain_text('не установлены')
            admin.locator('#receipt').select_option(str(receipt))
            admin.locator('#amount').fill('10.25')
            admin.locator('#entryReference').fill('INV-001')
            admin.locator('#entryReason').fill('Confirmed invoice, distinct from stock price')
            admin.locator('#confirmed').check()
            admin.get_by_role('button',name='Записать в журнал').click()
            expect(admin.locator('#balance')).to_contain_text('10,25 ₽')
            admin.locator('#kind').select_option('credit')
            admin.locator('#creditReturn').select_option('1')
            admin.locator('#amount').fill('2.00')
            admin.locator('#entryReference').fill('CREDIT-001')
            admin.locator('#entryReason').fill('Confirmed independent supplier credit')
            admin.locator('#confirmed').check()
            admin.get_by_role('button',name='Записать в журнал').click()
            expect(admin.locator('#balance')).to_contain_text('8,25 ₽')
            admin.locator('#entries tr').filter(has_text='CREDIT-001').get_by_role('button',name='Сторнировать').click()
            admin.locator('#reverseReference').fill('FIX-001')
            admin.locator('#reverseReason').fill('Correct supplier document')
            admin.locator('#reverseConfirmed').check()
            admin.get_by_role('button',name='Записать сторно').click()
            expect(admin.locator('#balance')).to_contain_text('10,25 ₽')
            expect(admin.locator('#entries')).to_contain_text('Сторнировано')
            with admin.expect_download() as downloaded:
                admin.get_by_role('link',name='CSV журнала').click()
            assert downloaded.value.suggested_filename=='supplier_settlements.csv'
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            warehouse=staff('warehouse',320)
            expect(warehouse.locator('#returns')).to_contain_text('RT synthetic')
            expect(warehouse.get_by_role('button',name='Подготовить возврат')).to_have_count(0)
            expect(warehouse.get_by_role('link',name='Взаиморасчёты')).to_have_count(0)
            assert warehouse.goto(base+'/supplier-settlements').status==403
            with app.app_context():
                assert SupplierReturn.query.count()==1 and SupplierEntry.query.count()==3
                assert StockDocument.query.filter_by(doc_type='writeoff').count()==1
                assert db.session.get(StockBalance,(main_id,flour_id)).quantity_base==500
            assert not errors,errors
            browser.close()
            print('PASS: real mobile supplier return from expired receipt, lost-response idempotency, exact stock cost and cross-links; separate invoice, confirmed credit, reversal, CSV and warehouse ACL.')
    finally:
        server.shutdown();thread.join()
