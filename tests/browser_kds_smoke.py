"""Real browser KDS regression on a fresh synthetic SQLite DB (never live)."""
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from time import monotonic
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-kds-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='pos-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,HelpRequest
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');db.session.add(c);db.session.flush();db.session.add(MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True))
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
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
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            admin=staff('admin');admin.goto(base+'/kds/settings')
            admin.locator('#stationName').fill('Hot');admin.locator('#newStation button').click();expect(admin.locator('#stations input[type=text]')).to_have_count(1)
            admin.locator('#stationName').fill('Bar');admin.locator('#newStation button').click();expect(admin.locator('#stations input[type=text]')).to_have_count(2)
            admin.get_by_label('Станция блюда Synthetic Soup').select_option(label='Hot')
            admin.get_by_role('button',name='Назначить станцию').click();expect(admin.locator('#message')).to_have_text('Сохранено.')
            admin.locator('summary').click();admin.get_by_role('button',name='Добавить группу').click()
            admin.get_by_label('Группа',exact=True).fill('Sauce');admin.get_by_label('Мин.',exact=True).fill('1')
            for label,price in [('Red','10'),('White','20')]:
                admin.get_by_role('button',name='Добавить вариант').click();admin.get_by_label('Вариант',exact=True).last.fill(label);admin.get_by_label('Доплата ₽',exact=True).last.fill(price)
            admin.get_by_role('button',name='Сохранить модификаторы').click();expect(admin.locator('#message')).to_have_text('Сохранено.')
            admin.goto(base+'/pos');admin.locator('#roomName').fill('Main');admin.locator('#roomForm button').click();expect(admin.locator('#hall')).to_contain_text('Main')
            admin.locator('#tableLabel').fill('Table 1');admin.locator('#tableForm button').click();expect(admin.locator('.table')).to_have_count(1)
            admin.locator('.table').click();admin.get_by_role('button',name='Открыть счёт').click();admin.get_by_role('button',name='QR для гостя').click()
            qr=admin.get_by_role('textbox',name='Ссылка для гостя');expect(qr).to_be_visible()
            guest=new_page(390);guest.goto(qr.input_value());expect(guest).to_have_url(base+'/menu')
            # A guest can ask for service before placing any order. Waiters must receive
            # the very same existing request independently of their active food queue.
            help_kitchen=staff('kitchen')
            for width in (320,1100):
                service=staff('waiter',width)
                if width==320:service.route('**/api/orders/active',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"food queue unavailable"}'))
                service.goto(base+'/waiter')
                if width==320:expect(service.locator('#queueConnection')).to_have_attribute('data-state','stale');expect(service.locator('#orderError')).to_contain_text('food queue unavailable')
                for _ in range(2):
                    guest.locator('#callWaiterBtn').click();guest.locator('#sendHelpBtn').click();expect(guest.locator('#toast')).to_contain_text('Запрос отправлен');expect(guest.locator('#helpModal')).not_to_have_class(re.compile(r'\bactive\b'))
                expect(help_kitchen.locator('#helpCount')).to_have_text('1',timeout=12000)
                expect(service.locator('#helpCount')).to_have_text('1',timeout=12000)
                expect(service.locator('#helpRequestsContainer')).to_contain_text('Main · Стол: Table 1')
                expect(service.locator('#readyOrders .order-card')).to_have_count(0)
                with app.app_context():
                    request=HelpRequest.query.filter_by(resolved=False).one();rid=request.id;vid=request.visit_id;assert Order.query.count()==0
                link=service.locator('#helpRequestsContainer').get_by_role('link',name='Открыть счёт');expect(link).to_have_attribute('href','/pos?visit_id='+str(vid))
                service.route('**/api/help-requests/active',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"calls unavailable"}'))
                service.get_by_role('button',name='Обновить вызовы').click();expect(service.locator('#helpError')).to_contain_text('calls unavailable')
                expect(service.locator('#helpCount')).to_have_text('1');expect(service.locator('#helpRequestsContainer').get_by_role('button',name='Принято')).to_be_disabled()
                service.unroute('**/api/help-requests/active');service.get_by_role('button',name='Обновить вызовы').click();expect(service.locator('#helpRequestsContainer').get_by_role('button',name='Принято')).to_be_enabled()
                link.click();expect(service.locator('#visitTitle')).to_contain_text('Table 1');expect(service.locator('#detail')).to_contain_text('Гость вызвал официанта')
                if width==320:
                    service.goto(base+'/waiter');expect(service.locator('#helpCount')).to_have_text('1')
                    ack=[];service.on('request',lambda r:ack.append(r.url) if r.method=='POST' and r.url.endswith('/resolve') else None)
                    service.route('**/api/help-request/*/resolve',lambda route:route.abort('failed'),times=1);service.locator('#helpRequestsContainer').get_by_role('button',name='Принято').click()
                    expect(service.locator('#helpActionError')).to_contain_text('Вызов ещё активен');expect(service.locator('#helpCount')).to_have_text('1');assert len(ack)==1
                    with app.app_context():assert not db.session.get(HelpRequest,rid).resolved
                    service.route('**/api/help-request/*/resolve',drop_reply,times=1);service.locator('#helpRequestsContainer').get_by_role('button',name='Принято').click()
                    expect(service.locator('#helpCount')).to_have_text('0');expect(service.locator('#helpActionError')).to_contain_text('Вызов больше не активен');assert len(ack)==2
                else:
                    service.get_by_role('button',name='Принять вызов').click();expect(service.locator('#detail')).not_to_contain_text('Гость вызвал официанта')
                    service.goto(base+'/waiter');expect(service.locator('#helpCount')).to_have_text('0')
                expect(help_kitchen.locator('#helpCount')).to_have_text('0',timeout=12000)
                with app.app_context():
                    assert db.session.get(HelpRequest,rid).resolved and HelpRequest.query.filter_by(resolved=False).count()==0
                assert service.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
                service.close()
            help_kitchen.close()
            print('PASS: QR guest call without order, kitchen/waiter/POS shared request, exact visit, independent failed call read, single acknowledgement, 320px and 1100px.')
            def add_variants(page,selector):
                for label in ('Red','White'):
                    page.locator(selector).first.click();expect(page.locator('dialog')).to_be_visible()
                    expect(page.get_by_role('button',name='Добавить в заказ')).to_be_disabled()
                    page.locator('dialog').get_by_text(label,exact=False).click()
                    page.get_by_role('button',name='Добавить в заказ').click()
            add_variants(guest,'.add-to-cart');guest.locator('#cartIcon').click();expect(guest.locator('.cart-item')).to_have_count(2)
            guest.route('**/api/order/create',drop_reply,times=1);guest.locator('#checkoutBtn').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.reload();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!')
            add_variants(admin,'#catalog button');admin.reload();expect(admin.locator('#basket')).to_contain_text('Red');expect(admin.locator('#basket')).to_contain_text('White');admin.locator('#send').click();expect(admin.locator('#detail')).to_contain_text('2 заказов')
            kitchen=staff('kitchen');expect(kitchen.locator('.order-card')).to_have_count(2);kitchen.locator('#stationFilter').select_option(label='Hot')
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            # Keep the last queue visible, but do not allow stale preparation.
            active='**/api/orders/active'
            def interrupted(route):route.abort('failed')
            kitchen.route(active,interrupted)
            kitchen.get_by_role('button',name='Обновить очередь').click()
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','stale')
            expect(kitchen.locator('#queueConnection')).to_contain_text('Последняя подтверждённая очередь')
            expect(kitchen.get_by_role('button',name='Начать готовить').first).to_be_disabled()
            expect(kitchen.locator('.order-card')).to_have_count(2)
            kitchen.unroute(active,interrupted)
            kitchen.get_by_role('button',name='Обновить очередь').click()
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            mutation='**/api/order/*/items/*/status'
            recovery='**/api/kds/orders/*/items/*/status'
            # A request lost before reaching the server must not be replayed
            # automatically after reconnection; staff see the old actual state.
            kitchen.route(mutation,interrupted,times=1)
            kitchen.get_by_role('button',name='Начать готовить').first.click()
            expect(kitchen.locator('#actionFeedback')).to_contain_text('Подтверждения действия нет')
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            expect(kitchen.get_by_role('button',name='Начать готовить').first).to_be_enabled()
            with app.app_context():
                from models import OrderItemEvent
                assert OrderItemEvent.query.count()==0
            # POST commits, reply is lost, and even exact lookup is initially
            # unavailable. A fresh queue may only resume after reconciliation.
            kitchen.route(mutation,drop_reply,times=1);kitchen.route(recovery,interrupted)
            kitchen.get_by_role('button',name='Начать готовить').first.click()
            expect(kitchen.locator('#actionFeedback')).to_contain_text('Ответ на изменение статуса не подтверждён')
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','stale')
            expect(kitchen.get_by_role('button',name='Начать готовить').first).to_be_disabled()
            kitchen.unroute(recovery,interrupted)
            kitchen.get_by_role('button',name='Обновить очередь').click()
            expect(kitchen.locator('#actionFeedback')).to_contain_text('состояние подтверждено сервером · Готовится')
            expect(kitchen.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            with kitchen.expect_response(lambda r:r.request.method=='POST' and '/items/' in r.url and r.url.endswith('/status') and r.request.post_data_json.get('status')=='ready') as first_ready:
                kitchen.get_by_role('button',name='Готово',exact=True).first.click()
            assert first_ready.value.status==200
            first_ready_order=first_ready.value.json()
            assert any(line['status']=='ready' for line in first_ready_order['items'])
            first_card='#'+first_ready_order['order_number']
            waiter=staff('waiter',390)
            # Pause only the waiter browser's periodic timer. Explicit refresh
            # and network responses still use the real synthetic Flask server.
            # The assertion below must not depend on a 5s polling interval or
            # Playwright's equally long default assertion deadline.
            clock_start=datetime.now(timezone.utc)
            waiter.clock.install(time=clock_start)
            waiter.clock.pause_at(clock_start+timedelta(seconds=5))
            waiter.goto(base+'/waiter')
            expect(waiter.locator('#readyOrders .order-card')).to_have_count(1)
            expect(waiter.locator('#cookingOrders .order-card')).to_have_count(2)
            waiter.route(mutation,drop_reply,times=1)
            waiter.locator('#readyOrders').get_by_role('button',name='Выдано').click()
            expect(waiter.locator('#actionFeedback')).to_contain_text('состояние подтверждено сервером · Выдан')
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            # Finish the last remaining portion of that same order, lose the
            # response after it disappears entirely from the active endpoint.
            # Capture a real pre-ready queue response without delivering it.
            # Pressing refresh while it is in flight must enqueue another read,
            # even if the old response arrives after the kitchen has finished.
            held=[]
            def hold_old_queue(route):
                actual=route.fetch();assert actual.status==200
                held.append((route,actual))
            waiter.route(active,hold_old_queue,times=1)
            with waiter.expect_request(lambda req:req.url.endswith('/api/orders/active')):
                waiter.get_by_role('button',name='Обновить очередь').click()
            deadline=monotonic()+5
            while not held and monotonic()<deadline:waiter.wait_for_timeout(20)
            assert held,'The real pre-ready GET was not captured'
            old_route,old_response=held[0]
            old_order=next(o for o in old_response.json() if '#'+o['order_number']==first_card)
            remaining=next(i for i in old_order['items'] if i['status']=='confirmed')
            card=kitchen.locator('.order-card').filter(has_text=first_card)
            expect(card.get_by_role('button',name='Начать готовить')).to_have_count(1)
            card.get_by_role('button',name='Начать готовить').click()
            with kitchen.expect_response(lambda response:response.request.method=='POST' and response.url.endswith('/items/'+str(remaining['id'])+'/status') and response.request.post_data_json.get('status')=='ready') as ready_reply:
                card.get_by_role('button',name='Готово',exact=True).click()
            result=ready_reply.value
            assert result.status==200
            assert next(i for i in result.json()['items'] if i['id']==remaining['id'])['status']=='ready'
            with app.app_context():
                from models import OrderItem
                assert db.session.get(OrderItem,remaining['id']).status=='ready'
            responses=[]
            waiter.on('response',lambda r:responses.append(r) if r.url.endswith('/api/orders/active') else None)
            # Request refresh while the captured GET is still outstanding.
            waiter.get_by_role('button',name='Обновить очередь').click()
            old_route.fulfill(response=old_response)
            expect(waiter.locator('#readyOrders .order-card')).to_have_count(1)
            assert len(responses)>=2,'Manual refresh was dropped while an older read was in flight'
            fresh_order=next(o for o in responses[-1].json() if o['id']==old_order['id'])
            assert next(i for i in fresh_order['items'] if i['id']==remaining['id'])['status']=='ready'
            expect(waiter.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            waiter.route(mutation,drop_reply,times=1)
            waiter.locator('#readyOrders').get_by_role('button',name='Выдано').click()
            expect(waiter.locator('#actionFeedback')).to_contain_text('состояние подтверждено сервером · Выдан')
            expect(waiter.locator('#queueConnection')).to_have_attribute('data-state','fresh')
            expect(waiter.locator('#readyOrders .order-card')).to_have_count(0)
            with app.app_context():
                from models import OrderItemEvent
                completed=Order.query.filter_by(order_number=first_card[1:]).one()
                assert completed.fulfillment_status=='completed'
                for line in completed.items:
                    assert OrderItemEvent.query.filter_by(order_item_id=line.id).count()==3
            kitchen.goto(base+'/kds/settings');expect(kitchen.locator('#newStation')).to_have_count(0);kitchen.get_by_role('button',name='В стоп-лист').click();expect(kitchen.get_by_role('button',name='Вернуть в меню')).to_be_visible();guest.reload();expect(guest.locator('.add-to-cart')).to_have_count(0)
            assert not errors,errors
            print('PASS: actual KDS browser station and modifier configuration, guest/POS variants and retry/reload, partial-ready waiter, queue recovery after network/reply loss including completed order, queued refresh after a delayed old GET, and stop-list.')
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
