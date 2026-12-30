"""Kitchen keyboard navigation survives real polling of synthetic orders."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-kds-focus-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='kds-focus-browser-test-only',
        SESSION_COOKIE_SECURE='false',ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp,
        ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',PRINTER_TYPE='file',
        PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
    from app import app
    from models import db,Category,MenuItem,Order,OrderItem,StaffUser,OrderItemEvent
    pwd='synthetic-browser-password'
    with app.app_context():
        db.create_all()
        category=Category(name='Test',slug='test')
        db.session.add(category);db.session.flush()
        item=MenuItem(name='Synthetic Soup',price=250,category_id=category.id,is_available=True)
        db.session.add(item);db.session.add(StaffUser(username='kitchen',role='kitchen',password_hash=generate_password_hash(pwd)))
        db.session.flush()
        for number in ('FOCUS-A','FOCUS-B'):
            order=Order(order_number=number,status='confirmed',total_price=250,source='staff')
            db.session.add(order);db.session.flush()
            db.session.add(OrderItem(order_id=order.id,menu_item_id=item.id,item_name=item.name,price=250,quantity=1,status='confirmed'))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs)
            for width in (320,390,1100):
                ctx=browser.new_context(viewport={'width':width,'height':844})
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill('kitchen');page.locator('[name=password]').fill(pwd)
                page.locator('button[type=submit]').click();expect(page).to_have_url(base+'/kitchen')
                expect(page.locator('#queueConnection')).to_have_attribute('data-state','fresh')
                expect(page.locator('.order-card')).to_have_count(2)
                card=page.locator('.order-card').filter(has_text='FOCUS-A')
                action=card.get_by_role('button',name='Начать готовить')
                count_before=page.evaluate("document.querySelectorAll('.order-card').length")
                assert count_before==2
                action.focus();expect(action).to_be_focused()
                def poll():
                    page.evaluate("""()=>{
                        window.replacedOrders=0;
                        if(window.orderFocusObserver)window.orderFocusObserver.disconnect();
                        window.orderFocusObserver=new MutationObserver(()=>window.replacedOrders++);
                        window.orderFocusObserver.observe(document.getElementById('ordersContainer'),{childList:true});
                    }""")
                    # Natural periodic queue read, not a click on the refresh button.
                    with page.expect_response(lambda r:r.url.endswith('/api/orders/active') and r.status==200,timeout=10000):
                        pass
                    page.wait_for_function('window.replacedOrders>0')
                poll()
                active=page.evaluate('document.activeElement.tagName+":"+document.activeElement.textContent.slice(0,40)')
                print(f'{width}px focus after fresh poll: {active}',flush=True)
                expect(action).to_be_focused()
                # A changed queue must retain exactly that same action, even
                # when the other card's item has moved to cooking.
                with app.app_context():
                    other=Order.query.filter_by(order_number='FOCUS-B').one()
                    other.status='cooking';other.items.one().status='cooking';db.session.commit()
                poll()
                expect(page.locator('.order-card').filter(has_text='FOCUS-B').get_by_role('button',name='Готово')).to_be_visible()
                expect(action).to_be_focused()
                # If that exact action disappears, don't place keyboard focus on
                # the next status action or on a neighboring order's button.
                with app.app_context():
                    current=Order.query.filter_by(order_number='FOCUS-A').one()
                    current.status='cooking';current.items.one().status='cooking';db.session.commit()
                poll()
                expect(card.get_by_role('button',name='Готово')).to_be_visible()
                expect(page.locator('#ordersContainer')).to_be_focused()
                page.keyboard.press('Enter')
                assert page.evaluate("!document.activeElement.matches('.order-card button')")
                # A poll must not steal focus from the station filter either.
                station=page.locator('#stationFilter');station.focus();poll();expect(station).to_be_focused()
                assert not errors,errors
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
                with app.app_context():
                    assert OrderItemEvent.query.count()==0
                    for order in Order.query.all():
                        order.status='confirmed';order.items.one().status='confirmed'
                    db.session.commit()
                ctx.close()
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
print('PASS: kitchen focused action stays on the same order during automatic polling.')
