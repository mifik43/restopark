import os
import re
import uuid
import tempfile
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy import text
from werkzeug.security import generate_password_hash

# Never inherit the deployed database or credentials. Integration tests accept
# only a dedicated DB on loopback; normal runs use in-memory SQLite.
uri = os.environ.get('RESTO_TEST_POSTGRES_URI', 'sqlite://')
if uri != 'sqlite://':
    url = make_url(uri)
    if url.get_backend_name() != 'postgresql' or url.host not in ('127.0.0.1','localhost','::1') or url.database != 'resto_test_db':
        raise RuntimeError('Integration tests require a dedicated loopback resto_test_db')
_test_files=tempfile.TemporaryDirectory(prefix='rp-test-files-')
os.environ.update(DATABASE_URL=uri, SECRET_KEY='testing-only-no-production-secret', SESSION_COOKIE_SECURE='false',
                  ADMIN_USERNAME='', ADMIN_PASSWORD='', DISABLE_CAMERAS='1', UPLOAD_FOLDER=_test_files.name,
                  PRINTER_TYPE='file', PRINTER_FILE_PATH=_test_files.name+'/test-receipt.bin',
                  PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100')
from app import app
from models import db, Category, MenuItem, Order, OrderItem, OrderEvent, StaffUser, HelpRequest, CashRegister, CashShift, CashMovement
from flask_migrate import upgrade

ROOT=Path(__file__).resolve().parents[1]
TEST_PASSWORD='synthetic-password-for-tests'
TEST_HASH=generate_password_hash(TEST_PASSWORD)

@pytest.fixture(autouse=True)
def database(tmp_path):
    app.config.update(TESTING=True,UPLOAD_FOLDER=str(tmp_path),ADMIN_USERNAME=None,ADMIN_PASSWORD=None,
                      ALLOW_UNASSIGNED_GUEST_ORDERS=True,PUBLIC_BASE_URL='')
    with app.app_context():
        db.drop_all()
        db.session.execute(text('DROP TABLE IF EXISTS alembic_version')); db.session.commit()
        db.create_all()
        c=Category(name='Test',slug='test');db.session.add(c);db.session.flush()
        db.session.add_all([MenuItem(name='Soup',price=250,category_id=c.id,is_available=True,estimated_time=12),
                            MenuItem(name='Hidden',price=160,category_id=c.id,is_available=False)])
        for role in ('admin','manager','cashier','kitchen','waiter','warehouse'):
            db.session.add(StaffUser(username=role,password_hash=TEST_HASH,role=role))
        db.session.flush()
        owner=StaffUser.query.filter_by(role='admin').one()
        register=CashRegister(name='Synthetic register',name_key='synthetic register',active=True)
        db.session.add(register);db.session.flush()
        db.session.add(CashShift(register_id=register.id,register_name=register.name,opened_by_id=owner.id,opened_by_name=owner.username,opening_cash=1000,opening_reason='Synthetic fixture'))
        db.session.commit()
    yield
    with app.app_context():
        db.session.remove();db.drop_all();db.session.execute(text('DROP TABLE IF EXISTS alembic_version'));db.session.commit()


def token(client, path='/menu'):
    page=client.get(path)
    assert page.status_code==200
    body=page.get_data(as_text=True)
    match=re.search(r'(?:name="csrf-token" content|name="csrf_token" value)="([^"]+)"',body)
    assert match, path
    return match.group(1)


def login(role):
    client=app.test_client(); t=token(client,'/admin/login')
    result=client.post('/admin/login',data={'username':role,'password':TEST_PASSWORD,'csrf_token':t})
    assert result.status_code==302, result.get_data(as_text=True)
    return client,token(client,result.location)


def create(client=None, csrf=None, cart=None, key=None, **extra):
    if client is None: client=app.test_client()
    if csrf is None: csrf=token(client)
    data={'cart':cart if cart is not None else [{'id':1,'quantity':2,'price':1}],**extra}
    return client.post('/api/order/create',json=data,headers={'X-CSRFToken':csrf,'Idempotency-Key':key or str(uuid.uuid4())})


def staff_post(client,t,path,body=None):
    return client.post(path,json=body or {},headers={'X-CSRFToken':t})


def cash_payload(oid,shift_id=1):
    with app.app_context():
        order=db.session.get(Order,oid)
        return {'method':'manual_cash','expected_total':order.total_price,
                'expected_financial_revision':order.financial_revision,'cash_shift_id':shift_id}


def test_fresh_migration_preserves_existing_order_and_legacy_payment():
    with app.app_context():
        db.drop_all();upgrade(directory=str(ROOT/'migrations'),revision='0a7bd64e2ff6')
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(10,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id) VALUES(10,'Old soup',250,10)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(10,'OLD','paid',true,CURRENT_TIMESTAMP,250)"))
        db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price) VALUES(10,10,10,1,250)"))
        db.session.commit();upgrade(directory=str(ROOT/'migrations'))
        order=db.session.get(Order,10); assert order.fulfillment_status=='confirmed'
        assert order.payment_status=='legacy_unverified' and order.paid_at is None
        assert order.items.first().item_name=='Old soup'
        assert StaffUser.query.count()==0 and OrderEvent.query.count()==0


def test_roles_and_no_legacy_session_bypass():
    guest=app.test_client();g=token(guest)
    with guest.session_transaction() as s:s['admin_logged_in']=True
    assert guest.get('/admin').status_code==302
    for path in ['/api/orders/active','/api/sales/data','/api/help-requests/active','/api/stats/games']:
        assert guest.get(path).status_code==401
    for path in ['/kitchen','/kitchen-admin','/waiter']:
        assert guest.get(path).status_code==302
    assert staff_post(guest,g,'/api/order/1/pay',{'method':'manual_cash'}).status_code==401
    kitchen,t=login('kitchen');assert kitchen.get('/kitchen').status_code==200;assert kitchen.get('/admin').status_code==403
    assert kitchen.get('/api/sales/data').status_code==403
    waiter,_=login('waiter');assert waiter.get('/waiter').status_code==200;assert waiter.get('/kitchen').status_code==403
    cashier,_=login('cashier');assert cashier.get('/admin/orders').status_code==200;assert cashier.get('/admin/items').status_code==403
    manager,_=login('manager');assert manager.get('/admin/sales').status_code==200;assert manager.get('/admin/items').status_code==403
    assert kitchen.get('/api/orders/active').headers['Cache-Control']=='no-store'


def test_csrf_required_for_guest_and_staff():
    guest=app.test_client(); token(guest)
    assert guest.post('/api/order/create',json={'cart':[{'id':1,'quantity':1}]},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==400
    assert guest.post('/api/help-request',json={'table':'1'}).status_code==400
    admin,t=login('admin'); assert admin.get('/admin/items/delete/1').status_code==405
    assert admin.post('/admin/items/delete/1').status_code==400
    assert admin.get('/admin/logout').status_code==405
    assert admin.post('/admin/logout',data={'csrf_token':t}).status_code==302
    assert admin.get('/admin').status_code==302


def test_account_bootstrap_only_explicit_and_session_revocation():
    with app.app_context(): CashShift.query.delete();StaffUser.query.delete();db.session.commit()
    client=app.test_client();t=token(client,'/admin/login')
    assert client.post('/admin/login',data={'username':'admin','password':TEST_PASSWORD,'csrf_token':t}).status_code==401
    app.config.update(ADMIN_USERNAME='owner', ADMIN_PASSWORD=TEST_PASSWORD)
    assert client.post('/admin/login',data={'username':'owner','password':TEST_PASSWORD,'csrf_token':t}).status_code==302
    with app.app_context():
        who=StaffUser.query.one();assert who.username=='owner' and who.password_hash!=TEST_PASSWORD
        who.session_version+=1;db.session.commit()
    assert client.get('/admin').status_code==302
    with app.app_context(): assert StaffUser.query.count()==1


def test_login_rate_limit_shared_across_sessions():
    for _ in range(10):
        client=app.test_client(); t=token(client,'/admin/login')
        assert client.post('/admin/login',data={'username':'kitchen','password':'wrong','csrf_token':t}).status_code==401
    client=app.test_client(); t=token(client,'/admin/login')
    r=client.post('/admin/login',data={'username':'kitchen','password':TEST_PASSWORD,'csrf_token':t})
    assert r.status_code==429 and int(r.headers['Retry-After'])>0


@pytest.mark.parametrize('cart,status', [([],400),([{'id':1,'quantity':-1}],400),([{'id':1,'quantity':True}],400),([{'id':1,'quantity':'2'}],400),([{'id':1,'quantity':0}],400),([{'id':1,'quantity':101}],400),([{'id':2,'quantity':1}],409),([{'id':999,'quantity':1}],409),([{'id':1,'quantity':1},{'id':2,'quantity':1}],409),([{}],400),([{'id':1,'quantity':90},{'id':1,'quantity':20}],400)])
def test_invalid_cart_atomic(cart,status):
    r=create(cart=cart);assert r.status_code==status, r.get_json()
    with app.app_context(): assert Order.query.count()==0 and OrderItem.query.count()==0


def test_invalid_json_and_key():
    c=app.test_client();t=token(c)
    assert c.post('/api/order/create',data='null',content_type='application/json',headers={'X-CSRFToken':t,'Idempotency-Key':str(uuid.uuid4())}).status_code==400
    assert c.post('/api/order/create',json={'cart':[{'id':1,'quantity':1}]},headers={'X-CSRFToken':t}).status_code==400


def test_price_idempotency_scope_and_snapshot():
    c=app.test_client();t=token(c);key=str(uuid.uuid4())
    first=create(c,t,key=key);assert first.status_code==200 and first.json['total_price']==500 and first.json['request_key']==key and first.json['visit_id'] is None
    second=create(c,t,key=key);assert second.status_code==200 and second.json['order_id']==first.json['order_id'] and second.json['replayed'] and second.json['request_key']==key and second.json['visit_id'] is None and second.json['total_price']==500
    assert create(c,t,key=key,cart=[{'id':1,'quantity':1}]).status_code==409
    assert create(key=key).status_code==409
    with app.app_context():
        assert Order.query.count()==1 and OrderEvent.query.count()==1
        item=OrderItem.query.one();assert item.item_name=='Soup' and item.estimated_time==12
        assert item.price==250 and item.quantity==2


def test_fulfillment_payment_and_reports():
    guest=app.test_client();g=token(guest);oid=create(guest,g).json['order_id'];path=f'/api/order/{oid}'
    admin,a=login('admin');kitchen,k=login('kitchen');waiter,w=login('waiter');cashier,c=login('cashier')
    assert admin.get('/api/sales/data').json['total_revenue']==0
    assert staff_post(guest,g,path+'/status',{'status':'cooking'}).status_code==401
    assert staff_post(waiter,w,path+'/status',{'status':'cooking'}).status_code==403
    assert staff_post(kitchen,k,path+'/status',{'status':'ready'}).status_code==409
    assert staff_post(kitchen,k,path+'/status',{'status':'cooking'}).json['status']=='cooking'
    assert staff_post(kitchen,k,path+'/status',{'status':'ready'}).json['status']=='ready'
    active=waiter.get('/api/orders/active').json;assert active[0]['status']=='ready' and active[0]['created_at'].endswith('+00:00')
    assert staff_post(kitchen,k,path+'/pay',{'method':'manual_cash'}).status_code==403
    assert staff_post(cashier,c,path+'/pay',{'method':'card'}).status_code==400
    assert staff_post(cashier,c,path+'/pay',cash_payload(oid)).json['payment_status']=='recorded'
    assert waiter.get('/api/orders/active').json[0]['status']=='ready'
    assert staff_post(cashier,c,path+'/pay',cash_payload(oid)).status_code==200
    assert staff_post(kitchen,k,path+'/status',{'status':'completed'}).status_code==403
    assert staff_post(waiter,w,path+'/status',{'status':'completed'}).json['status']=='completed'
    assert waiter.get('/api/orders/active').json==[]
    assert staff_post(kitchen,k,path+'/status',{'status':'cooking'}).status_code==409
    report=admin.get('/api/sales/data').json;assert report['total_revenue']==500 and report['paid_orders']==1 and report['avg_check']==500
    with app.app_context():
        assert OrderEvent.query.filter_by(event_type='payment_recorded').count()==1
        assert CashMovement.query.filter_by(kind='sale').count()==1
        assert OrderEvent.query.filter_by(event_type='fulfillment').count()==3
        assert db.session.get(Order,oid).paid_by_id is not None


def test_legacy_paid_excluded_from_verified_revenue():
    with app.app_context():db.session.add(Order(order_number='LEGACY',status='paid',paid=True,total_price=500));db.session.commit()
    admin,t=login('admin');r=admin.get('/api/sales/data').json
    assert r['total_revenue']==0 and r['legacy_unverified_count']==1 and r['legacy_unverified_total']==500
    assert staff_post(admin,t,'/api/order/1/pay',cash_payload(1)).status_code==409


def test_help_and_game_telemetry():
    guest=app.test_client();t=token(guest);staff,s=login('waiter');admin,_=login('admin')
    assert staff_post(guest,t,'/api/help-request',{'table':'10'}).status_code==200
    assert staff_post(guest,t,'/api/help-request',{'table':'10'}).status_code==200
    help_rows=staff.get('/api/help-requests/active').json;assert len(help_rows)==1
    p=f"/api/help-request/{help_rows[0]['id']}/resolve"
    assert staff_post(guest,t,p).status_code==401;assert staff_post(staff,s,p).status_code==200
    gid=guest.post('/api/game/start',json={'game':'snake'}).json['session_id']
    assert app.test_client().post('/api/game/end',json={'session_id':gid}).status_code==404
    assert guest.post('/api/game/end',json={'session_id':gid}).status_code==200
    assert admin.get('/api/stats/games').json['snake']['count']==1
    assert admin.get('/api/sales/data?days=999999999').status_code==400


def test_catalog_eta_archive_and_export_history():
    create();admin,t=login('admin')
    # Update current menu name; historical price/name remain separate.
    data={'name':'Renamed','price':'300','category_id':'1','estimated_time':'31','is_available':'on','csrf_token':t}
    assert admin.post('/admin/items/edit/1',data=data).status_code==302
    with app.app_context(): assert db.session.get(MenuItem,1).estimated_time==31 and OrderItem.query.one().display_name=='Soup'
    assert admin.post('/admin/items/add',data={**data,'name':'New','estimated_time':'42'}).status_code==302
    with app.app_context():assert MenuItem.query.filter_by(name='New').one().estimated_time==42
    assert admin.post('/admin/items/add',data={**data,'price':'bad'}).status_code==400
    assert admin.post('/admin/categories/edit/1',data={'name':'Test','slug':'test','parent_id':'1','order':'0','csrf_token':t}).status_code==400
    assert admin.post('/admin/items/delete/1',data={'csrf_token':t}).status_code==302
    with app.app_context():assert not db.session.get(MenuItem,1).is_available and OrderItem.query.one().display_name=='Soup'
    assert admin.post('/admin/categories/delete/1',data={'csrf_token':t}).status_code==409
    assert 'Soup' in admin.get('/admin/orders/export/csv').get_data(as_text=True)
    assert admin.get('/admin/orders/export/excel').status_code==200
    assert admin.get('/admin/orders/export/print').status_code==200
    assert admin.get('/admin/order/1/print').status_code==405


def test_postgres_concurrent_order_idempotency():
    if uri=='sqlite://':pytest.skip('requires dedicated PostgreSQL')
    client=app.test_client();t=token(client);cookie=client.get_cookie('session').value;key=str(uuid.uuid4())
    def send():
        c=app.test_client();c.set_cookie('session',cookie)
        return create(c,t,key=key)
    with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(lambda _:send(),range(2)))
    assert [x.status_code for x in r]==[200,200] and r[0].json['order_id']==r[1].json['order_id']
    with app.app_context():assert Order.query.count()==1


def test_image_upload_validates_content():
    from PIL import Image
    admin,t=login('admin')
    data={'name':'New with photo','price':'50','category_id':'1','estimated_time':'15','is_available':'on','csrf_token':t}
    assert admin.post('/admin/items/add',data={**data,'image':(io.BytesIO(b'synthetic non-image'),'fake.jpg')}).status_code==400
    output=io.BytesIO();Image.new('RGB',(16,16),(40,60,80)).save(output,format='PNG');output.seek(0)
    assert admin.post('/admin/items/add',data={**data,'image':(output,'fixture.png')}).status_code==302
    with app.app_context():
        entry=MenuItem.query.filter_by(name='New with photo').one()
        assert re.fullmatch(r'/static/uploads/[0-9a-f]{32}\.jpg',entry.image_path)
        with Image.open(Path(app.config['UPLOAD_FOLDER'])/Path(entry.image_path).name) as image: assert image.format=='JPEG'


def test_postgres_concurrent_record_payment():
    if uri=='sqlite://':pytest.skip('requires dedicated PostgreSQL')
    oid=create().json['order_id']; cashier,t=login('cashier'); cookie=cashier.get_cookie('session').value
    def send():
        c=app.test_client();c.set_cookie('session',cookie)
        return staff_post(c,t,f'/api/order/{oid}/pay',cash_payload(oid))
    with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(lambda _:send(),range(2)))
    assert all(x.status_code in (200,409) for x in r) and any(x.status_code==200 for x in r)
    with app.app_context():
        assert db.session.get(Order,oid).payment_status=='recorded'
        assert OrderEvent.query.filter_by(event_type='payment_recorded').count()==1
        assert CashMovement.query.filter_by(kind='sale').count()==1
