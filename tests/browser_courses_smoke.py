"""Real browser staged-course workflow with synthetic SQLite only."""
import os
import sys
import tempfile
from datetime import datetime,timedelta,timezone
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-courses-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='courses-browser-only',SESSION_COOKIE_SECURE='false',ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp,ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderItem,OrderEvent,StaffUser,DiningRoom,DiningTable,KitchenStation
    pwd='synthetic-course-browser-password'
    with app.app_context():
        db.create_all();cat=Category(name='Test',slug='test');room=DiningRoom(name='Main room',name_key='main room');hot=KitchenStation(name='Hot',name_key='hot');dessert=KitchenStation(name='Dessert station',name_key='dessert station');db.session.add_all([cat,room,hot,dessert]);db.session.flush()
        db.session.add_all([DiningTable(room_id=room.id,label='Table 1',label_key='table 1',seats=4,x=1,y=1,active=True),MenuItem(name='Soup',price=250,category_id=cat.id,is_available=True,station_id=hot.id),MenuItem(name='Cake',price=150,category_id=cat.id,is_available=True,station_id=dessert.id)])
        for role in ('admin','waiter','kitchen'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            launch={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):launch['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**launch);errors=[]
            def staff(role,width):
                ctx=browser.new_context(viewport={'width':width,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e: errors.append(str(e)));page.on('dialog',lambda d:d.accept());page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state();return page
            waiter=staff('waiter',390);waiter.locator('.table').click();waiter.get_by_role('button',name='Открыть счёт').click();expect(waiter.locator('#catalog button')).to_have_count(2)
            waiter.locator('#catalog').get_by_role('button',name='Soup',exact=False).click()
            waiter.locator('#courseForNew').select_option('2');waiter.locator('#catalog').get_by_role('button',name='Soup',exact=False).click()
            waiter.locator('#catalog').get_by_role('button',name='Cake',exact=False).click();waiter.locator('#basket').get_by_label('Курс блюда Cake').select_option('3')
            expect(waiter.locator('#basket select')).to_have_count(3)
            assert sorted(waiter.locator('#basket select').evaluate_all('(nodes)=>nodes.map(n=>n.value)'))==['1','2','3']
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            def lost_reply(route):
                response=route.fetch();assert response.status==200
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            waiter.route('**/api/pos/visits/*/orders',lost_reply,times=1);waiter.locator('#send').click();expect(waiter.locator('#send')).to_have_text('Повторить отправку');waiter.reload();expect(waiter.locator('#send')).to_have_text('Повторить отправку')
            assert sorted(waiter.locator('#basket select').evaluate_all('(nodes)=>nodes.map(n=>n.value)'))==['1','2','3']
            waiter.locator('#send').click();expect(waiter.get_by_role('button',name='Разрешить курс 2 на кухню')).to_be_disabled()
            with app.app_context():
                # Simulate a long first course. Later courses must use their own
                # release timestamp, not this historical order creation time.
                Order.query.one().created_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=2);db.session.commit()
            kitchen=staff('kitchen',1100);expect(kitchen.locator('#ordersContainer .order-card')).to_have_count(1);expect(kitchen.get_by_role('button',name='Начать готовить')).to_have_count(1);expect(kitchen.locator('#ordersContainer .order-overdue')).to_have_count(1)
            expect(kitchen.locator('#waitingCourses')).to_contain_text('Курс 2 · Soup');expect(kitchen.locator('#waitingCourses')).to_contain_text('Курс 3 · Cake');expect(kitchen.locator('#waitingCourses button')).to_have_count(0)
            kitchen.locator('#stationFilter').select_option(label='Dessert station');expect(kitchen.locator('#ordersContainer .order-card')).to_have_count(0);expect(kitchen.locator('#waitingCourses')).not_to_contain_text('Soup');expect(kitchen.locator('#waitingCourses')).to_contain_text('Cake')
            kitchen.locator('#stationFilter').select_option('');kitchen.get_by_role('button',name='Начать готовить').click();kitchen.get_by_role('button',name='Готово').click()
            waiter.goto(base+'/waiter');expect(waiter.locator('#readyOrders .order-card')).to_have_count(1);expect(waiter.locator('#waitingCourses')).to_contain_text('Курс 2 · Soup');waiter.get_by_role('button',name='Выдано').click();expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            waiter.locator('#waitingCourses').get_by_role('link',name='Открыть счёт').first.click();expect(waiter.get_by_role('button',name='Разрешить курс 2 на кухню')).to_be_enabled();waiter.get_by_role('button',name='Разрешить курс 2 на кухню').click();expect(waiter.get_by_role('button',name='Разрешить курс 3 на кухню')).to_be_disabled()
            kitchen.reload();expect(kitchen.get_by_role('button',name='Начать готовить')).to_have_count(1);expect(kitchen.locator('#ordersContainer')).to_contain_text('Курс 2');expect(kitchen.locator('#ordersContainer .order-overdue')).to_have_count(0);expect(kitchen.locator('#waitingCourses')).not_to_contain_text('Soup');expect(kitchen.locator('#waitingCourses')).to_contain_text('Cake')
            kitchen.get_by_role('button',name='Начать готовить').click();kitchen.get_by_role('button',name='Готово').click();waiter.goto(base+'/waiter');waiter.get_by_role('button',name='Выдано').click();waiter.locator('#waitingCourses').get_by_role('link',name='Открыть счёт').first.click();expect(waiter.get_by_role('button',name='Разрешить курс 3 на кухню')).to_be_enabled();waiter.get_by_role('button',name='Разрешить курс 3 на кухню').click()
            kitchen.reload();expect(kitchen.locator('#ordersContainer')).to_contain_text('Курс 3');expect(kitchen.locator('#waitingCourseBox')).to_be_hidden();expect(kitchen.get_by_role('button',name='Начать готовить')).to_have_count(1)
            kitchen.get_by_role('button',name='Начать готовить').click();kitchen.get_by_role('button',name='Готово').click();waiter.goto(base+'/waiter');waiter.get_by_role('button',name='Выдано').click();expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            with app.app_context():
                order=Order.query.one();assert order.fulfillment_status=='completed' and order.total_price==650
                assert OrderItem.query.count()==3 and OrderItem.query.filter_by(course_held=True).count()==0
                assert OrderEvent.query.filter_by(event_type='course_released').count()==2
                legacy=Order(order_number='LEGACY-NO-TIME',status='confirmed',total_price=250);db.session.add(legacy);db.session.flush()
                db.session.add(OrderItem(order_id=legacy.id,menu_item_id=1,item_name='Legacy soup',quantity=1,price=250,status='confirmed'));db.session.commit()
                Order.query.filter_by(id=legacy.id).update({Order.created_at:None});db.session.commit()
            kitchen.reload();expect(kitchen.locator('#ordersContainer')).to_contain_text('Legacy soup');expect(kitchen.locator('#ordersContainer .order-overdue')).to_have_count(0)
            assert not errors,errors
            print('PASS: real mobile POS course distribution and retry after reload, kitchen station waiting queue, waiter release sequence, actual three-course delivery.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
