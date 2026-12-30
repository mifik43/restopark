"""Visit/QR/POS regressions on synthetic SQLite or dedicated local PostgreSQL."""
import base64
import hashlib
import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from PIL import Image
from sqlalchemy import text
from flask_migrate import upgrade

from test_foundation import app, database, token, login, staff_post, uri, TEST_PASSWORD, cash_payload
from models import db, DiningRoom, DiningTable, DiningVisit, VisitEvent, Order, OrderEvent, OrderItem, HelpRequest, MenuItem
from pos import now_utc

@pytest.fixture(autouse=True)
def strict(database):
    app.config.update(ALLOW_UNASSIGNED_GUEST_ORDERS=False, PUBLIC_BASE_URL='',SESSION_COOKIE_SECURE=False)
    yield


def post(client,csrf,path,body=None,**headers):
    return client.post(path,json=body if body is not None else {},headers={'X-CSRFToken':csrf,**headers})


def setup_hall():
    admin,t=login('admin')
    r=post(admin,t,'/api/pos/rooms',{'name':'Основной зал'});assert r.status_code==201
    room=r.json['id']; tables=[]
    for i in range(1,3):
        r=post(admin,t,'/api/pos/tables',{'room_id':room,'label':f'Стол {i}','seats':4,'x':i,'y':1,'active':True});assert r.status_code==201
        tables.append(r.json['id'])
    return admin,t,room,tables


def open_table(client,t,table):
    r=post(client,t,f'/api/pos/tables/{table}/open');assert r.status_code in (200,201),r.json
    return r.json['visit_id']


def issue(client,t,visit):
    r=post(client,t,f'/api/pos/visits/{visit}/qr');assert r.status_code==200,r.json
    link=r.json['url'];u=urlsplit(link);assert u.path=='/table/join' and u.fragment and not u.query
    assert r.json['qr_image'].startswith('data:image/png;base64,')
    with Image.open(io.BytesIO(base64.b64decode(r.json['qr_image'].split(',',1)[1]))) as image: assert image.format=='PNG'
    assert r.headers.get('Cache-Control')=='no-store'
    with app.app_context():
        v=db.session.get(DiningVisit,visit);assert v.guest_token_hash==hashlib.sha256(u.fragment.encode()).hexdigest()
        assert v.guest_token_hash!=u.fragment
    return u.fragment


def join(client,bearer,expect=200):
    j=token(client,'/table/join')
    r=post(client,j,'/api/table/join',{'token':bearer});assert r.status_code==expect,r.json
    if expect==200:return token(client)
    return j


def guest_order(client,t,visit=None,key=None,**extra):
    h={'Idempotency-Key':key or str(uuid.uuid4())}
    if visit is not None:h['X-Visit-ID']=str(visit)
    return post(client,t,'/api/order/create',{'cart':[{'id':1,'quantity':2,'price':1}],**extra},**h)


def staff_order(client,t,visit,key=None,cart=None):
    return post(client,t,f'/api/pos/visits/{visit}/orders',{'cart':cart or [{'id':1,'quantity':1,'price':1}]},**{'Idempotency-Key':key or str(uuid.uuid4())})


def finish(kitchen,k,waiter,w,cashier,c,oid):
    path=f'/api/order/{oid}'
    assert staff_post(kitchen,k,path+'/status',{'status':'cooking'}).status_code==200
    assert staff_post(kitchen,k,path+'/status',{'status':'ready'}).status_code==200
    assert staff_post(waiter,w,path+'/status',{'status':'completed'}).status_code==200
    assert staff_post(cashier,c,path+'/pay',cash_payload(oid)).status_code==200


def test_menu_rejection_exact_scope_no_creation_and_replay_priority():
    admin,t,_,tables=setup_hall();v1=open_table(admin,t,tables[0]);v2=open_table(admin,t,tables[1])
    guest=app.test_client();g=join(guest,issue(admin,t,v1));key=str(uuid.uuid4())
    quote=[{'id':1,'quantity':2,'expected_unit_price':250}]
    with app.app_context():db.session.get(MenuItem,1).price=300;db.session.commit()
    r=guest_order(guest,g,v1,key=key,cart=quote)
    assert r.status_code==409 and r.json['code']=='menu_changed' and r.json['request_key']==key and r.json['visit_id']==v1
    assert 'order_id' not in r.json and 'replayed' not in r.json
    with app.app_context():assert Order.query.count()==OrderEvent.query.count()==OrderItem.query.count()==0
    # Wrong table and unrelated conflict can never assert a menu rejection.
    wrong=guest_order(guest,g,v2,key=key,cart=quote);assert wrong.status_code==409 and 'code' not in wrong.json
    new_quote=[{'id':1,'quantity':2,'expected_unit_price':300}]
    with app.app_context():db.session.get(MenuItem,1).stop_listed=True;db.session.commit()
    stop=guest_order(guest,g,v1,key=key,cart=new_quote);assert stop.status_code==409 and stop.json['code']=='menu_changed' and stop.json['request_key']==key and stop.json['visit_id']==v1
    with app.app_context():assert Order.query.count()==OrderEvent.query.count()==OrderItem.query.count()==0;db.session.get(MenuItem,1).stop_listed=False;db.session.commit()
    # The same immutable intent may safely retry when the menu becomes valid.
    created=guest_order(guest,g,v1,key=key,cart=new_quote);assert created.status_code==200 and created.json['total_price']==600
    with app.app_context():db.session.get(MenuItem,1).price=350;db.session.get(MenuItem,1).stop_listed=True;db.session.commit()
    replay=guest_order(guest,g,v1,key=key,cart=new_quote);assert replay.status_code==200 and replay.json['replayed'] and replay.json['order_id']==created.json['order_id'] and replay.json['total_price']==600
    conflict=guest_order(guest,g,v1,key=key,cart=[{'id':1,'quantity':1,'expected_unit_price':300}]);assert conflict.status_code==409 and 'code' not in conflict.json
    with app.app_context():assert Order.query.count()==OrderEvent.query.filter_by(event_type='created').count()==OrderItem.query.count()==1


def test_floor_roles_and_validation():
    guest=app.test_client();g=token(guest)
    assert guest.get('/pos').status_code==302
    assert guest.get('/api/pos/hall').status_code==401
    assert post(guest,g,'/api/pos/rooms',{'name':'Unauthorized'}).status_code==401
    admin,t,room,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen')
    assert waiter.get('/pos').status_code==200 and kitchen.get('/pos').status_code==403
    assert waiter.get('/api/pos/hall').status_code==200
    assert kitchen.get('/api/pos/hall').status_code==403
    assert post(waiter,w,'/api/pos/rooms',{'name':'Denied'}).status_code==403
    assert post(admin,t,'/api/pos/rooms',{'name':' ОСНОВНОЙ ЗАЛ '}).status_code==409
    data={'room_id':room,'label':'Other','seats':4,'x':1,'y':1,'active':True}
    assert post(admin,t,'/api/pos/tables',data).status_code==409
    assert post(admin,t,'/api/pos/tables',{**data,'x':3,'seats':0}).status_code==400
    assert post(admin,t,'/api/pos/tables',{**data,'x':13}).status_code==400
    assert post(admin,t,'/api/pos/tables',{**data,'x':3,'label':'СТОЛ 1'}).status_code==409
    assert admin.post('/api/pos/tables',json={**data,'x':3}).status_code==400
    r=admin.get('/api/pos/hall');assert r.headers['Cache-Control']=='no-store'
    assert len(r.json['rooms'][0]['tables'])==2
    assert all(t['visit'] is None for t in r.json['rooms'][0]['tables'])


def test_visit_open_protect_config_and_empty_close():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');v=open_table(waiter,w,tables[0]);assert open_table(admin,a,tables[0])==v
    with app.app_context():assert DiningVisit.query.count()==1 and VisitEvent.query.count()==1
    assert post(admin,a,f'/api/pos/rooms/{room}',{'name':'Renamed'}).status_code==409
    data={'room_id':room,'label':'Стол 1','seats':6,'x':3,'y':1,'active':True}
    assert post(admin,a,f'/api/pos/tables/{tables[0]}',{**data,'label':'New'}).status_code==409
    assert post(admin,a,f'/api/pos/tables/{tables[0]}',{**data,'active':False}).status_code==409
    assert post(admin,a,f'/api/pos/tables/{tables[0]}',data).status_code==200
    summary=waiter.get(f'/api/pos/visits/{v}').json['visit'];assert summary['can_close'] and summary['balance']==0
    assert post(waiter,w,f'/api/pos/visits/{v}/close').status_code==200
    assert post(waiter,w,f'/api/pos/visits/{v}/close').status_code==200
    assert post(admin,a,f'/api/pos/tables/{tables[0]}',{**data,'active':False}).status_code==200
    assert post(waiter,w,f'/api/pos/tables/{tables[0]}/open').status_code==409
    with app.app_context():assert VisitEvent.query.filter_by(event_type='closed').count()==1


def test_qr_binding_no_unassigned_guests_and_stale_tabs():
    admin,a,_,tables=setup_hall();v1=open_table(admin,a,tables[0]);v2=open_table(admin,a,tables[1]);q1=issue(admin,a,v1);q2=issue(admin,a,v2)
    guest=app.test_client();g=token(guest)
    assert guest_order(guest,g).status_code==403
    assert post(guest,g,'/api/help-request',{'table':'1'}).status_code==403
    assert guest.get(f'/api/pos/visits/{v1}').status_code==401
    assert post(guest,g,f'/api/pos/visits/{v1}/qr').status_code==401
    join(guest,'invalid',expect=403);g=join(guest,q1)
    assert 'Стол 1' in guest.get('/menu').get_data(as_text=True)
    assert guest_order(guest,g).status_code==409 # explicit visit assertion needed
    assert guest_order(guest,g,v2).status_code==409
    key=str(uuid.uuid4());r=guest_order(guest,g,v1,key,visit_id=v2,source='staff');assert r.status_code==200
    oid=r.json['order_id'];assert r.json['request_key']==key and r.json['visit_id']==v1 and r.json['total_price']==500 and not r.json['replayed']
    replay=guest_order(guest,g,v1,key);assert replay.json['order_id']==oid and replay.json['request_key']==key and replay.json['visit_id']==v1 and replay.json['total_price']==500 and replay.json['replayed']
    with app.app_context():
        order=db.session.get(Order,oid);assert order.visit_id==v1 and order.source=='guest' and order.total_price==500
        assert order.table_label=='Стол 1' and order.room_name=='Основной зал'
    # Second QR in another tab replaces the signed context. Old tab must not
    # accidentally order against the newly selected account.
    g2=join(guest,q2);assert guest_order(guest,g2,v1).status_code==409
    assert guest_order(guest,g2,v2,key).status_code==409
    assert guest_order(guest,g2,v2).status_code==200
    with app.app_context():assert Order.query.count()==2


def test_qr_rotation_expiry_and_close_revoke():
    admin,a,_,tables=setup_hall();v=open_table(admin,a,tables[0]);old=issue(admin,a,v);guest=app.test_client();g=join(guest,old)
    new=issue(admin,a,v);assert new!=old
    assert guest_order(guest,g,v).status_code==403
    join(app.test_client(),old,403);g=join(guest,new)
    with app.app_context():
        rec=db.session.get(DiningVisit,v);rec.guest_token_expires_at=now_utc()-timedelta(seconds=1);db.session.commit()
    assert guest_order(guest,g,v).status_code==403
    join(app.test_client(),new,403)
    new=issue(admin,a,v);g=join(guest,new)
    assert post(admin,a,f'/api/pos/visits/{v}/close').status_code==200
    assert guest_order(guest,g,v).status_code==403
    join(app.test_client(),new,403)
    assert post(admin,a,f'/api/pos/visits/{v}/qr').status_code==409
    v2=open_table(admin,a,tables[0]);assert v2!=v
    with app.app_context():assert db.session.get(DiningVisit,v).guest_token_hash is None


def test_pos_and_guest_one_bill_payment_serve_close():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen');cashier,c=login('cashier')
    v=open_table(waiter,w,tables[0]);q=issue(waiter,w,v);guest=app.test_client();g=join(guest,q)
    key=str(uuid.uuid4());s=staff_order(waiter,w,v,key);assert s.status_code==200
    assert s.json['request_key']==key and s.json['visit_id']==v and s.json['total_price']==250 and not s.json['replayed']
    replay=staff_order(waiter,w,v,key);assert replay.json['order_id']==s.json['order_id'] and replay.json['request_key']==key and replay.json['visit_id']==v and replay.json['total_price']==250 and replay.json['replayed']
    assert staff_order(waiter,w,v,key,cart=[{'id':1,'quantity':2}]).status_code==409
    assert staff_order(kitchen,k,v).status_code==403
    p=guest_order(guest,g,v);assert p.status_code==200
    detail=waiter.get(f'/api/pos/visits/{v}').json
    assert detail['visit']['total']==750 and detail['visit']['balance']==750
    assert detail['visit']['order_count']==2 and not detail['visit']['can_close']
    assert {o['source'] for o in detail['orders']}=={'guest','staff'}
    assert all(o['table_label']=='Стол 1' for o in detail['orders'])
    assert post(waiter,w,f'/api/pos/visits/{v}/close').status_code==409
    oid=s.json['order_id']; assert post(waiter,w,f'/api/order/{oid}/pay',{'method':'manual_cash'}).status_code==403
    assert post(cashier,c,f'/api/order/{oid}/pay',cash_payload(oid)).status_code==200
    assert post(waiter,w,f'/api/pos/visits/{v}/close').status_code==409
    for order in detail['orders']:finish(kitchen,k,waiter,w,cashier,c,order['id'])
    final=admin.get(f'/api/pos/visits/{v}').json['visit'];assert final['balance']==0 and final['can_close'] and final['all_served']
    assert post(waiter,w,f'/api/pos/visits/{v}/close').status_code==200
    assert staff_order(waiter,w,v).status_code==409
    assert admin.get('/api/pos/hall').json['rooms'][0]['tables'][0]['visit'] is None
    assert admin.get('/api/sales/data').json['total_revenue']==750
    with app.app_context():
        assert OrderEvent.query.filter_by(order_id=oid,event_type='created').one().actor_id is not None
        assert VisitEvent.query.filter_by(visit_id=v,event_type='closed').count()==1
        assert Order.query.filter_by(visit_id=v).count()==2


def test_help_uses_verified_table_and_deduplicates():
    admin,a,_,tables=setup_hall();v=open_table(admin,a,tables[0]);guest=app.test_client();g=join(guest,issue(admin,a,v))
    for _ in range(2):assert post(guest,g,'/api/help-request',{'table':'Spoof'},**{'X-Visit-ID':str(v)}).status_code==200
    assert post(guest,g,'/api/help-request',{},**{'X-Visit-ID':str(v+1)}).status_code==409
    rows=admin.get('/api/help-requests/active').json;assert len(rows)==1 and rows[0]['table_number']=='Стол 1' and rows[0]['room_name']=='Основной зал'
    assert post(admin,a,f'/api/pos/visits/{v}/close').status_code==200
    assert admin.get('/api/help-requests/active').json==[]
    with app.app_context():assert HelpRequest.query.one().resolved


def test_migration_from_foundation_keeps_orders_and_events():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261224_foundation')
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(10,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id) VALUES(10,'Old soup',250,10)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(10,'OLD','paid',true,CURRENT_TIMESTAMP,250)"))
        db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price,item_name) VALUES(10,10,10,1,250,'Old soup')"))
        db.session.execute(text("INSERT INTO order_events(id,order_id,event_type,detail,created_at) VALUES(10,10,'created','confirmed',CURRENT_TIMESTAMP)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        o=db.session.get(Order,10);assert o.visit_id is None and o.payment_status=='legacy_unverified' and o.items.first().display_name=='Old soup'
        assert OrderEvent.query.filter_by(order_id=10).count()==1
        assert DiningVisit.query.count()==0 and DiningRoom.query.count()==0


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_parallel_open_and_checkout_are_serialized():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');cookie=waiter.get_cookie('session').value
    def client():
        c=app.test_client();c.set_cookie('session',cookie);return c
    with ThreadPoolExecutor(max_workers=2) as pool:
        ids=list(pool.map(lambda _:open_table(client(),w,tables[0]),range(2)))
    assert ids[0]==ids[1];v=ids[0];key=str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(lambda _:staff_order(client(),w,v,key),range(2)))
    assert all(x.status_code==200 for x in r) and r[0].json['order_id']==r[1].json['order_id']
    with app.app_context():assert DiningVisit.query.count()==1 and Order.query.count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_parallel_close_and_new_order_cannot_both_win():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');cookie=waiter.get_cookie('session').value;v=open_table(waiter,w,tables[0])
    def client():
        c=app.test_client();c.set_cookie('session',cookie);return c
    with ThreadPoolExecutor(max_workers=2) as pool:
        order_f=pool.submit(lambda:staff_order(client(),w,v));close_f=pool.submit(lambda:post(client(),w,f'/api/pos/visits/{v}/close'))
        order,close=order_f.result(),close_f.result()
    assert sorted([order.status_code,close.status_code])==[200,409]
    with app.app_context():
        visit=db.session.get(DiningVisit,v)
        assert (visit.closed_at is not None and Order.query.count()==0) or (visit.closed_at is None and Order.query.count()==1)


def test_guest_rate_limit_does_not_block_safe_retry_or_pos():
    admin,a,_,tables=setup_hall();v=open_table(admin,a,tables[0]);guest=app.test_client();g=join(guest,issue(admin,a,v))
    key=str(uuid.uuid4());first=guest_order(guest,g,v,key);assert first.status_code==200
    for _ in range(7):assert guest_order(guest,g,v).status_code==200
    assert guest_order(guest,g,v).status_code==429
    assert guest_order(guest,g,v,key).json['order_id']==first.json['order_id']
    assert staff_order(admin,a,v).status_code==200
    with app.app_context():assert Order.query.count()==9


def test_staff_retry_key_never_rebinds_to_other_account_or_actor():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen')
    v1=open_table(waiter,w,tables[0]);v2=open_table(waiter,w,tables[1])
    key=str(uuid.uuid4());cart=[{'id':1,'quantity':2,'course_number':1}]
    first=staff_order(waiter,w,v1,key,cart=cart)
    assert first.status_code==200
    assert staff_order(waiter,w,v2,key,cart=cart).status_code==409
    assert staff_order(admin,a,v1,key,cart=cart).status_code==409
    assert staff_order(kitchen,k,v1,key,cart=cart).status_code==403
    assert staff_order(waiter,w,v1,key,cart=cart).json['order_id']==first.json['order_id']
    second=staff_order(waiter,w,v2,str(uuid.uuid4()),cart=[{'id':1,'quantity':1}])
    assert second.status_code==200
    with app.app_context():
        assert sorted((o.visit_id,o.total_price) for o in Order.query.all())==sorted([(v1,500),(v2,250)])
        assert OrderEvent.query.filter_by(event_type='created').count()==2
        assert Order.query.filter_by(paid=True).count()==0


def test_local_kiosk_modes_keep_staff_roles_qr_scope_and_csrf():
    admin,a,_,tables=setup_hall();v1=open_table(admin,a,tables[0]);v2=open_table(admin,a,tables[1]);q1=issue(admin,a,v1);q2=issue(admin,a,v2)
    guest=app.test_client();g=token(guest,'/kiosk/guest')
    page=guest.get('/kiosk/guest');assert page.headers['Cache-Control']=='no-store' and 'noindex' in page.headers['X-Robots-Tag']
    assert 'Гостевой терминал' in page.get_data(as_text=True) and guest.get('/api/pos/hall').status_code==401
    assert guest_order(guest,g).status_code==403
    assert guest.post('/api/table/join',json={'token':q1}).status_code==400
    assert post(guest,g,'/api/table/join',{'token':q2,'expected_visit_id':v1}).status_code==409
    assert guest_order(guest,g).status_code==403
    joined=post(guest,g,'/api/table/join',{'token':q1,'expected_visit_id':v1});assert joined.status_code==200 and joined.json['visit_id']==v1
    assert 'Ваш стол: Стол 1' in guest.get('/kiosk/guest').get_data(as_text=True)
    g=token(guest,'/kiosk/guest');key=str(uuid.uuid4());accepted=guest_order(guest,g,v1,key=key);assert accepted.status_code==200 and accepted.json['visit_id']==v1
    assert guest.post('/api/kiosk/guest/disconnect',json={}).status_code==400
    assert post(guest,g,'/api/kiosk/guest/disconnect',{},Origin='https://unrelated.invalid').status_code==403
    assert post(guest,g,'/api/kiosk/guest/disconnect').status_code==200
    assert guest_order(guest,g,v1).status_code==403
    other=app.test_client();other_token=join(other,q1);assert guest_order(other,other_token,v1).status_code==200
    with app.app_context():assert db.session.get(DiningVisit,v1).closed_at is None and Order.query.count()==2
    staff=app.test_client();t=token(staff,'/kiosk/pos')
    assert 'Вход сотрудника POS' in staff.get('/kiosk/pos').get_data(as_text=True)
    assert staff.post('/kiosk/pos',data={'username':'waiter','password':TEST_PASSWORD}).status_code==400
    denied=staff.post('/kiosk/pos',data={'username':'kitchen','password':TEST_PASSWORD,'csrf_token':t});assert denied.status_code==403
    assert staff.get('/api/pos/hall').status_code==401
    t=token(staff,'/kiosk/pos');logged=staff.post('/kiosk/pos',data={'username':'waiter','password':TEST_PASSWORD,'csrf_token':t});assert logged.status_code==302 and logged.location.endswith('/kiosk/pos')
    page=staff.get('/kiosk/pos');assert 'POS-терминал' in page.get_data(as_text=True) and page.headers['Cache-Control']=='no-store'
    assert 'roomForm' not in page.get_data(as_text=True) and staff.get('/api/pos/hall').status_code==200
    assert 'kiosk-pos' in staff.get('/pos').get_data(as_text=True)
    t=token(staff,'/kiosk/pos');assert staff.post('/kiosk/pos/logout').status_code==400
    # Logging out from a linked work screen must also return to the kiosk.
    logged_out=staff.post('/admin/logout',data={'csrf_token':t});assert logged_out.status_code==302 and logged_out.location.endswith('/kiosk/pos')
    assert staff.get('/api/pos/hall').status_code==401
