"""Ready dishes stay easy to find on a narrow waiter screen (synthetic only)."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-waiter-priority-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='waiter-priority-test-only',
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
        db.session.add(item);db.session.add(StaffUser(username='waiter',role='waiter',password_hash=generate_password_hash(pwd)))
        db.session.flush()
        for i in range(8):
            order=Order(order_number=f'COOK-{i}',status='cooking',total_price=250,source='staff')
            db.session.add(order);db.session.flush()
            db.session.add(OrderItem(order_id=order.id,menu_item_id=item.id,item_name=item.name,price=250,quantity=1,status='cooking'))
        order=Order(order_number='READY-ONE',status='ready',total_price=250,source='staff')
        db.session.add(order);db.session.flush()
        line=OrderItem(order_id=order.id,menu_item_id=item.id,item_name=item.name,price=250,quantity=1,status='ready',
                       ready_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.session.add(line);db.session.flush();ready_id=line.id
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
                page.goto(base+'/admin/login');page.locator('[name=username]').fill('waiter');page.locator('[name=password]').fill(pwd)
                page.locator('button[type=submit]').click();expect(page).to_have_url(base+'/pos')
                page.goto(base+'/waiter');expect(page).to_have_url(base+'/waiter')
                expect(page.locator('#queueConnection')).to_have_attribute('data-state','fresh')
                ready=page.locator('#readyOrders');cooking=page.locator('#cookingOrders')
                expect(ready.locator('.order-card')).to_have_count(1)
                expect(cooking.locator('.order-card')).to_have_count(8)
                expect(ready).to_contain_text('READY-ONE')
                r,c=ready.bounding_box(),cooking.bounding_box()
                print(f'{width}px ready y={r["y"]:.0f} cooking y={c["y"]:.0f} ready x={r["x"]:.0f} cooking x={c["x"]:.0f}',flush=True)
                if width<768:
                    assert r['y']<c['y'], 'Ready dish buried below the entire cooking queue'
                    assert r['y'] < 844, 'Ready queue starts outside initial viewport'
                else:
                    assert r['x']>c['x'] and abs(r['y']-c['y'])<2, 'Desktop two-column layout changed'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
                assert not errors,errors
                if width==320:
                    with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/items/'+str(ready_id)+'/status')) as response:
                        ready.get_by_role('button',name='Выдано',exact=True).click()
                    assert response.value.status==200
                    expect(ready.locator('.order-card')).to_have_count(0)
                    expect(cooking.locator('.order-card')).to_have_count(8)
                    with app.app_context():
                        assert db.session.get(OrderItem,ready_id).status=='completed'
                        assert OrderItem.query.filter_by(status='cooking').count()==8
                        assert OrderItemEvent.query.count()==1
                        # Subsequent viewport checks use a separate ready dish.
                        # Keep the completed mobile item and its sole event.
                        second=Order(order_number='READY-ONE-REPEAT',status='ready',total_price=250,source='staff')
                        db.session.add(second);db.session.flush()
                        db.session.add(OrderItem(order_id=second.id,menu_item_id=MenuItem.query.one().id,item_name='Synthetic Soup',
                                                 price=250,quantity=1,status='ready',ready_at=datetime.now(timezone.utc).replace(tzinfo=None)))
                        db.session.commit()
                ctx.close()
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
print('PASS: mobile waiter sees ready queue first; desktop columns unchanged; same ready dish delivered once.')
