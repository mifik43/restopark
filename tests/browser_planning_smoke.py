"""Actual Chromium visits responsive manager planning and download, synthetic DB."""
import os,sys,tempfile
from pathlib import Path
from datetime import timedelta
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-planning-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='planning-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser,Category,MenuItem,Order,OrderItem
    from stock_models import StockWarehouse,StockProduct,StockBalance,StockDocument,StockMovement
    from cost_models import StockCostLayer
    from recipe_models import RecipeVersion,RecipeIngredient
    from purchase_models import PurchaseOrder
    from batch_policy import business_date
    from planning import local_utc
    from pos import now_utc
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        admin=StaffUser(username='admin',role='admin',password_hash=generate_password_hash(password))
        warehouse_user=StaffUser(username='warehouse',role='warehouse',password_hash=generate_password_hash(password))
        main=StockWarehouse(name='Main',name_key='main',active=True)
        reserve=StockWarehouse(name='Reserve',name_key='reserve',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=1000,active=True)
        category=Category(name='Test',slug='test')
        db.session.add_all([admin,warehouse_user,main,reserve,flour,category]);db.session.flush()
        soup=MenuItem(name='Soup',price=250,category_id=category.id,is_available=True)
        new_dish=MenuItem(name='New dish',price=100,category_id=category.id,is_available=True)
        reserve_dish=MenuItem(name='Reserve bread',price=100,category_id=category.id,is_available=True)
        db.session.add_all([soup,new_dish,reserve_dish]);db.session.flush()
        db.session.add(StockBalance(warehouse_id=main.id,product_id=flour.id,quantity_base=1000,revision=1))
        db.session.add(StockCostLayer(warehouse_id=main.id,product_id=flour.id,origin='opening',
            original_quantity_base=1000,remaining_quantity_base=1000,original_cost_kopecks=10000,remaining_cost_kopecks=10000))
        card=RecipeVersion(menu_item_id=soup.id,menu_item_name=soup.name,version_number=1,status='published',
            warehouse_id=main.id,warehouse_name=main.name,created_by_id=admin.id,created_by_name=admin.username,
            published_at=now_utc(),published_by_id=admin.id,published_by_name=admin.username)
        card.ingredients=[RecipeIngredient(product_id=flour.id,sku=flour.sku,name=flour.name,base_unit='kg',
            input_unit='g',gross_input='200',net_input='180',gross_base=200,net_base=180,scope_key=0)]
        db.session.add(card)
        reserve_card=RecipeVersion(menu_item_id=reserve_dish.id,menu_item_name=reserve_dish.name,version_number=1,status='published',
            warehouse_id=reserve.id,warehouse_name=reserve.name,created_by_id=admin.id,created_by_name=admin.username,
            published_at=now_utc(),published_by_id=admin.id,published_by_name=admin.username)
        reserve_card.ingredients=[RecipeIngredient(product_id=flour.id,sku=flour.sku,name=flour.name,base_unit='kg',
            input_unit='g',gross_input='300',net_input='280',gross_base=300,net_base=280,scope_key=0)]
        db.session.add(reserve_card)
        order=Order(order_number='SYNTH',status='completed',paid=False,total_price=1750)
        db.session.add(order);db.session.flush()
        db.session.add(OrderItem(order_id=order.id,menu_item_id=soup.id,quantity=7,price=250,status='completed',
            served_at=local_utc(business_date()-timedelta(days=2))))
        other_order=Order(order_number='SYNTH2',status='completed',paid=False,total_price=400)
        db.session.add(other_order);db.session.flush()
        db.session.add(OrderItem(order_id=other_order.id,menu_item_id=reserve_dish.id,quantity=4,price=100,status='completed',
            served_at=local_utc(business_date()-timedelta(days=2))))
        db.session.commit()
        main_id=main.id;reserve_id=reserve.id;flour_id=flour.id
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
            page=staff('admin',int(os.getenv('PLANNING_VIEWPORT_WIDTH','320')))
            page.get_by_role('link',name='Планирование',exact=True).click()
            expect(page.locator('.dish-row').filter(has_text='Soup')).to_contain_text('20,00 ₽')
            expect(page.locator('.dish-row').filter(has_text='Soup')).to_contain_text('8,00%')
            expect(page.locator('.dish-row').filter(has_text='New dish')).to_contain_text('Нет опубликованной техкарты')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('[name=q]').fill('Soup');page.get_by_role('button',name='Найти').click()
            expect(page.locator('.dish-row')).to_have_count(1)
            page.get_by_role('link',name='Прогноз закупок').click()
            page.locator('[name=warehouse_id]').select_option(str(main_id))
            page.locator('[name=history]').fill('7')
            page.locator('[name=horizon]').fill('7')
            page.get_by_role('button',name='Рассчитать прогноз').click()
            expect(page.locator('.forecast-row')).to_contain_text('1,4 кг')
            expect(page.locator('.warning')).to_contain_text('New dish')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            with page.expect_download() as download:
                page.get_by_role('link',name='Скачать CSV').click()
            assert 'Flour' in Path(download.value.path()).read_text('utf-8-sig')
            # A stock change after preview forces a fresh calculation on handoff.
            with app.app_context():
                db.session.get(StockBalance,(main_id,flour_id)).quantity_base+=100
                layer=StockCostLayer.query.one()
                layer.original_quantity_base+=100;layer.remaining_quantity_base+=100
                layer.original_cost_kopecks+=1000;layer.remaining_cost_kopecks+=1000
                db.session.commit()
            page.get_by_role('checkbox',name='Выбрать Flour').check()
            page.get_by_role('button',name='Подготовить черновик по выбранным').click()
            expect(page.get_by_role('heading',name='Закупки и приёмка')).to_be_visible()
            expect(page.locator('#draftLines input').first).to_have_value('1.3')
            expect(page.locator('#draftLines input').nth(1)).to_have_value('')
            expect(page.locator('#message')).to_contain_text('Черновик не сохранён')
            expect(page.locator('#draftWarehouse')).to_have_value(str(main_id))
            forecast_url=page.url
            # The warehouse in an unsaved forecast draft is editable. Do not
            # silently carry Main's verified 1.3 kg into Reserve (2.2 kg forecast).
            decisions=[False,True];questions=[]
            def decide(dialog):
                questions.append(dialog.message)
                if decisions and decisions.pop(0):dialog.accept()
                else:dialog.dismiss()
            page.on('dialog',decide)
            page.locator('#draftWarehouse').select_option(str(reserve_id))
            expect(page.locator('#draftWarehouse')).to_have_value(str(main_id))
            expect(page.locator('#draftLines input').first).to_have_value('1.3')
            page.locator('#draftLines input').nth(1).fill('12.34')
            page.locator('#draftWarehouse').select_option(str(reserve_id))
            expect(page.locator('#draftWarehouse')).to_have_value(str(reserve_id))
            expect(page.locator('#draftLines input').first).to_have_value('')
            expect(page.locator('#draftLines input').nth(1)).to_have_value('')
            expect(page.locator('#draftLines select')).to_have_value(str(flour_id))
            expect(page.locator('#draftReason')).to_have_value('')
            assert len(questions)==2 and all('количества' in q for q in questions),questions
            expect(page.locator('#message')).to_contain_text('Склад изменён')
            assert 'forecast_product=' not in page.url
            page.reload()
            expect(page.locator('#needsWarehouse')).to_have_value(str(reserve_id))
            expect(page.locator('#orderForm')).to_be_hidden()
            with app.app_context(): assert PurchaseOrder.query.count()==0
            # A syntactically valid, freshly calculated response for a different
            # scenario cannot supply the quantities of this exact handoff.
            def wrong_horizon(route):
                actual=route.fetch(url=base+f'/api/planning/forecast?warehouse_id={main_id}&history=7&horizon=14')
                assert actual.status==200,actual.text()
                assert actual.json()['rows'][0]['suggestion']=='2.7'
                route.fulfill(response=actual)
            page.route('**/api/planning/forecast?*',wrong_horizon,times=1)
            page.goto(forecast_url)
            expect(page.locator('#error')).to_contain_text('Ответ не соответствует выбранному прогнозу')
            expect(page.locator('#orderForm')).to_be_hidden()
            def wrong_history(route):
                actual=route.fetch(url=base+f'/api/planning/forecast?warehouse_id={main_id}&history=14&horizon=7')
                assert actual.status==200,actual.text()
                assert actual.json()['rows'][0]['suggestion']=='0.6'
                route.fulfill(response=actual)
            page.route('**/api/planning/forecast?*',wrong_history,times=1)
            page.reload()
            expect(page.locator('#error')).to_contain_text('Ответ не соответствует выбранному прогнозу')
            expect(page.locator('#orderForm')).to_be_hidden()
            def wrong_warehouse(route):
                actual=route.fetch(url=base+f'/api/planning/forecast?warehouse_id={reserve_id}&history=7&horizon=7')
                assert actual.status==200,actual.text()
                assert actual.json()['rows'][0]['suggestion']=='2.2'
                route.fulfill(response=actual)
            page.route('**/api/planning/forecast?*',wrong_warehouse,times=1)
            page.reload()
            expect(page.locator('#error')).to_contain_text('Ответ не соответствует выбранному прогнозу')
            expect(page.locator('#orderForm')).to_be_hidden()
            def wrong_unit(route):
                actual=route.fetch();assert actual.status==200,actual.text()
                data=actual.json();data['rows'][0]['unit']='l'
                route.fulfill(status=200,json=data)
            page.route('**/api/planning/forecast?*',wrong_unit,times=1)
            page.reload()
            expect(page.locator('#error')).to_contain_text('Потребность изменилась')
            expect(page.locator('#orderForm')).to_be_hidden()
            page.route('**/api/planning/forecast?*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary forecast read failure"}'),times=1)
            page.reload()
            expect(page.locator('#error')).to_contain_text('temporary forecast read failure')
            expect(page.locator('#error')).to_contain_text('Для повторного расчёта обновите страницу')
            expect(page.locator('#orderForm')).to_be_hidden()
            # Unrelated ordinary needs and order-list reads can fail while the
            # requested forecast is healthy: the unsaved draft must still open.
            page.route('**/api/purchases/needs?warehouse_id=*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary needs read failure"}'),times=1)
            page.route('**/api/purchases/orders?*',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary orders read failure"}'),times=1)
            page.reload()
            expect(page.locator('#draftWarehouse')).to_have_value(str(main_id))
            expect(page.locator('#draftLines input').first).to_have_value('1.3')
            expect(page.locator('#draftLines input').nth(1)).to_have_value('')
            expect(page.locator('#message')).to_contain_text('Черновик не сохранён')
            expect(page.locator('#error')).to_contain_text('temporary needs read failure')
            expect(page.locator('#error')).to_contain_text('temporary orders read failure')
            page.locator('#refreshOrders').click()
            expect(page.locator('#orderForm')).to_be_visible()
            expect(page.locator('#draftLines input').first).to_have_value('1.3')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            worker=staff('warehouse',390)
            expect(worker.get_by_role('link',name='Планирование',exact=True)).to_have_count(0)
            assert worker.goto(base+'/planning').status==403
            assert not errors,errors
            browser.close()
        with app.app_context():
            assert StockDocument.query.count()==0 and StockMovement.query.count()==0 and PurchaseOrder.query.count()==0
        print('Planning browser smoke: passed (responsive manager costs, history forecast, source-bound unsaved draft, independent failed reads, CSV, read-only and roles)')
    finally:
        server.shutdown();thread.join(timeout=3)
