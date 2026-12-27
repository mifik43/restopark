"""Real mobile workspace role navigation, loss report, CSV and document detail."""
import os,sys,tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-workspace-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='workspace-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser
    from stock_models import StockWarehouse,StockProduct,StockSupplier,StockDocument,StockMovement
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        for role in ('admin','warehouse','kitchen','waiter','cashier'):
            db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
        main=StockWarehouse(name='Main',name_key='main',active=True)
        vendor=StockSupplier(name='Supplier',name_key='supplier',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=1000,active=True)
        db.session.add_all([main,vendor,flour]);db.session.commit()
        mid,pid,sid=main.id,flour.id,vendor.id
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
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');return page
            admin=staff('admin',320)
            admin.get_by_role('link',name='Рабочие разделы').click()
            expect(admin.get_by_role('heading',name='Рабочие разделы')).to_be_visible()
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            expect(admin.get_by_role('link',name='Поставщики История цен и предложения')).to_be_visible()
            admin.get_by_role('link',name='Склад Остатки и документы').click()
            csrf=admin.locator('meta[name=csrf-token]').get_attribute('content')
            def post(path,data):
                r=admin.request.post(base+path,data=data,headers={'X-CSRFToken':csrf,'Idempotency-Key':str(uuid.uuid4())})
                assert r.ok,(path,r.status,r.text())
                return r.json()
            rid=post('/api/stock/documents',dict(type='receipt',to_warehouse_id=mid,supplier_id=sid,reason='Synthetic receipt',
                reference='INV',lines=[dict(product_id=pid,quantity='2',unit='kg',receipt_cost='20')]))['document_id']
            post(f'/api/stock/documents/{rid}/post',dict(revision=0,reason='Confirmed'))
            did=post('/api/stock/documents',dict(type='writeoff',from_warehouse_id=mid,reason='Spoiled synthetic stock',
                lines=[dict(product_id=pid,quantity='0.5',unit='kg')]))['document_id']
            post(f'/api/stock/documents/{did}/post',dict(revision=0,reason='Confirmed'))
            admin.get_by_role('link',name='Рабочие разделы').click()
            admin.get_by_role('link',name='Потери и списания Недостачи, отмены и выход производства').click()
            expect(admin.locator('.summary-row')).to_contain_text('0,5 кг')
            expect(admin.locator('.summary-row')).to_contain_text('5,00 ₽')
            expect(admin.locator('.detail-row')).to_contain_text('Spoiled synthetic stock')
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            with admin.expect_download() as download:admin.get_by_role('link',name='Скачать сводку CSV').click()
            assert 'Flour' in Path(download.value.path()).read_text('utf-8-sig')
            admin.locator('.detail-row a').click()
            expect(admin.locator('#documentDetail')).to_contain_text('Spoiled synthetic stock')
            for role,width in (('warehouse',320),('kitchen',360),('waiter',390),('cashier',320)):
                page=staff(role,width);page.goto(base+'/workspace')
                expect(page.locator('a[href="/personnel"]')).to_have_count(1)
                expect(page.locator('a[href="/losses"]')).to_have_count(0)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert page.goto(base+'/losses').status==403
            assert not errors,errors
            browser.close()
        with app.app_context():
            assert StockDocument.query.count()==2 and StockMovement.query.count()==2
        print('PASS: role-aware mobile workspace, loss report, real stock writeoff, CSV and document trace')
    finally:
        server.shutdown();thread.join(timeout=3)
