"""Actual POS multi-visit draft/replay on isolated synthetic SQLite, never live."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-draft-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='draft-browser-test-only',SESSION_COOKIE_SECURE='false',
        ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',
        PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,DiningRoom,DiningTable
    pwd='synthetic-draft-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');room=DiningRoom(name='Main',name_key='main')
        db.session.add_all([c,room]);db.session.flush()
        db.session.add_all([MenuItem(name='Synthetic Soup',price=250,category_id=c.id,is_available=True),
                            MenuItem(name='Synthetic Salad',price=150,category_id=c.id,is_available=True)])
        for i in range(1,4):db.session.add(DiningTable(room_id=room.id,label=f'Table {i}',label_key=f'table {i}',seats=4,x=i,y=1,active=True))
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            launch={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):launch['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            b=p.chromium.launch(**launch);errors=[];dialogs=[]
            def staff(role,width=1100):
                ctx=b.new_context(viewport={'width':width,'height':844});ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.on('dialog',lambda d:(dialogs.append(d.message),d.accept()))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(pwd);page.locator('button[type=submit]').click();page.wait_for_load_state()
                page.goto(base+'/pos') if role=='admin' else None
                return page
            def table(page,n,open_if_needed=False):
                page.locator('.table').filter(has_text=f'Table {n}').click()
                expect(page.locator('#visitTitle')).to_contain_text(f'Table {n}')
                if open_if_needed:
                    page.get_by_role('button',name='Открыть счёт').click()
                    expect(page.locator('#detail')).to_contain_text('Счёт №')
            def add(page,food):page.locator('#catalog').get_by_role('button',name=food,exact=False).click()
            def drop_reply(route):
                actual=route.fetch();assert actual.status==200
                route.fulfill(status=503,content_type='application/json',body='{"error":"temporary lost reply"}')
            waiter=staff('waiter',int(os.getenv('POS_DRAFT_VIEWPORT_WIDTH','390')));expect(waiter.locator('.table')).to_have_count(3)
            table(waiter,1,True);add(waiter,'Synthetic Soup');waiter.locator('#basket').get_by_role('button',name='+',exact=True).click()
            table(waiter,2,True);add(waiter,'Synthetic Salad')
            table(waiter,1)
            # Original v1 UI drops this basket after confirming switch, failing here.
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            expect(waiter.locator('#basket')).not_to_contain_text('Synthetic Salad')
            assert not dialogs,dialogs
            expect(waiter.locator('#draftNotice')).to_contain_text('2 / 20')
            expect(waiter.locator('.table').filter(has_text='Table 2').locator('.draft-indicator')).to_contain_text('Черновик')
            with app.app_context():
                v1=DiningVisit.query.filter_by(table_id=1,closed_at=None).one().id
                v2=DiningVisit.query.filter_by(table_id=2,closed_at=None).one().id
            # Booking and other existing handoffs name one exact visit. A
            # missing visit may not substitute another saved guest's draft.
            waiter.goto(base+'/pos?visit_id=999999')
            expect(waiter.locator('#hallError')).to_contain_text('Счёт по ссылке уже закрыт или не найден')
            expect(waiter.locator('.table[aria-pressed=true]')).to_have_count(0)
            expect(waiter.locator('#orderPane')).to_be_hidden()
            expect(waiter.locator('#draftNotice')).to_contain_text('2 / 20')
            # Menu availability is separate from finding an existing account.
            waiter.route('**/api/categories',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary menu read failure"}'),times=1)
            waiter.goto(base+'/pos?visit_id='+str(v2))
            expect(waiter.locator('#visitTitle')).to_contain_text('Table 2')
            expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v2))
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Salad')
            expect(waiter.locator('#hallError')).to_contain_text('temporary menu read failure')
            waiter.locator('#refresh').click()
            expect(waiter.locator('#catalog')).to_contain_text('Synthetic Soup')
            # An unrelated or failed detail reply cannot turn an explicit link
            # into an actionable different guest's bill. Refresh retries the link.
            def wrong_visit(route):
                actual=route.fetch(url=base+'/api/pos/visits/'+str(v1));assert actual.status==200
                route.fulfill(response=actual)
            waiter.route('**/api/pos/visits/'+str(v2),wrong_visit,times=1)
            waiter.goto(base+'/pos?visit_id='+str(v2))
            expect(waiter.locator('#detailError')).to_contain_text('Ответ не соответствует счёту по ссылке')
            expect(waiter.locator('.table[aria-pressed=true]')).to_have_count(0)
            expect(waiter.locator('#orderPane')).to_be_hidden()
            waiter.locator('#refresh').click()
            expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v2))
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Salad')
            # Same visit ID but a table changed since the hall read: wait for
            # a consistent pair, rather than exposing the old table heading.
            def wrong_table(route):
                actual=route.fetch();assert actual.status==200
                data=actual.json();data['visit']['table_id']=3
                route.fulfill(status=200,json=data)
            waiter.route('**/api/pos/visits/'+str(v2),wrong_table,times=1)
            waiter.goto(base+'/pos?visit_id='+str(v2))
            expect(waiter.locator('#detailError')).to_contain_text('Ответ не соответствует счёту по ссылке')
            expect(waiter.locator('.table[aria-pressed=true]')).to_have_count(0)
            waiter.locator('#refresh').click();expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v2))
            waiter.route('**/api/pos/visits/'+str(v1),lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary bill read failure"}'),times=1)
            waiter.goto(base+'/pos?visit_id='+str(v1))
            expect(waiter.locator('#detailError')).to_contain_text('Не удалось открыть счёт по ссылке')
            expect(waiter.locator('.table[aria-pressed=true]')).to_have_count(0)
            expect(waiter.locator('#orderPane')).to_be_hidden()
            waiter.locator('#refresh').click()
            expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v1))
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            waiter.route('**/api/pos/hall',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"temporary hall read failure"}'),times=1)
            waiter.goto(base+'/pos?visit_id='+str(v1))
            expect(waiter.locator('#hallError')).to_contain_text('temporary hall read failure')
            expect(waiter.locator('#orderPane')).to_be_hidden()
            waiter.locator('#refresh').click()
            expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v1))
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            # First request commits but response is lost. Both local drafts and
            # their distinct visit bindings survive switching and reload.
            # A successful HTTP status without a matching order receipt must not erase the order.
            sent_keys=[]
            waiter.on('request',lambda r:sent_keys.append(r.headers.get('idempotency-key')) if r.method=='POST' and r.url.endswith('/orders') else None)
            waiter.route('**/api/pos/visits/*/orders',lambda route:route.fulfill(status=200,content_type='application/json',body='{}'),times=1)
            with waiter.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/orders')):waiter.locator('#send').click()
            expect(waiter.locator('#send')).to_have_text('Повторить отправку');expect(waiter.locator('#send')).to_be_enabled();expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            with app.app_context():assert Order.query.count()==0
            # Real checkout commits, but a different request's receipt is returned.
            def wrong_receipt(route):
                actual=route.fetch();assert actual.status==200
                data=actual.json();data['request_key']='00000000-0000-4000-8000-000000000000';data['visit_id']=v2
                route.fulfill(status=200,json=data)
            waiter.route('**/api/pos/visits/*/orders',wrong_receipt,times=1)
            with waiter.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/orders')):waiter.locator('#send').click()
            expect(waiter.locator('#send')).to_have_text('Повторить отправку');expect(waiter.locator('#send')).to_be_enabled()
            assert len(sent_keys)==2 and sent_keys[0]==sent_keys[1] and sent_keys[0]
            with app.app_context():assert Order.query.count()==1
            # A replay can also lose its response; keep the exact original key.
            waiter.route('**/api/pos/visits/*/orders',drop_reply,times=1)
            with waiter.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/orders')):waiter.locator('#send').click()
            expect(waiter.locator('#send')).to_have_text('Повторить отправку');expect(waiter.locator('#send')).to_be_enabled();assert sent_keys[0]==sent_keys[2]
            expect(waiter.locator('.table').filter(has_text='Table 1').locator('.draft-indicator')).to_contain_text('не подтверждена')
            table(waiter,2);expect(waiter.locator('#basket')).to_contain_text('Synthetic Salad')
            waiter.reload();expect(waiter.locator('#visitTitle')).to_contain_text('Table 2');expect(waiter.locator('#basket')).to_contain_text('Synthetic Salad')
            waiter.locator('#send').click();expect(waiter.locator('#detail')).to_contain_text('1 заказов')
            table(waiter,1);expect(waiter.locator('#send')).to_have_text('Повторить отправку');waiter.locator('#send').click();expect(waiter.locator('#detail')).to_contain_text('1 заказов')
            assert len(sent_keys)==5 and sent_keys[0]==sent_keys[1]==sent_keys[2]==sent_keys[4] and sent_keys[3]!=sent_keys[0]
            with app.app_context():
                assert Order.query.count()==2
                assert sorted((o.visit_id,o.total_price) for o in Order.query.all())==sorted([(v1,500),(v2,150)])
                assert OrderEvent.query.filter_by(event_type='created').count()==2
                assert Order.query.filter_by(paid=True).count()==0
            # Physical transfer is not a new account. Draft follows its visit.
            add(waiter,'Synthetic Soup');waiter.get_by_role('button',name='Перенести счёт').click()
            dlg=waiter.locator('dialog');dlg.get_by_label('Новый стол').select_option(label='Main · Table 3')
            dlg.get_by_label('Причина',exact=True).fill('Synthetic table move')
            dlg.get_by_role('button',name='Подтвердить изменение').click()
            expect(waiter.locator('#visitTitle')).to_contain_text('Table 3');expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            # Table 1 is now free. A new account's unsent draft must never be
            # reattached to the next party after closure by a second terminal.
            table(waiter,1,True);add(waiter,'Synthetic Salad')
            with app.app_context():old=DiningVisit.query.filter_by(table_id=1,closed_at=None).one().id
            admin=staff('admin');table(admin,1);admin.get_by_role('button',name='Закрыть счёт').click();expect(admin.get_by_role('button',name='Открыть счёт')).to_be_visible()
            admin.get_by_role('button',name='Открыть счёт').click();expect(admin.locator('#detail')).to_contain_text('Счёт №')
            waiter.locator('#refresh').click();expect(waiter.locator('#closedDrafts')).to_contain_text(f'Счёт №{old} закрыт или недоступен')
            expect(waiter.locator('#basket')).not_to_contain_text('Synthetic Salad');expect(waiter.locator('#send')).to_be_disabled()
            table(waiter,3);expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            # A real closed visit linked from booking history is unavailable,
            # even if the same table now has another open visit.
            waiter.goto(base+'/pos?visit_id='+str(old))
            expect(waiter.locator('#hallError')).to_contain_text('Счёт по ссылке уже закрыт или не найден')
            expect(waiter.locator('.table[aria-pressed=true]')).to_have_count(0)
            expect(waiter.locator('#orderPane')).to_be_hidden()
            table(waiter,3);expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            expect(waiter.locator('#hallError')).to_be_empty()
            assert 'visit_id=' not in waiter.url
            waiter.reload();expect(waiter.locator('#visitTitle')).to_contain_text('Table 3');expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            # The original valid visit link still follows a physical transfer.
            waiter.goto(base+'/pos?visit_id='+str(v1))
            expect(waiter.locator('#visitTitle')).to_contain_text('Table 3')
            expect(waiter.locator('#detail')).to_contain_text('Счёт №'+str(v1))
            expect(waiter.locator('#basket')).to_contain_text('Synthetic Soup')
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            kitchen=staff('kitchen');assert kitchen.goto(base+'/pos').status==403
            with app.app_context():
                assert Order.query.count()==2 and OrderEvent.query.filter_by(event_type='created').count()==2
                assert db.session.get(DiningVisit,v1).table_id==3
                assert db.session.get(DiningVisit,old).closed_at is not None
            assert not errors,errors
            print('PASS: POS exact visit links and failed reads, independent drafts, reload, lost response/replay, transfer, isolation after closure/reopen, RBAC and unchanged sums.')
            b.close()
    finally:server.shutdown();thread.join(timeout=3)
