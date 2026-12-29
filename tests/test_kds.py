"""KDS, catalog and variant regressions on synthetic data only."""
import uuid
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, create, staff_post, uri, cash_payload
from test_pos import setup_hall, open_table, issue, join, guest_order, staff_order
from models import (db, MenuItem, KitchenStation, ModifierGroup, ModifierOption,
                    Order, OrderItem, OrderItemEvent, OrderEvent, OrderItemModifier, CatalogEvent)


def station(client, t, name):
    r=staff_post(client,t,'/api/kds/stations',{'name':name})
    assert r.status_code==200,r.json
    return r.json['station']['id']


def config(client,t,item_id=1):
    data={'groups':[
        {'name':'Основа','min_select':1,'max_select':1,'options':[
            {'name':'Рис','price_delta':0}, {'name':'Булгур','price_delta':50},
            {'name':'Недоступный','price_delta':10,'active':False}]},
        {'name':'Добавки','min_select':0,'max_select':2,'options':[
            {'name':'Сыр','price_delta':30}, {'name':'Зелень','price_delta':10}]}]}
    r=staff_post(client,t,f'/api/kds/menu/{item_id}/modifiers',data)
    assert r.status_code==200,r.json
    item=r.json['item']; g1,g2=item['modifier_groups']
    return [o['id'] for o in g1['options']+g2['options']]


def add_dish():
    with app.app_context():
        dish=MenuItem(name='Salad',price=150,category_id=1,is_available=True,estimated_time=5)
        db.session.add(dish);db.session.commit();return dish.id


def mod_line(id, qty, mods):
    return {'id':id,'quantity':qty,'modifier_ids':mods,'price':1}


def move(client,t,oid,iid,target):
    return staff_post(client,t,f'/api/order/{oid}/items/{iid}/status',{'status':target})


def test_catalog_roles_stations_stop_list_and_revision():
    guest=app.test_client();g=token(guest);admin,a=login('admin');manager,m=login('manager');kitchen,k=login('kitchen');waiter,w=login('waiter')
    assert guest.get('/api/kds/catalog').status_code==401
    assert guest.get('/kds/settings').status_code==302
    assert waiter.get('/api/kds/stations').status_code==403
    assert kitchen.get('/kds/settings').status_code==200
    assert kitchen.get('/api/kds/catalog').headers['Cache-Control']=='no-store'
    assert staff_post(kitchen,k,'/api/kds/stations',{'name':'Hot'}).status_code==403
    hot=station(manager,m,'Hot')
    assert staff_post(admin,a,'/api/kds/stations',{'name':' hot '}).status_code==409
    assert staff_post(admin,a,'/api/kds/stations',{'name':'bad\nname'}).status_code==400
    assign=f'/api/kds/menu/1/station'
    assert staff_post(kitchen,k,assign,{'station_id':hot}).status_code==403
    assert staff_post(admin,a,assign,{'station_id':True}).status_code==400
    assert staff_post(admin,a,assign,{'station_id':999}).status_code==409
    r=staff_post(admin,a,assign,{'station_id':hot,'catalog_revision':0});assert r.status_code==200
    rev=r.json['item']['catalog_revision']
    assert r.json['item']['station_name']=='Hot'
    assert staff_post(manager,m,f'/api/kds/stations/{hot}',{'name':'Hot','active':False}).status_code==409
    stop='/api/kds/menu/1/availability'
    assert staff_post(waiter,w,stop,{'is_available':False}).status_code==403
    assert kitchen.post(stop,json={'is_available':False}).status_code==400
    assert staff_post(kitchen,k,stop,{'is_available':0}).status_code==400
    assert staff_post(kitchen,k,stop,{'is_available':False,'catalog_revision':rev-1}).status_code==409
    r=staff_post(kitchen,k,stop,{'is_available':False,'catalog_revision':rev});assert r.status_code==200
    assert r.json['item']['published'] and r.json['item']['stop_listed'] and not r.json['item']['is_available']
    assert guest.get('/api/categories').json[0]['items']==[]
    assert create(guest,g).status_code==409
    assert staff_post(kitchen,k,'/api/kds/menu/2/availability',{'is_available':True}).status_code==409
    assert staff_post(kitchen,k,stop,{'is_available':True}).status_code==200
    assert create(guest,g).status_code==200
    assert staff_post(admin,a,assign,{'station_id':None}).status_code==200
    assert staff_post(admin,a,f'/api/kds/stations/{hot}',{'name':'Former hot','active':False}).status_code==200
    assert staff_post(admin,a,assign,{'station_id':hot}).status_code==409
    with app.app_context():
        line=OrderItem.query.one();assert line.station_id==hot and line.station_name=='Hot'
        assert CatalogEvent.query.filter_by(event_type='availability').count()==2
        assert CatalogEvent.query.filter_by(event_type='station').count()==2
        assert not db.session.get(MenuItem,2).is_available


def test_modifier_validation_and_history():
    admin,a=login('admin');kitchen,k=login('kitchen');guest=app.test_client();g=token(guest)
    rice,bulgur,inactive,cheese,greens=config(admin,a)
    other=add_dish();other_rice,*_=config(admin,a,other)
    endpoint='/api/kds/menu/1/modifiers'
    assert staff_post(kitchen,k,endpoint,{'groups':[]}).status_code==403
    invalid=[{'name':'A','min_select':1,'max_select':1,'options':[{'name':'X','price_delta':-1}]},
             {'name':'A','min_select':1,'max_select':1,'options':[{'name':'X','price_delta':True}]},
             {'name':'A','min_select':1,'max_select':1,'options':[{'name':'X','price_delta':0,'active':False}]},
             {'name':'A','min_select':2,'max_select':1,'options':[{'name':'X','price_delta':0}]}]
    for group in invalid:
        assert staff_post(admin,a,endpoint,{'groups':[group]}).status_code==400
    for opts,status in [([],409),([rice,bulgur],409),([inactive],409),([other_rice],409),([rice,99999],409),([rice,rice],400),([True],400),('bad',400)]:
        assert create(guest,g,cart=[mod_line(1,1,opts)]).status_code==status
    assert create(guest,g,cart=[mod_line(1,80,[rice]),mod_line(1,21,[bulgur])]).status_code==400
    with app.app_context():assert Order.query.count()==0
    cart=[mod_line(1,2,[cheese,bulgur]),mod_line(1,1,[bulgur,cheese]),mod_line(1,1,[rice,greens])]
    assert create(guest,g,cart=[{**mod_line(1,1,[bulgur]),'expected_unit_price':250}]).status_code==409
    assert create(guest,g,cart=[{**mod_line(1,1,[bulgur]),'expected_unit_price':True}]).status_code==400
    key=str(uuid.uuid4());first=create(guest,g,cart=cart,key=key)
    assert first.status_code==200 and first.json['total_price']==3*330+260
    replay=create(guest,g,cart=[mod_line(1,1,[greens,rice]),mod_line(1,3,[bulgur,cheese])],key=key)
    assert replay.status_code==200 and replay.json['replayed']
    assert create(guest,g,cart=[mod_line(1,3,[rice])],key=key).status_code==409
    oid=first.json['order_id']
    with app.app_context():
        order=db.session.get(Order,oid);lines=order.items.all();assert len(lines)==2
        assert sorted((i.price,i.quantity,i.base_price) for i in lines)==[(260,1,250),(330,3,250)]
        assert OrderItemModifier.query.count()==4
        assert all(i.status=='confirmed' and i.started_at is None for i in lines)
    new_ids=config(admin,a)
    assert not set(new_ids)&{rice,bulgur,inactive,cheese,greens}
    assert create(guest,g,cart=cart).status_code==409
    assert create(guest,g,cart=cart,key=key).json['replayed']
    assert create(guest,g,cart=[{**mod_line(1,1,[new_ids[0]]),'expected_unit_price':250}]).status_code==200
    with app.app_context():
        dish=db.session.get(MenuItem,1);dish.price=900;dish.name='New name';db.session.commit()
        lines=db.session.get(Order,oid).items.all()
        assert all(i.display_name=='Soup' for i in lines)
        assert sorted(i.price for i in lines)==[260,330]
        assert {m.name for i in lines for m in i.modifiers}=={'Рис','Булгур','Сыр','Зелень'}
    assert 'Булгур' in admin.get('/admin/orders/export/csv').get_data(as_text=True)


def test_partial_ready_serve_and_visit_close():
    admin,a,_,tables=setup_hall();salad=add_dish();guest=app.test_client();kitchen,k=login('kitchen');waiter,w=login('waiter');cashier,c=login('cashier')
    hot=station(admin,a,'Горячий');cold=station(admin,a,'Холодный')
    for ident,sid in [(1,hot),(salad,cold)]:assert staff_post(admin,a,f'/api/kds/menu/{ident}/station',{'station_id':sid}).status_code==200
    rice,*_=config(admin,a)
    visit=open_table(admin,a,tables[0]);g=join(guest,issue(admin,a,visit))
    r=guest_order(guest,g,visit,cart=[mod_line(1,1,[rice]),mod_line(salad,2,[])])
    assert r.status_code==200,r.json
    oid=r.json['order_id'];row=kitchen.get('/api/orders/active').json[0]
    i1,i2=[next(i['id'] for i in row['items'] if i['menu_item_id']==ident) for ident in (1,salad)]
    staff=staff_order(waiter,w,visit,cart=[mod_line(1,2,[rice])]);assert staff.status_code==200
    oid2=staff.json['order_id'];iid2=next(o['items'][0]['id'] for o in kitchen.get('/api/orders/active').json if o['id']==oid2)
    assert move(kitchen,k,oid,iid2,'cooking').status_code==404
    assert move(waiter,w,oid,i1,'cooking').status_code==403
    assert move(kitchen,k,oid,i1,'ready').status_code==409
    assert move(kitchen,k,oid,i1,'cooking').json['status']=='cooking'
    assert move(kitchen,k,oid,i1,'cooking').status_code==200
    first_ready=move(kitchen,k,oid,i1,'ready');assert first_ready.json['status']=='cooking'
    assert staff_post(waiter,w,f'/api/order/{oid}/status',{'status':'completed'}).status_code==409
    assert move(kitchen,k,oid,i1,'completed').status_code==403
    assert staff_post(cashier,c,f'/api/order/{oid}/pay',cash_payload(oid)).status_code==200
    assert move(waiter,w,oid,i1,'completed').json['status']=='cooking'
    assert staff_post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==409
    assert move(kitchen,k,oid,i2,'cooking').status_code==200
    assert move(kitchen,k,oid,i2,'ready').json['status']=='ready'
    final=move(waiter,w,oid,i2,'completed');assert final.json['status']=='completed';assert final.json['payment_status']=='recorded'
    assert move(waiter,w,oid,i2,'completed').status_code==200
    assert move(kitchen,k,oid,i2,'cooking').status_code==409
    assert staff_post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==409
    for target,client,t in [('cooking',kitchen,k),('ready',kitchen,k),('completed',waiter,w)]:
        assert move(client,t,oid2,iid2,target).status_code==200
    assert staff_post(cashier,c,f'/api/order/{oid2}/pay',cash_payload(oid2)).status_code==200
    assert staff_post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==200
    for line in final.json['items']:
        assert line['station_name'] in ('Горячий','Холодный')
        assert all(datetime.fromisoformat(line[x]).utcoffset().total_seconds()==0 for x in ('started_at','ready_at','served_at'))
    with app.app_context():
        assert OrderItemEvent.query.filter(OrderItemEvent.order_item_id.in_([i1,i2])).count()==6
        assert OrderEvent.query.filter_by(order_id=oid,event_type='fulfillment').count()==3
        assert OrderEvent.query.filter_by(order_id=oid,event_type='payment_recorded').count()==1


def test_migration_from_pos_preserves_item_states_without_invented_times():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_pos_visits')
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(10,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id,is_available) VALUES(10,'Old soup',250,10,true)"))
        for ident,status in enumerate(('paid','confirmed','cooking','ready','completed'),10):
            db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(:i,:n,:s,false,CURRENT_TIMESTAMP,250)"),{'i':ident,'n':f'OLD{ident}','s':status})
            db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price,item_name) VALUES(:i,:i,10,1,250,'Old soup')"),{'i':ident})
        db.session.commit();upgrade(directory=str(root/'migrations'))
        assert [x.status for x in OrderItem.query.order_by(OrderItem.id)]==['confirmed','confirmed','cooking','ready','completed']
        for item in OrderItem.query:
            assert item.base_price==250 and item.station_id is None and item.started_at is None and item.ready_at is None and item.served_at is None
        assert OrderItemEvent.query.count()==0 and KitchenStation.query.count()==0
        assert db.session.get(MenuItem,10).available_for_order


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_line_updates_and_duplicate_transition_are_serialized():
    salad=add_dish();guest=app.test_client();g=token(guest)
    oid=create(guest,g,cart=[mod_line(1,1,[]),mod_line(salad,1,[])]).json['order_id']
    kitchen,k=login('kitchen');waiter,w=login('waiter');a=kitchen.get_cookie('session').value;b=waiter.get_cookie('session').value
    i1,i2=[i['id'] for i in kitchen.get('/api/orders/active').json[0]['items']]
    def run(iid,target,cookie,csrf):
        cl=app.test_client();cl.set_cookie('session',cookie);return move(cl,csrf,oid,iid,target)
    for target,cookie,csrf,expected in [('cooking',a,k,'cooking'),('ready',a,k,'ready'),('completed',b,w,'completed')]:
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda i:run(i,target,cookie,csrf),[i1,i2,i1]))
        assert all(r.status_code==200 for r in results),[r.json for r in results]
        with app.app_context():
            order=db.session.get(Order,oid);assert order.fulfillment_status==expected
            assert all(i.status==target for i in order.items)
            assert OrderItemEvent.query.filter_by(status=target).count()==2
    with app.app_context():assert OrderEvent.query.filter_by(order_id=oid,event_type='fulfillment').count()==3


def test_legacy_digest_and_quote_preserve_replay():
    guest=app.test_client();g=token(guest);key=str(uuid.uuid4())
    first=create(guest,g,key=key);assert first.status_code==200
    oid=first.json['order_id']
    expected=hashlib.sha256(json.dumps({'cart':[(1,2)],'customer_name':'Гость','serve_time':'now','is_main_order':True},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    with app.app_context():
        assert db.session.get(Order,oid).request_digest==expected
        db.session.get(MenuItem,1).price=400;db.session.commit()
    cart=[{**mod_line(1,2,[]),'expected_unit_price':250}]
    retry=create(guest,g,cart=cart,key=key);assert retry.json['replayed'] and retry.json['total_price']==500
    assert create(guest,g,cart=cart).status_code==409
    assert create(guest,g,cart=[{**mod_line(1,2,[]),'expected_unit_price':400}]).json['total_price']==800


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_stop_list_and_checkout_are_serialized():
    admin,a=login('admin');guest=app.test_client();g=token(guest);cookie=guest.get_cookie('session').value
    def buy():
        client=app.test_client();client.set_cookie('session',cookie)
        return create(client,g)
    def stop():
        return staff_post(admin,a,'/api/kds/menu/1/availability',{'is_available':False})
    with ThreadPoolExecutor(max_workers=2) as pool:
        checkout=pool.submit(buy);change=pool.submit(stop)
        result=checkout.result();stopped=change.result()
    assert stopped.status_code==200
    assert result.status_code in (200,409),result.json
    assert create(guest,g).status_code==409
    with app.app_context():
        assert Order.query.count()==(1 if result.status_code==200 else 0)
        assert db.session.get(MenuItem,1).stop_listed


def test_exact_fulfillment_snapshot_after_response_loss_and_completed_order():
    guest=app.test_client();g=token(guest)
    kitchen,k=login('kitchen');waiter,w=login('waiter')
    admin,a=login('admin');manager,m=login('manager')
    cashier,c=login('cashier');warehouse,h=login('warehouse')
    oid=create(guest,g,cart=[{'id':1,'quantity':1}]).json['order_id']
    other=create(guest,g,cart=[{'id':1,'quantity':1}]).json['order_id']
    with app.app_context():
        item=db.session.get(Order,oid).items.one()
        iid=item.id;other_id=db.session.get(Order,other).items.one().id
    base=f'/api/kds/orders/{oid}'
    endpoint=f'{base}/items/{iid}/status'
    for denied,expected in [(guest,401),(cashier,403),(warehouse,403)]:
        assert denied.get(endpoint).status_code==expected
        assert denied.get(base+'/status').status_code==expected
    for permitted in (kitchen,waiter,admin,manager):
        result=permitted.get(endpoint)
        assert result.status_code==200 and result.headers['Cache-Control']=='no-store'
        assert result.json==dict(order_id=oid,item_id=iid,status='confirmed')
        assert permitted.get(base+'/status').json==dict(order_id=oid,item_id=None,status='confirmed')
    assert waiter.get(f'{base}/items/{other_id}/status').status_code==404
    assert waiter.get('/api/kds/orders/0/status').status_code==404
    # Successful write whose reply was lost. Status check is read-only and
    # does not relax role restrictions or cause another stock/event write.
    assert move(kitchen,k,oid,iid,'cooking').status_code==200
    assert move(waiter,w,oid,iid,'cooking').status_code==403
    with app.app_context():
        revision=db.session.get(Order,oid).fulfillment_revision
        event_count=OrderItemEvent.query.count()
    assert waiter.get(endpoint).json['status']=='cooking'
    assert waiter.get(endpoint).json['status']=='cooking'
    with app.app_context():
        assert db.session.get(Order,oid).fulfillment_revision==revision
        assert OrderItemEvent.query.count()==event_count
    assert move(kitchen,k,oid,iid,'cooking').status_code==200
    assert move(kitchen,k,oid,iid,'ready').status_code==200
    assert move(waiter,w,oid,iid,'completed').status_code==200
    assert oid not in {row['id'] for row in waiter.get('/api/orders/active').json}
    assert waiter.get(endpoint).json==dict(order_id=oid,item_id=iid,status='completed')
    assert waiter.get(base+'/status').json==dict(order_id=oid,item_id=None,status='completed')
    assert move(waiter,w,oid,iid,'completed').status_code==200
    with app.app_context():
        assert OrderItemEvent.query.filter_by(order_item_id=iid).count()==3
        assert OrderEvent.query.filter_by(order_id=oid,event_type='fulfillment').count()==3
