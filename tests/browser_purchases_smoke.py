"""Real staff browser, synthetic purchase need, partial acceptance and lost response."""
import os,sys,tempfile
from pathlib import Path
from datetime import timedelta
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-purchases-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='purchase-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser
    from stock_models import StockWarehouse,StockProduct,StockSupplier,StockBalance,StockDocument
    from cost_models import StockCostLayer
    from purchase_models import PurchaseOrder,PurchaseReceipt
    from batch_policy import business_date
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        for role in ('admin','warehouse'):
            db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
        main=StockWarehouse(name='Main',name_key='main',active=True);vendor=StockSupplier(name='Vendor',name_key='vendor',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=3000,active=True,expiry_required=False)
        db.session.add_all([main,vendor,flour]);db.session.flush()
        db.session.add(StockBalance(warehouse_id=main.id,product_id=flour.id,quantity_base=1000,revision=1))
        db.session.add(StockCostLayer(warehouse_id=main.id,product_id=flour.id,origin='opening',
            original_quantity_base=1000,remaining_quantity_base=1000,original_cost_kopecks=100,remaining_cost_kopecks=100))
        db.session.commit()
        flour_id,main_id,vendor_id=flour.id,main.id,vendor.id
        expires=(business_date()+timedelta(days=5)).isoformat()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
            errors=[]
            def staff(role,width):
                ctx=browser.new_context(viewport={'width':width,'height':844})
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda dialog:dialog.accept('Confirmed browser test') if dialog.type=='prompt' else dialog.accept())
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');page.goto(base+'/stock')
                page.get_by_role('link',name='Закупки').click()
                expect(page.locator('#needsRows')).to_contain_text('Flour')
                return page
            admin=staff('admin',390)
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            expect(admin.locator('#needsRows tr').filter(has_text='Flour')).to_contain_text('2 кг')
            admin.get_by_role('checkbox',name='Выбрать Flour').check()
            admin.locator('#newFromNeeds').click()
            expect(admin.locator('#draftLines input').first).to_have_value('2')
            admin.locator('#draftSupplier').select_option(str(vendor_id))
            admin.locator('#draftLines input').nth(1).fill('19.99')
            admin.locator('#draftReason').fill('Replenish minimum')
            admin.get_by_role('button',name='Сохранить черновик').click()
            expect(admin.locator('#detailTitle')).to_contain_text('Черновик')
            admin.get_by_role('button',name='Утвердить заказ').click()
            expect(admin.locator('#detailTitle')).to_contain_text('Утверждён')
            admin.locator('[data-tab=needs]').click()
            expect(admin.locator('#needsRows tr').filter(has_text='Flour')).to_contain_text('2 / 0 кг')
            warehouse=staff('warehouse',320)
            expect(warehouse.locator('#newOrder')).to_have_count(0)
            warehouse.locator('[data-tab=orders]').click()
            warehouse.locator('#orderList button').first.click()
            expect(warehouse.locator('#detailTitle')).to_contain_text('Утверждён')
            expect(warehouse.get_by_role('button',name='Утвердить заказ')).to_have_count(0)
            warehouse.get_by_role('button',name='Принять поставку').click()
            warehouse.locator('#invoice').fill('Invoice A')
            warehouse.locator('#receiptReason').fill('Actual partial delivery')
            warehouse.locator('#receiptLines select').first.select_option(str(flour_id))
            warehouse.locator('#receiptLines input').nth(0).fill('0.75')
            warehouse.locator('#receiptLines input').nth(1).fill('4.01')
            warehouse.locator('#receiptLines input').nth(2).fill('LOT-A')
            warehouse.locator('#receiptLines input').nth(4).fill(expires)
            def lost_response(route):
                r=route.fetch();assert r.status==200,r.text()
                route.abort()
            warehouse.route('**/api/purchases/orders/*/receive',lost_response,times=1)
            warehouse.get_by_role('button',name='Провести приёмку').click()
            expect(warehouse.locator('#error')).to_contain_text('Нет связи')
            warehouse.reload()
            expect(warehouse.locator('#pending')).to_be_visible()
            warehouse.get_by_role('button',name='Повторить запрос').click()
            expect(warehouse.locator('#message')).to_contain_text('повтор не создал дубль')
            expect(warehouse.locator('#detailTitle')).to_contain_text('Частично принят')
            expect(warehouse.locator('#orderDetail')).to_contain_text('4,01')
            warehouse.get_by_role('button',name='Принять поставку').click()
            warehouse.locator('#fillRemaining').click()
            expect(warehouse.locator('#receiptLines input').first).to_have_value('1.25')
            warehouse.locator('#invoice').fill('Invoice B')
            warehouse.locator('#receiptReason').fill('Actual remaining delivery')
            warehouse.locator('#receiptLines input').nth(1).fill('6')
            warehouse.locator('#receiptLines input').nth(2).fill('LOT-B')
            warehouse.locator('#receiptLines input').nth(4).fill(expires)
            warehouse.get_by_role('button',name='Провести приёмку').click()
            expect(warehouse.locator('#detailTitle')).to_contain_text('Получен полностью')
            expect(warehouse.locator('#orderDetail')).to_contain_text('10,01')
            expect(warehouse.locator('#orderDetail')).to_contain_text('−9,98')
            assert warehouse.evaluate('document.documentElement.scrollWidth <= innerWidth')
            warehouse.get_by_role('link',name='Открыть складской приход',exact=False).first.click()
            expect(warehouse.locator('#documentDetail')).to_contain_text('LOT-B')
            warehouse.get_by_role('link',name='Заказ поставщику',exact=False).click()
            expect(warehouse.locator('#detailTitle')).to_contain_text('Получен полностью')
            with app.app_context():
                assert PurchaseOrder.query.count()==1 and PurchaseReceipt.query.count()==2
                assert StockDocument.query.filter_by(doc_type='receipt').count()==2
                assert db.session.get(StockBalance,(main_id,flour_id)).quantity_base==3000
            assert not errors,errors
            browser.close()
            print('PASS: real mobile procurement recommendation to draft/approval, warehouse ACL, partial receipt, lost response/reload idempotency, exact cost, received lots and stock links.')
    finally:
        server.shutdown();thread.join()
