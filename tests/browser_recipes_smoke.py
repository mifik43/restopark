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
            manager=staff('manager',int(os.getenv('RECIPE_VIEWPORT_WIDTH','1100')));manager.goto(base+'/recipes');manager.locator('#menuItem').select_option(label='Synthetic Soup');manager.locator('#newRecipe').click();manager.locator('#recipeWarehouse').select_option(label='Main stock');manager.locator('#outputLabel').fill('One bowl');manager.locator('#instructions').fill('Fixture cook v1');manager.locator('#reason').fill('First norm')
            manager.get_by_label('Extra · Cheese').check()
            for gross,net,scope in [('0.5','0.4','Базовый состав'),('0.25','0.2','Extra · Cheese')]:
                manager.get_by_role('button',name='Добавить ингредиент').click();row=manager.locator('#ingredients .line').last;row.get_by_label('Состав').select_option(label=scope);row.get_by_label('Ингредиент').select_option(label='FLOUR · Flour');row.get_by_label('Брутто').fill(gross);row.get_by_label('Нетто').fill(net)
            # Baseline ignored denied storage: committed once on a lost reply,
            # forgot the UUID on reload, and created a duplicate draft version.
            from recipe_models import RecipeVersion,RecipeOperation
            keys=[];manager.on('request',lambda r:keys.append(r.headers.get('idempotency-key')) if r.method=='POST' and r.url.endswith('/api/recipes/versions') else None)
            manager.evaluate("()=>{window.savedSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-recipes-pending-v1-'))throw new DOMException('quota','QuotaExceededError');return window.savedSetItem.call(this,k,v)}}")
            manager.get_by_role('button',name='Сохранить черновик').click();expect(manager.locator('#pending')).to_contain_text('Ключ повтора не сохранён');expect(manager.locator('#error')).to_contain_text('Запрос не отправлен');assert not keys
            expect(manager.locator('#instructions')).to_have_value('Fixture cook v1');expect(manager.locator('#instructions')).to_be_disabled();expect(manager.locator('#menuItem')).to_be_disabled()
            with app.app_context():assert RecipeVersion.query.count()==RecipeOperation.query.count()==0
            manager.evaluate("()=>{Storage.prototype.setItem=window.savedSetItem;delete window.savedSetItem}")
            def fake_create_receipt(route):
                sent=route.request.headers['idempotency-key'];route.fulfill(status=200,json={'recipe_id':987,'request_key':sent,'operation':'create','menu_item_id':999,'revision':0,'status':'draft','replayed':False})
            manager.route('**/api/recipes/versions',fake_create_receipt,times=1);manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#error')).to_contain_text('Ответ операции не подтверждён');expect(manager.locator('#pending')).to_be_visible()
            manager.route('**/api/recipes/versions',lambda route:route.fulfill(status=409,json={'error':'Unverified conflict'}),times=1);manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#error')).to_contain_text('Unverified conflict');expect(manager.locator('#pending')).to_be_visible()
            with app.app_context():assert RecipeVersion.query.count()==0
            manager.route('**/api/recipes/versions',drop_reply,times=1);manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#error')).to_contain_text('temporary network failure');expect(manager.locator('#pending')).to_be_visible();assert len(keys)==3 and len(set(keys))==1
            with app.app_context():assert RecipeVersion.query.count()==RecipeOperation.query.count()==1
            manager.reload();expect(manager.locator('#pending')).to_be_visible();expect(manager.locator('#newRecipe')).to_be_disabled()
            # A confirmed replay whose local pending removal fails must retain
            # the same UUID instead of allowing an accidental second draft.
            manager.evaluate("()=>{window.savedRemoveItem=Storage.prototype.removeItem;Storage.prototype.removeItem=function(k){if(k.startsWith('restopark-recipes-pending-v1-'))throw new DOMException('quota','QuotaExceededError');return window.savedRemoveItem.call(this,k)}}")
            manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#error')).to_contain_text('Не удалось освободить сохранённый ключ');expect(manager.locator('#pending')).to_be_visible();assert len(keys)==4 and len(set(keys))==1
            with app.app_context():assert RecipeVersion.query.count()==RecipeOperation.query.count()==1
            manager.evaluate("()=>{Storage.prototype.removeItem=window.savedRemoveItem;delete window.savedRemoveItem}")
            manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#pending')).to_be_hidden();expect(manager.locator('#recipeDetail')).to_contain_text('Черновик');assert len(keys)==5 and len(set(keys))==1
            with app.app_context():assert RecipeVersion.query.count()==RecipeOperation.query.count()==1
            # A real, exact pre-commit publish rejection remains actionable.
            # Add an unreviewed modifier in the synthetic catalogue only.
            with app.app_context():
                option=ModifierOption(group_id=ModifierGroup.query.one().id,name='New option',price_delta=5,active=True);db.session.add(option);db.session.flush();extra_id=option.id;db.session.commit()
            manager.get_by_role('button',name='Опубликовать',exact=True).click();d=manager.locator('dialog');d.get_by_label('Причина').fill('Review new option');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#error')).to_contain_text('Подтвердите состав каждого активного варианта');expect(manager.locator('#pending')).to_be_hidden();expect(manager.locator('#recipeDetail')).to_contain_text('Черновик')
            with app.app_context():
                assert RecipeVersion.query.count()==RecipeOperation.query.count()==1 and RecipeVersion.query.one().status=='draft'
                db.session.get(ModifierOption,extra_id).active=False;db.session.commit()
            manager.locator('#refresh').click();expect(manager.get_by_role('button',name='Опубликовать',exact=True)).to_be_enabled()
            def publish(page):
                page.get_by_role('button',name='Опубликовать',exact=True).click();d=page.locator('dialog');d.get_by_label('Причина').fill('Published by fixture');d.get_by_role('button',name='Подтвердить').click();expect(page.locator('#recipeDetail')).to_contain_text('Опубликована')
            def fake_publish_receipt(route):
                sent=route.request.headers['idempotency-key'];body=route.request.post_data_json;ident=int(route.request.url.split('/')[-2]);route.fulfill(status=200,json={'recipe_id':ident,'request_key':sent,'operation':'publish','menu_item_id':1,'revision':body['revision']+2,'status':'published','replayed':False})
            manager.route('**/api/recipes/versions/*/publish',fake_publish_receipt,times=1);manager.get_by_role('button',name='Опубликовать',exact=True).click();d=manager.locator('dialog');d.get_by_label('Причина').fill('Published by fixture');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#error')).to_contain_text('Ответ операции не подтверждён');expect(manager.locator('#pending')).to_be_visible()
            with app.app_context():assert RecipeVersion.query.one().status=='draft' and RecipeOperation.query.count()==1
            manager.route('**/api/recipes/versions/*/publish',drop_reply,times=1);manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#error')).to_contain_text('temporary network failure');expect(manager.locator('#pending')).to_be_visible()
            # Simulate the legacy pending schema (URL/body/key only) after a
            # committed-but-unacknowledged publish. Recover the exact version's
            # dish via a safe GET before replaying the same UUID.
            manager.evaluate("()=>{const k=Object.keys(sessionStorage).find(x=>x.startsWith('restopark-recipes-pending-v1-')),p=JSON.parse(sessionStorage.getItem(k));delete p.menuId;sessionStorage.setItem(k,JSON.stringify(p))}")
            manager.reload();expect(manager.locator('#pending')).to_be_visible();manager.get_by_role('button',name='Повторить операцию').click();expect(manager.locator('#recipeDetail')).to_contain_text('Опубликована');expect(manager.locator('#pending')).to_be_hidden()
            with app.app_context():assert RecipeVersion.query.one().status=='published' and RecipeOperation.query.count()==2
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
            # Reading an open recipe via keyboard continues across the next
            # actual queue refresh; its controls must not move to another dish.
            summary=old.locator('summary');summary.focus();expect(summary).to_be_focused()
            kitchen.evaluate("""()=>{window.recipeRefresh=0;new MutationObserver(()=>window.recipeRefresh++)
                .observe(document.getElementById('ordersContainer'),{childList:true})}""")
            with kitchen.expect_response(lambda r:r.url.endswith('/api/orders/active') and r.status==200,timeout=10000):
                pass
            kitchen.wait_for_function('window.recipeRefresh>0')
            expect(summary).to_be_focused();expect(old.locator('details')).to_have_attribute('open','')
            expect(old).to_contain_text('Fixture cook v1')
            kitchen.route('**/api/order/*/items/*/status',drop_reply,times=1);old.get_by_role('button',name='Начать готовить').click();expect(old).to_contain_text('Сырьё списано')
            new.get_by_role('button',name='Начать готовить').click();expect(kitchen.locator('#actionError')).to_contain_text('Недостаточный остаток');expect(new.get_by_role('button',name='Начать готовить')).to_be_visible()
            warehouse=staff('warehouse');expect(warehouse.locator('h1')).to_contain_text('Склад');warehouse.get_by_role('button',name='Движения').click();expect(warehouse.locator('#movementRows tr')).to_have_count(2);expect(warehouse.locator('#movementRows')).to_contain_text('Автосписание по техкарте')
            warehouse.get_by_role('button',name='Остатки').click();expect(warehouse.locator('#balanceRows')).to_contain_text('1.25')
            warehouse.goto(base+'/recipes');warehouse.locator('#menuItem').select_option(label='Synthetic Soup');warehouse.locator('#versions button').first.click();expect(warehouse.locator('#recipeForm')).to_have_count(0)
            manager.get_by_role('button',name='Снять с публикации').click();d=manager.locator('dialog');expect(d).to_contain_text('будут заблокированы');d.get_by_label('Причина').fill('Temporary stop');d.get_by_role('button',name='Подтвердить').click();expect(manager.locator('#menuStatus')).to_contain_text('заблокированы')
            guest.reload();add_cheese(guest,'.add-to-cart');guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#toast')).to_contain_text('снята с публикации')
            # After the normal kitchen/stock workflow, test recipe context using a second dish.
            with app.app_context():
                db.session.add(MenuItem(name='Synthetic Salad',price=150,category_id=Category.query.one().id,is_available=True));db.session.commit()
            for width in (320,1100):
                page=staff('manager',width);page.goto(base+'/recipes');page.locator('#menuItem').select_option(label='Synthetic Soup')
                expect(page.locator('#versions button')).to_have_count(2)
                page.locator('#versions button').first.click();expect(page.locator('#recipeTitle')).to_contain_text('Версия 2')
                # Failed version read must not leave the previous version editable/copyable.
                page.route('**/api/recipes/versions/*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"version unavailable"}'),times=1)
                page.locator('#versions button').last.click();expect(page.locator('#error')).to_contain_text('version unavailable')
                expect(page.locator('#recipeDetail button')).to_have_count(0)
                expect(page.locator('#recipeDetail')).not_to_contain_text('Fixture cook v2')
                page.locator('#refresh').click();expect(page.locator('#recipeTitle')).to_contain_text('Версия 1');expect(page.locator('#recipeDetail')).to_contain_text('Fixture cook v1')
                # Failure switching to another dish must not expose the old dish's versions or allow copying its recipe into this dish.
                page.route('**/api/recipes/versions?menu_item_id=*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"list unavailable"}'),times=1)
                page.locator('#menuItem').select_option(label='Synthetic Salad');expect(page.locator('#error')).to_contain_text('list unavailable')
                expect(page.locator('#versions button')).to_have_count(0);expect(page.locator('#recipeDetail button')).to_have_count(0)
                expect(page.locator('#newRecipe')).to_be_disabled();expect(page.locator('#recipeDetail')).not_to_contain_text('Fixture cook v1')
                page.locator('#refresh').click();expect(page.locator('#versions')).to_contain_text('Техкарты ещё не созданы');expect(page.locator('#newRecipe')).to_be_enabled()
                page.locator('#newRecipe').click();expect(page.locator('#recipeForm')).to_be_visible();expect(page.locator('#instructions')).to_have_value('')
                page.locator('#cancelEdit').click();page.locator('#menuItem').select_option(label='Synthetic Soup');expect(page.locator('#versions button')).to_have_count(2)
                # 200 response with another version must not be used, even if it is from the same dish.
                page.locator('#versions button').first.click();expect(page.locator('#recipeTitle')).to_contain_text('Версия 2')
                ids=page.evaluate("fetch('/api/recipes/versions?menu_item_id='+document.querySelector('#menuItem').value).then(r=>r.json()).then(d=>d.versions.map(v=>v.id))")
                old=page.request.get(base+'/api/recipes/versions/'+str(ids[0])).json()
                page.route('**/api/recipes/versions/'+str(ids[1]),lambda route:route.fulfill(status=200,json=old),times=1)
                page.locator('#versions button').last.click();expect(page.locator('#error')).to_contain_text('не соответствует')
                expect(page.locator('#recipeDetail button')).to_have_count(0)
                page.locator('#refresh').click();expect(page.locator('#recipeTitle')).to_contain_text('Версия 1')
                # Even a successful but mismatched dish list cannot populate the new dish.
                soup=page.locator('#menuItem').input_value()
                salad=page.locator('#menuItem option').filter(has_text='Synthetic Salad').get_attribute('value')
                soup_list=page.request.get(base+'/api/recipes/versions?menu_item_id='+soup).json()
                page.route('**/api/recipes/versions?menu_item_id='+salad,lambda route:route.fulfill(status=200,json=soup_list),times=1)
                page.locator('#menuItem').select_option(label='Synthetic Salad');expect(page.locator('#error')).to_contain_text('не соответствует выбранному блюду')
                expect(page.locator('#versions button')).to_have_count(0);expect(page.locator('#newRecipe')).to_be_disabled()
                page.locator('#refresh').click();expect(page.locator('#newRecipe')).to_be_enabled();page.locator('#newRecipe').click()
                page.locator('#instructions').fill('Unsaved salad notes')
                page.route('**/api/recipes/catalog',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"catalog unavailable"}'),times=1)
                page.locator('#refresh').click();expect(page.locator('#error')).to_contain_text('catalog unavailable')
                expect(page.locator('#recipeForm')).to_be_visible();expect(page.locator('#instructions')).to_have_value('Unsaved salad notes')
                expect(page.locator('#recipeForm button[type=submit]')).to_be_disabled()
                page.locator('#refresh').click();expect(page.locator('#recipeForm button[type=submit]')).to_be_enabled();expect(page.locator('#instructions')).to_have_value('Unsaved salad notes')
                page.locator('#cancelEdit').click();expect(page.locator('#recipeForm')).to_be_hidden();expect(page.locator('#newRecipe')).to_be_enabled()
                page.close()
            from recipe_models import RecipeVersion
            with app.app_context():
                assert RecipeVersion.query.count()==2, 'Read failures must not produce new versions'
            print('PASS: recipe context after failed/mismatched version and failed dish list, recovery at 320px and 1100px, no extra versions.')
            assert not errors,errors
            print('PASS: recipe browser publish versions, stock receipt, guest modifiers snapshot, KDS consumption replay and shortage, automatic origin and warehouse read-only.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
