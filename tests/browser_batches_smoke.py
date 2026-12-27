"""Real Chromium stock UI on disposable synthetic SQLite."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-batches-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='batch-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,StaffUser
    from batch_policy import business_date
    password='synthetic-browser-password'
    with app.app_context():
        db.create_all()
        for role in ('admin','warehouse'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
        db.session.commit()
        today=business_date()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs);errors=[]
            def staff(role,width=1120):
                ctx=browser.new_context(viewport={'width':width,'height':844})
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state()
                page.goto(base+'/stock');return page
            def post_document(page):
                page.get_by_role('button',name='Провести документ').click()
                dialog=page.locator('dialog');dialog.get_by_label('Причина').fill('Synthetic confirmation')
                dialog.get_by_role('button',name='Подтвердить').click()
                expect(page.locator('#documentDetail')).to_contain_text('Проведён')

            admin=staff('admin');admin.get_by_role('button',name='Справочники').click()
            admin.locator('#productSku').fill('MILK');admin.locator('#productName').fill('Milk');admin.locator('#productUnit').select_option('l')
            admin.locator('#productExpiryRequired').check();admin.locator('#productForm button').click()
            expect(admin.locator('#productRows')).to_contain_text('Milk')
            admin.locator('#warehouseName').fill('Main');admin.locator('#warehouseForm button').click();expect(admin.locator('#warehouseList')).to_contain_text('Main')
            admin.locator('#supplierName').fill('Vendor');admin.locator('#supplierForm button').click();expect(admin.locator('#supplierList')).to_contain_text('Vendor')
            warehouse=staff('warehouse',width=480)
            warehouse.get_by_role('button',name='Документы',exact=True).click();warehouse.locator('#newDocument').click()
            warehouse.locator('#toWarehouse').select_option(label='Main');warehouse.locator('#docSupplier').select_option(label='Vendor')
            warehouse.locator('#docReason').fill('Synthetic receipt')
            for index,(code,offset) in enumerate((('EXPIRED',-1),('SOON',2))):
                warehouse.locator('#addLine').click();row=warehouse.locator('#docLines .line').nth(index)
                row.get_by_label('Товар',exact=True).select_option(label='MILK · Milk')
                row.get_by_label('Количество',exact=True).fill('1')
                row.get_by_label('Сумма строки, ₽').fill('10.00')
                row.get_by_label('Номер партии').fill(code)
                row.get_by_label('Годен до (включительно)').fill((today+timedelta(days=offset)).isoformat())
            warehouse.get_by_role('button',name='Сохранить черновик').click();expect(warehouse.locator('#documentDetail')).to_contain_text('EXPIRED')
            post_document(warehouse)
            expect(warehouse.locator('#batchAlert')).to_contain_text('Просрочено: 1')
            warehouse.get_by_role('button',name='Партии и сроки').click()
            expect(warehouse.locator('#batchSummary')).to_contain_text('Просрочено: 1')
            expect(warehouse.locator('#batchRows')).to_contain_text('SOON')
            warehouse.locator('#batchState').select_option('expired');warehouse.locator('#batchFilter').click()
            expect(warehouse.locator('#batchRows tr')).to_have_count(1)
            row=warehouse.locator('#batchRows tr').filter(has_text='EXPIRED')
            expect(row).to_contain_text('Недоступно к использованию')
            row.get_by_role('button',name='Проследить').click();expect(warehouse.locator('#batchTrace')).to_contain_text('EXPIRED')
            expect(warehouse.locator('#batchTrace').get_by_role('button',name='Приход',exact=False)).to_be_visible()
            row.get_by_role('button',name='Подготовить списание').click();expect(warehouse.locator('#docLines')).to_contain_text('Конкретная партия #')
            expect(warehouse.locator('#docReason')).to_have_value('Просроченная партия EXPIRED')
            warehouse.get_by_role('button',name='Сохранить черновик').click();expect(warehouse.locator('#documentDetail')).to_contain_text('Черновик')
            expect(warehouse.get_by_role('button',name='Провести документ')).to_have_count(0)
            admin.goto(base+'/stock');admin.get_by_role('button',name='Документы',exact=True).click()
            admin.locator('#documentList button').filter(has_text='Списание').first.click();post_document(admin)
            expect(admin.locator('#documentDetail')).to_contain_text('EXPIRED')
            admin.get_by_role('button',name='Партии и сроки').click();expect(admin.locator('#batchSummary')).to_contain_text('Просрочено: 0')
            expect(admin.locator('#batchRows')).to_contain_text('SOON');expect(admin.locator('#batchRows')).not_to_contain_text('EXPIRED')
            admin.get_by_role('button',name='Остатки').click();expect(admin.locator('#balanceRows')).to_contain_text('1 л')
            assert not errors,errors
            print('PASS: tracked product, multi-batch receipt, expiry list, trace, explicit batch disposal and role-separated posting.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
