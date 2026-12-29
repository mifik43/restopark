"""Real browser booking-to-POS, isolated synthetic SQLite only."""
import os
import sys
import tempfile
from datetime import datetime,timedelta
from pathlib import Path
from threading import Thread
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-reservation-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='reservation-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100',RESTAURANT_TIMEZONE='Europe/Moscow')
    from app import app
    from models import db,Category,MenuItem,Order,StaffUser,DiningVisit,DiningRoom,DiningTable
    from reservation_models import TableReservation,ReservationEvent
    pwd='synthetic-reservation-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');room=DiningRoom(name='Main room',name_key='main room');db.session.add_all([c,room]);db.session.flush()
        db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        db.session.add_all([DiningTable(room_id=room.id,label=f'Table {i}',label_key=f'table {i}',seats=4,x=i,y=1,active=True) for i in (1,2)])
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            launch={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):launch['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**launch);errors=[]
            def new_page(width):
                ctx=browser.new_context(viewport={'width':width,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e: errors.append(str(e)));page.on('dialog',lambda d:d.accept());return page
            def staff(role,width):
                page=new_page(width);page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state();return page
            waiter=staff('waiter',390);waiter.get_by_role('link',name='Бронирования',exact=True).click();expect(waiter.locator('h1')).to_contain_text('Бронирования')
            expect(waiter.locator('#tableId option')).to_have_count(3);waiter.locator('#tableId').select_option('1')
            at=datetime.now(ZoneInfo('Europe/Moscow')).replace(second=0,microsecond=0)
            waiter.locator('#startsAt').fill(at.strftime('%Y-%m-%dT%H:%M'));waiter.locator('#endsAt').fill((at+timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M'))
            waiter.locator('#guestName').fill('BrowserGuest');waiter.locator('#phone').fill('+7 000 000-00-00');waiter.locator('#partySize').fill('3')
            waiter.get_by_role('button',name='Подобрать столы по времени и числу гостей').click()
            expect(waiter.locator('.availability-row[data-available=true]')).to_have_count(2)
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            waiter.locator('.availability-row').first.get_by_role('button',name='Выбрать').click()
            expect(waiter.locator('#tableId')).to_have_value('1')
            waiter.locator('#partySize').fill('5')
            expect(waiter.locator('.availability-row')).to_have_count(0)
            waiter.get_by_role('button',name='Подобрать столы по времени и числу гостей').click()
            expect(waiter.locator('#availabilityResults')).to_contain_text('Нет активных столов нужной вместимости')
            waiter.locator('#partySize').fill('3')
            def lost_reply(route):
                actual=route.fetch();assert actual.status==201
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            waiter.route('**/api/pos/reservations',lost_reply,times=1)
            waiter.get_by_role('button',name='Создать бронь').click();expect(waiter.get_by_role('button',name='Повторить создание')).to_be_visible()
            waiter.get_by_role('button',name='Повторить создание').click();expect(waiter.locator('.booking')).to_have_count(1);expect(waiter.locator('.booking')).to_contain_text('BrowserGuest')
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            assert not waiter.evaluate("JSON.stringify(sessionStorage).includes('BrowserGuest')||JSON.stringify(localStorage).includes('BrowserGuest')")
            with app.app_context():assert TableReservation.query.count()==1 and ReservationEvent.query.count()==1
            admin=staff('admin',1100);admin.goto(base+'/pos');expect(admin.locator('.table.reserved')).to_have_count(1)
            assert 'BrowserGuest' not in admin.content() and '000-00-00' not in admin.content()
            admin.locator('.table.reserved').click();expect(admin.locator('#detail')).to_contain_text('Стол защищён бронированием');expect(admin.get_by_role('button',name='Открыть счёт')).to_have_count(0)
            admin.get_by_role('link',name='Перейти к бронированиям для посадки').click();expect(admin.locator('#tableFilter')).to_have_value('1');expect(admin.locator('.booking')).to_have_count(1)
            admin.locator('#startsAt').fill(at.strftime('%Y-%m-%dT%H:%M'));admin.locator('#endsAt').fill((at+timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M'))
            admin.get_by_role('button',name='Подобрать столы по времени и числу гостей').click()
            expect(admin.locator('.availability-row[data-state=reserved]')).to_have_count(1)
            expect(admin.locator('.availability-row[data-state=available]')).to_have_count(1)
            expect(admin.locator('.availability-row[data-state=reserved] button')).to_have_count(0)
            assert 'BrowserGuest' not in admin.locator('#availabilityResults').inner_text()
            waiter.get_by_role('button',name='Изменить',exact=True).click()
            waiter.get_by_role('button',name='Подобрать столы по времени и числу гостей').click()
            expect(waiter.locator('.availability-row[data-available=true]')).to_have_count(2)
            waiter.get_by_role('button',name='Сбросить',exact=True).click()
            waiter.get_by_role('button',name='Гости прибыли').click();expect(waiter.locator('.booking[data-state=arrived]')).to_have_count(1)
            waiter.get_by_role('button',name='Посадить и открыть счёт').click();expect(waiter.locator('#visitTitle')).to_contain_text('Table 1');expect(waiter.locator('#detail')).to_contain_text('Счёт №')
            expect(waiter.locator('#catalog button')).to_have_count(1);waiter.locator('#catalog button').first.click();waiter.get_by_role('button',name='Отправить на кухню').click();expect(waiter.locator('#detail')).to_contain_text('1 заказов')
            kitchen=staff('kitchen',1100);expect(kitchen.locator('.order-card')).to_have_count(1);expect(kitchen.locator('.order-card')).to_contain_text('Table 1');assert kitchen.goto(base+'/pos/reservations').status==403
            waiter.goto(base+'/pos/reservations');expect(waiter.locator('.booking[data-state=seated]')).to_have_count(1);waiter.get_by_text('История действий',exact=True).click();expect(waiter.locator('.history-row')).to_have_count(3)
            assert not errors,errors
            with app.app_context():
                reservation=TableReservation.query.one();assert reservation.status=='seated' and DiningVisit.query.count()==1 and Order.query.one().visit_id==reservation.visit_id
            print('PASS: browser interval/capacity lookup, own booking edit, booking retry, protected hall, arrival, actual visit handoff, order to KDS, permission/privacy and mobile layout.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
