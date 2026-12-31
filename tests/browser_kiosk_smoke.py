"""Local-only kiosk guest and staff POS, real Chromium/synthetic database."""
import os,re,sys,tempfile
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from launch_kiosk import health_check
with tempfile.TemporaryDirectory(prefix='rp-kiosk-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='kiosk-browser-test-only',SESSION_COOKIE_SECURE='false',ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp,ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderEvent,StaffUser,DiningVisit,DiningRoom,DiningTable
    pwd='synthetic-kiosk-password'
    with app.app_context():
        db.create_all();c=Category(name='Test',slug='test');room=DiningRoom(name='Main',name_key='main');db.session.add_all([c,room]);db.session.flush()
        for name,price in [('Synthetic Soup',250),('Synthetic Salad',150)]:db.session.add(MenuItem(name=name,price=price,category_id=c.id,is_available=True))
        for i in (1,2):db.session.add(DiningTable(room_id=room.id,label=f'Table {i}',label_key=f'table {i}',seats=4,x=i,y=1,active=True))
        for role in ('admin','cashier','kitchen','waiter'):db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True);thread=Thread(target=server.serve_forever,daemon=True);thread.start();base=f'http://127.0.0.1:{server.server_port}'
    health_check(base,0)
    try:
        with sync_playwright() as p:
            launch={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):launch['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**launch);errors=[];external=[];width=int(os.getenv('KIOSK_VIEWPORT_WIDTH','390'))
            def page():
                ctx=browser.new_context(viewport={'width':width,'height':844});
                def route(r):
                    if r.request.url.startswith(base+'/'):r.continue_()
                    else:external.append(r.request.url);r.abort()
                ctx.route('**/*',route);pg=ctx.new_page();pg.on('pageerror',lambda e:errors.append(str(e)));pg.on('dialog',lambda d:d.accept());return pg
            staff=page();staff.goto(base+'/kiosk/pos');expect(staff.locator('h2')).to_contain_text('Вход сотрудника POS');expect(staff.locator('#hall')).to_have_count(0)
            staff.locator('[name=username]').fill('waiter');staff.locator('[name=password]').fill(pwd);staff.locator('button[type=submit]').click();expect(staff).to_have_url(base+'/kiosk/pos');expect(staff.locator('body')).to_have_class('kiosk-pos');expect(staff.locator('#roomForm')).to_have_count(0)
            expect(staff.locator('.table')).to_have_count(2);assert staff.locator('.table').first.bounding_box()['height']>=48
            def select(n,open_if_needed=False):
                staff.locator('.table').filter(has_text=f'Table {n}').click();expect(staff.locator('#visitTitle')).to_contain_text(f'Table {n}')
                if open_if_needed:staff.get_by_role('button',name='Открыть счёт').click();expect(staff.locator('#detail')).to_contain_text('Счёт №')
            def qr():
                staff.get_by_role('button',name=re.compile('QR для гостя')).click();ctl=staff.get_by_role('textbox',name='Ссылка для гостя');expect(ctl).to_be_visible();return ctl.input_value()
            select(1,True);url1=qr();select(2,True);url2=qr()
            with app.app_context():v1=DiningVisit.query.filter_by(table_id=1).one().id;v2=DiningVisit.query.filter_by(table_id=2).one().id
            guest=page();guest.goto(base+'/kiosk/guest');expect(guest.locator('body')).to_have_class('kiosk-guest');expect(guest.locator('#kioskPairForm')).to_be_visible();expect(guest.locator('.add-to-cart').first).to_be_disabled();assert guest.request.get(base+'/api/pos/hall').status==401
            guest.locator('#kioskQr').fill('https://outside.invalid/table/join#'+'A'*43);guest.locator('#kioskPairBtn').click();expect(guest.locator('#kioskGuestStatus')).to_contain_text('локального ресторана')
            def pair(url):
                guest.locator('#kioskQr').fill(url);guest.locator('#kioskPairBtn').click()
            pair(url1);expect(guest.locator('body')).to_contain_text('Ваш стол: Table 1');expect(guest.locator('#kioskPairForm')).to_be_hidden();expect(guest.locator('.add-to-cart').first).to_be_enabled();assert guest.locator('.add-to-cart').first.bounding_box()['height']>=48
            # Exercise actual category fadeIn phases deterministically. With
            # the previous exact 48px min-height, Chromium could report
            # 47.99993896484375 during a fractional translateY. Keep the
            # original strict >=48 hit-area check above, with no tolerance.
            fade_heights=guest.locator('.add-to-cart').first.evaluate("""button=>{
                const section=button.closest('.category-section'),oldStyle=section.getAttribute('style');
                section.style.animation='none';void section.offsetHeight;section.style.animation='fadeIn .3s';
                const animation=section.getAnimations().find(a=>a.animationName==='fadeIn');
                if(!animation)throw new Error('Expected category fadeIn');
                animation.pause();
                try{
                    const heights=[];
                    for(let t=0;t<=300;t+=3){
                        animation.currentTime=t;
                        heights.push(button.getBoundingClientRect().height);
                    }
                    return heights;
                }finally{
                    animation.cancel();
                    if(oldStyle===null)section.removeAttribute('style');else section.setAttribute('style',oldStyle);
                }
            }""")
            assert len(fade_heights)==101 and min(fade_heights)>=48,(width,min(fade_heights))
            print('Kiosk touch geometry:',width,'101 fade frames, minimum height',min(fade_heights),flush=True)
            def add(name):guest.locator(f'.add-to-cart[data-name="{name}"]').click();guest.locator('#cartIcon').click();expect(guest.locator('.cart-item')).to_contain_text(name)
            add('Synthetic Soup');guest.locator('#closeCartBtn').click();guest.locator('.add-to-cart[data-name="Synthetic Salad"]').click();guest.locator('#cartIcon').click();expect(guest.locator('.cart-item')).to_have_count(2)
            keys=[];guest.on('request',lambda r:keys.append(r.headers.get('idempotency-key')) if r.method=='POST' and r.url.endswith('/api/order/create') else None)
            with app.app_context():db.session.get(MenuItem,2).stop_listed=True;db.session.commit()
            def wrong_rejection(route,kind):
                sent=route.request.headers['idempotency-key'];body={'error':'Unverified response','code':'menu_changed','request_key':sent,'visit_id':v1}
                if kind=='key':body['request_key']='00000000-0000-4000-8000-000000000000'
                elif kind=='visit':body['visit_id']=v2
                elif kind=='generic':body.pop('code')
                route.fulfill(status=409,json=body)
            for kind in ('key','visit','generic'):
                guest.route('**/api/order/create',(lambda value:lambda route:wrong_rejection(route,value))(kind),times=1)
                guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Предыдущая отправка не подтверждена')
                guest.locator('.cart-item').filter(has_text='Synthetic Salad').locator('button').last.click();expect(guest.locator('.cart-item')).to_have_count(2)
                expect(guest.locator('#kioskClearRecovery')).to_be_visible()
            guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');expect(guest.locator('#cartNotice')).to_contain_text('недоступно');expect(guest.locator('.cart-item')).to_have_count(2)
            stop_key=keys[0];assert len(keys)==4 and all(k==stop_key for k in keys)
            with app.app_context():assert Order.query.count()==OrderEvent.query.count()==0
            guest.reload();guest.locator('#cartIcon').click();expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');expect(guest.locator('.cart-item')).to_have_count(2)
            # A second document in the same profile begins a retry by clearing
            # the durable marker. This real storage event must lock the old
            # window without overwriting the other document's pending key/cart.
            other=guest.context.new_page();other.goto(base+'/kiosk/guest');expect(other.locator('#kioskGuestStatus')).to_contain_text('Меню изменилось')
            other.evaluate("scope=>{const k='restoparkKioskPending:'+scope,p=JSON.parse(localStorage.getItem(k));delete p.menuRejection;localStorage.setItem(k,JSON.stringify(p))}",str(v1))
            expect(guest.locator('#cartNotice')).to_contain_text('Корзина изменилась в другом окне');expect(guest.locator('#checkoutBtn')).to_be_disabled();expect(guest.locator('.cart-item')).to_have_count(2)
            assert guest.evaluate("scope=>JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).key",str(v1))==stop_key
            assert guest.evaluate("scope=>!JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).menuRejection",str(v1));other.close()
            guest.reload();guest.locator('#cartIcon').click();expect(guest.locator('#cartNotice')).to_contain_text('Предыдущая отправка не подтверждена');guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');assert len(keys)==5 and keys[-1]==stop_key
            # A missed/delayed storage event must not bypass the re-read at
            # the point of edit. Simulate a change in this document (no event).
            guest.evaluate("scope=>{const k='restoparkKioskPending:'+scope,p=JSON.parse(localStorage.getItem(k));delete p.menuRejection;localStorage.setItem(k,JSON.stringify(p))}",str(v1))
            guest.locator('.cart-item').filter(has_text='Synthetic Salad').locator('button').last.click();expect(guest.locator('#cartNotice')).to_contain_text('Корзина изменилась в другом окне');expect(guest.locator('.cart-item')).to_have_count(2);assert len(keys)==5
            assert guest.evaluate("scope=>{const p=JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope));return p.cart===localStorage.getItem('restoparkKioskCart:'+scope)&&!p.menuRejection}",str(v1))
            guest.reload();guest.locator('#cartIcon').click();guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');assert len(keys)==6 and keys[-1]==stop_key
            guest.locator('.cart-item').filter(has_text='Synthetic Salad').locator('button').last.click();expect(guest.locator('.cart-item')).to_have_count(1);expect(guest.locator('.cart-item')).to_contain_text('Synthetic Soup');expect(guest.locator('#checkoutBtn')).to_have_text('Отправить заказ')
            with app.app_context():db.session.get(MenuItem,2).stop_listed=False;db.session.get(MenuItem,1).price=300;db.session.commit()
            guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Цена блюда');expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан')
            assert len(keys)==7 and keys[-1]!=stop_key;price_key=keys[-1];keys.clear()
            guest.reload();guest.locator('#cartIcon').click();expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');expect(guest.locator('#cartItems')).to_contain_text('250 ₽')
            # A restored quote allows same-key replay. Lose its acknowledgement
            # below: the old rejection marker must be absent before POST.
            with app.app_context():assert Order.query.count()==OrderEvent.query.count()==0;db.session.get(MenuItem,1).price=250;db.session.commit()
            assert not guest.evaluate("token=>JSON.stringify(localStorage).includes(token)||JSON.stringify(sessionStorage).includes(token)",urlsplit(url1).fragment)
            guest.evaluate("()=>{window.savedSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restoparkKioskPending:'))throw new DOMException('quota','QuotaExceededError');return window.savedSetItem.call(this,k,v)}}")
            guest.locator('#checkoutBtn').click();expect(guest.locator('#toast')).to_contain_text('Запрос не отправлен');expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');assert not keys
            with app.app_context():assert Order.query.count()==0
            expect(guest.locator('#cartNotice')).to_contain_text('Заказ не создан');assert guest.evaluate("scope=>JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).menuRejection.request_key",str(v1))==price_key
            guest.evaluate("()=>{Storage.prototype.setItem=window.savedSetItem;delete window.savedSetItem}")
            # Even a plausible HTTP200 with the wrong visit after an explicitly
            # rejected checkout is ambiguous, not permission to change the cart.
            guest.route('**/api/order/create',lambda route:route.fulfill(status=200,json={'order_id':987,'order_number':'FAKE','total_price':250,'request_key':price_key,'visit_id':v2,'replayed':False}),times=1)
            guest.locator('#checkoutBtn').click();expect(guest.locator('#cartNotice')).to_contain_text('Предыдущая отправка не подтверждена');assert keys==[price_key]
            assert guest.evaluate("scope=>!JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).menuRejection",str(v1))
            guest.locator('.cart-item').locator('button').last.click();expect(guest.locator('.cart-item')).to_have_count(1)
            with app.app_context():assert Order.query.count()==0
            def drop_reply(route):
                actual=route.fetch();assert actual.status==200;route.fulfill(status=503,content_type='application/json',body='{"error":"temporary network failure"}')
            guest.route('**/api/order/create',drop_reply,times=1)
            with guest.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/order/create')):guest.locator('#checkoutBtn').click()
            expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');expect(guest.locator('#checkoutBtn')).to_be_enabled();expect(guest.locator('#kioskDisconnect')).to_be_disabled()
            assert keys==[price_key,price_key]
            assert guest.evaluate("scope=>!JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).menuRejection",str(v1))
            guest.locator('.cart-item').locator('button').last.click();expect(guest.locator('.cart-item')).to_have_count(1)
            with app.app_context():assert Order.query.count()==1 and Order.query.one().visit_id==v1
            # Rotate the QR from the existing POS. An unconfirmed draft must stay
            # bound to the old visit and a different QR must not change its grant.
            select(1);new_url1=qr();assert new_url1!=url1
            guest.reload();expect(guest.locator('#kioskPairForm')).to_be_visible();expect(guest.locator('#kioskGuestStatus')).to_contain_text('Неподтверждённый заказ счёта №'+str(v1))
            pair(url2);expect(guest.locator('#kioskGuestStatus')).to_contain_text('Ожидается QR прежнего счёта');expect(guest.locator('.add-to-cart').first).to_be_disabled()
            pair(new_url1);expect(guest.locator('body')).to_contain_text('Ваш стол: Table 1');expect(guest.locator('#kioskPairForm')).to_be_hidden();guest.locator('#cartIcon').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку')
            # Server confirms a replay, but browser fails to replace old cart.
            # The stored key must survive so a reload cannot create a new order.
            guest.evaluate("()=>{window.savedSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restoparkKioskCart:')&&v==='[]')throw new DOMException('quota','QuotaExceededError');return window.savedSetItem.call(this,k,v)}}")
            guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!');expect(guest.locator('#cartItems')).to_contain_text('250 ₽');expect(guest.locator('#kioskGuestStatus')).to_contain_text('Хранилище терминала недоступно');assert len(keys)==3 and keys[0]==keys[1]==keys[2]
            assert guest.evaluate("scope=>JSON.parse(localStorage.getItem('restoparkKioskPending:'+scope)).key",str(v1))==keys[0]
            guest.evaluate("()=>{Storage.prototype.setItem=window.savedSetItem;delete window.savedSetItem}")
            guest.reload();guest.locator('#cartIcon').click();expect(guest.locator('#checkoutBtn')).to_have_text('Повторить отправку');guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!');assert len(keys)==4 and keys[0]==keys[1]==keys[2]==keys[3]
            with app.app_context():assert Order.query.count()==1
            guest.locator('#checkoutBtn').click();guest.locator('#kioskDisconnect').click();expect(guest.locator('#kioskPairForm')).to_be_visible();expect(guest.locator('.add-to-cart').first).to_be_disabled();pair(urlsplit(url2).fragment);expect(guest.locator('body')).to_contain_text('Ваш стол: Table 2');add('Synthetic Salad');guest.locator('#checkoutBtn').click();expect(guest.locator('#cartHeading')).to_have_text('Заказ принят!');assert len(keys)==5 and keys[4]!=keys[0]
            guest.locator('#checkoutBtn').click();guest.locator('#kioskDisconnect').click();expect(guest.locator('#kioskPairForm')).to_be_visible()
            # Staff orders use the ordinary POS receipt path and same database.
            select(1);staff.locator('#catalog').get_by_role('button',name='Synthetic Salad',exact=False).click()
            if width>850:
                staff.locator('#send').scroll_into_view_if_needed();assert staff.locator('#hall').evaluate('el=>el.getBoundingClientRect().top>=0 && el.getBoundingClientRect().bottom<=innerHeight+1')
            staff.locator('#send').click();expect(staff.locator('#detail')).to_contain_text('2 заказов')
            with app.app_context():
                assert Order.query.count()==3 and OrderEvent.query.filter_by(event_type='created').count()==3
                assert sorted((o.visit_id,o.total_price,o.source) for o in Order.query.all())==sorted([(v1,250,'guest'),(v2,150,'guest'),(v1,150,'staff')]);assert DiningVisit.query.filter_by(closed_at=None).count()==2
            kitchen=page();kitchen.goto(base+'/admin/login');kitchen.locator('[name=username]').fill('kitchen');kitchen.locator('[name=password]').fill(pwd);kitchen.locator('button[type=submit]').click();expect(kitchen.locator('.order-card')).to_have_count(3)
            for _ in range(3):kitchen.get_by_role('button',name='Начать готовить').first.click();expect(kitchen.get_by_role('button',name='Готово').first).to_be_visible()
            for _ in range(3):kitchen.get_by_role('button',name='Готово').first.click()
            expect(kitchen.locator('.status-ready')).to_have_count(3)
            staff.goto(base+'/waiter');expect(staff.locator('#readyOrders .order-card')).to_have_count(3)
            for _ in range(3):staff.get_by_role('button',name='Выдано',exact=True).first.click()
            expect(staff.locator('#readyOrders .order-card')).to_have_count(0)
            with app.app_context():assert all(o.fulfillment_status=='completed' and not o.paid for o in Order.query.all())
            staff.get_by_role('link',name='← Залы и счета').click();expect(staff.locator('body')).to_have_class('kiosk-pos');assert staff.evaluate('document.documentElement.scrollWidth <= innerWidth+1');assert guest.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            staff.locator('#logoutForm button').click();expect(staff).to_have_url(base+'/kiosk/pos');expect(staff.locator('h2')).to_contain_text('Вход сотрудника POS');assert staff.request.get(base+'/api/pos/hall').status==401
            assert not errors,errors;assert not external,external
            print(f'PASS: local kiosk guest/POS {width}px, exact QR recovery + separate sessions, real same DB order/KDS/waiter, logout, no external requests.')
            browser.close()
    finally:server.shutdown();thread.join(timeout=3)
