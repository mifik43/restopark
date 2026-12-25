"""Real browser recipes regression on a fresh synthetic SQLite DB (never live)."""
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
with tempfile.TemporaryDirectory(prefix='rp-recipes-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import ModifierGroup,ModifierOption,db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','manager','cashier','kitchen','waiter','warehouse'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.flush();dish=MenuItem.query.one();g=ModifierGroup(menu_item_id=dish.id,name='Extra',min_select=0,max_select=1,active=True);db.session.add(g);db.session.flush();db.session.add(ModifierOption(group_id=g.id,name='Cheese',price_delta=10,active=True))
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
            admin.locator('#warehouseName').fill('Main stock');admin.locator('#warehouseForm button').click();expect(admin.locator('#warehouseList')).to_contain_text('Main stock')
            admin.locator('#supplierName').fill('Synthetic supplier');admin.locator('#supplierForm button').click();expect(admin.locator('#supplierList')).to_contain_text('Synthetic supplier')
            admin.get_by_role('button',name='Документы',exact=True).click();admin.locator('#newDocument').click();admin.locator('#toWarehouse').select_option(label='Main stock');admin.locator('#docSupplier').select_option(label='Synthetic supplier');admin.locator('#docReason').fill('Fixture receipt');admin.locator('#addLine').click();row=admin.locator('#docLines .line').first;row.get_by_label('Товар',exact=True).select_option(label='FLOUR · Flour');row.get_by_label('Количество',exact=True).fill('2');admin.get_by_role('button',name='Сохранить черновик').click();admin.get_by_role('button',name='Провести документ').click();d=admin.locator('dialog');d.get_by_label('Причина').fill('Receipt confirmed');d.get_by_role('button',name='Подтвердить').click();expect(admin.locator('#documentDetail')).to_contain_text('Проведён')
            manager=staff('manager');manager.goto(base+'/recipes');manager.locator('#menuItem').select_option(label='Synthetic Soup');manager.locator('#newRecipe').click();manager.locator('#recipeWarehouse').select_option(label='Main stock');manager.locator('#outputLabel').fill('One bowl');manager.locator('#instructions').fill('Fixture cook v1');manager.locator('#reason').fill('First norm')
            manager.get_by_label('Extra · Cheese').check()
            for gross,net,scope in [('0.5','0.4','Базовый состав'),('0.25','0.2','Extra · Cheese')]:
                manager.get_by_role('button',name='Добавить ингредиент').click();row=manager.locator('#ingredients .line').last;row.get_by_label('Состав').select_option(label=scope);row.get_by_label('Ингредиент').select_option(label='FLOUR · Flour');row.get_by_label('Брутто').fill(gross);row.get_by_label('Нетто').fill(net)
            manager.get_by_role('button',name='Сохранить черновик').click();expect(manager.locator('#recipeDetail')).to_contain_text('Черновик')
            def publish(page):
                page.get_by_role('button',name='Опубликовать',exact=True).click();d=page.locator('dialog');d.get_by_label('Причина').fill('Published by fixture');d.get_by_role('button',name='Подтвердить').click();expect(page.locator('#recipeDetail')).to_contain_text('Опубликована')
            manager.route('**/api/recipes/versions/*/publish',drop_reply,times=1);manager.get_by_role('button',name='Опубликовать',exact=True).click();d=manager.locator('dialog');d.get_by_label('Причина').fill('Published by fixture');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#pending')).to_be_visible();manager.reload();manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#recipeDetail')).to_contain_text('Опубликована')
            admin.goto(base+'/pos');admin.locator('#roomName').fill('Main');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main');admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableForm button').click();admin.locator('.table').click();admin.get_by_role('button',name='Открыть счёт').click();admin.get_by_role('button',name='QR для гостя').click();qr=admin.get_by_role('textbox',name='Ссылка для гостя');expect(qr).to_be_visible()
            guest=new_page(390);guest.goto(qr.input_value());expect(guest).to_have_url(base+'/menu')
            def add_cheese(page,selector):
                page.locator(selector).first.click();page.locator('dialog').get_by_text('Cheese',exact=False).click();page.get_by_role('button',name='Добавить в заказ').click()
            add_cheese(guest,'.add-to-cart');guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            manager.get_by_role('button',name='Копировать в новый черновик').click();manager.locator('#instructions').fill('Fixture cook v2');manager.locator('#reason').fill('New norm');manager.locator('#ingredients .line').first.get_by_label('Брутто').fill('1');manager.get_by_role('button',name='Сохранить черновик').click();expect(manager.locator('#recipeDetail')).to_contain_text('Черновик');publish(manager)
            expect(manager.locator('#versions')).to_contain_text('Архивная')
            add_cheese(admin,'#catalog button');admin.locator('#basket').get_by_role('button',name='+',exact=True).click();admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('2 заказов')
            kitchen=staff('kitchen');expect(kitchen.locator('.order-card')).to_have_count(2);old=kitchen.locator('.order-card').filter(has_text='Техкарта · версия 1');new=kitchen.locator('.order-card').filter(has_text='Техкарта · версия 2')
            old.locator('summary').click();expect(old).to_contain_text('Fixture cook v1');expect(old).to_contain_text('0.75')
            kitchen.route('**/api/order/*/items/*/status',drop_reply,times=1);old.get_by_role('button',name='Начать готовить').click();expect(old).to_contain_text('Сырьё списано')
            new.get_by_role('button',name='Начать готовить').click();expect(kitchen.locator('#actionError')).to_contain_text('Недостаточный остаток');expect(new.get_by_role('button',name='Начать готовить')).to_be_visible()
            warehouse=staff('warehouse');expect(warehouse.locator('h1')).to_contain_text('Склад');warehouse.get_by_role('button',name='Движения').click();expect(warehouse.locator('#movementRows tr')).to_have_count(2);expect(warehouse.locator('#movementRows')).to_contain_text('Автосписание по техкарте')
            warehouse.get_by_role('button',name='Остатки').click();expect(warehouse.locator('#balanceRows')).to_contain_text('1.25')
            warehouse.goto(base+'/recipes');warehouse.locator('#menuItem').select_option(label='Synthetic Soup');warehouse.locator('#versions button').first.click();expect(warehouse.locator('#recipeForm')).to_have_count(0)
            manager.get_by_role('button',name='Снять с публикации').click();d=manager.locator('dialog');expect(d).to_contain_text('будут заблокированы');d.get_by_label('Причина').fill('Temporary stop');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#menuStatus')).to_contain_text('заблокированы')
            guest.reload();add_cheese(guest,'.add-to-cart');guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#toast')).to_contain_text('снята с публикации')
            assert not errors,errors
            print('PASS: recipe browser publish versions, stock receipt, guest modifiers snapshot, KDS consumption replay and shortage, automatic origin and warehouse read-only.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
