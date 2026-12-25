"""Synthetic bill operations, authorization, idempotency and concurrency."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, staff_post, uri
from test_pos import setup_hall, open_table, issue, join, guest_order, staff_order, post
from test_kds import config, add_dish, mod_line, move
from models import (db, BillOperation, DiningVisit, DiningTable, HelpRequest, Order,
                    OrderEvent, OrderItem, OrderItemEvent, OrderItemModifier)


def op(client,t,visit,kind,order=None,data=None,key=None):
    path=f'/api/pos/visits/{visit}'+(f'/orders/{order}' if order is not None else '')+'/'+kind
    return post(client,t,path,{'reason':'Тестовая причина',**(data or {})},**{'Idempotency-Key':key or str(uuid.uuid4())})


def detail(client,visit):
    r=client.get(f'/api/pos/visits/{visit}');assert r.status_code==200
    return r.json


def order_row(client,visit,oid):return next(o for o in detail(client,visit)['orders'] if o['id']==oid)


def pay(client,t,oid,total,rev):
    return staff_post(client,t,f'/api/order/{oid}/pay',{'method':'manual_cash','expected_total':total,'expected_financial_revision':rev,'cash_shift_id':1})


def finish(client,t,oid):
    for status in ('cooking','ready','completed'):
        assert staff_post(client,t,f'/api/order/{oid}/status',{'status':status}).status_code==200


def test_transfer_rebinds_qr_and_help_and_preserves_receipt():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen')
    visit=open_table(admin,a,tables[0]);guest=app.test_client();bearer=issue(admin,a,visit);g=join(guest,bearer)
    key=str(uuid.uuid4());accepted=guest_order(guest,g,visit,key=key);assert accepted.status_code==200
    assert post(guest,g,'/api/help-request',{},**{'X-Visit-ID':str(visit)}).status_code==200
    transfer={'expected_table_id':tables[0],'target_table_id':tables[1]}
    assert op(kitchen,k,visit,'transfer',data=transfer).status_code==403
    assert op(guest,g,visit,'transfer',data=transfer).status_code==401
    assert op(waiter,w,visit,'transfer',data={**transfer,'reason':'  '}).status_code==400
    assert op(waiter,w,visit,'transfer',data={**transfer,'target_table_id':tables[0]}).status_code==409
    assert op(waiter,w,visit,'transfer',data={**transfer,'expected_table_id':tables[1]}).status_code==409
    # Occupied destination cannot absorb/overwrite an independent bill.
    occupied=open_table(admin,a,tables[1]);assert op(waiter,w,visit,'transfer',data=transfer).status_code==409
    assert post(admin,a,f'/api/pos/visits/{occupied}/close').status_code==200
    receipt=str(uuid.uuid4());r=op(waiter,w,visit,'transfer',data=transfer,key=receipt)
    assert r.status_code==200 and r.json['table_id']==tables[1] and not r.json['replayed']
    assert op(waiter,w,visit,'transfer',data=transfer,key=receipt).json['replayed']
    assert op(admin,a,visit,'transfer',data=transfer,key=receipt).status_code==409
    assert op(waiter,w,visit,'transfer',data={**transfer,'reason':'other'},key=receipt).status_code==409
    assert guest_order(guest,g,visit,key=key).status_code==403
    join(app.test_client(),bearer,expect=403)
    assert guest_order(guest,g,visit).status_code==403
    new=issue(admin,a,visit);g=join(guest,new)
    assert guest_order(guest,g,visit,key=key).json['replayed']
    hall=admin.get('/api/pos/hall').json['rooms'][0]['tables']
    assert hall[0]['visit'] is None and hall[1]['visit']['id']==visit
    result=detail(admin,visit);assert result['visit']['table_label']=='Стол 2' and result['orders'][0]['table_label']=='Стол 2'
    assert result['visit']['total']==500 and len(result['orders'])==1
    audit=result['operations'];assert len(audit)==1 and audit[0]['actor']=='waiter' and audit[0]['type']=='transfer'
    assert audit[0]['detail']['from_table']=='Стол 1' and audit[0]['detail']['to_table']=='Стол 2'
    assert 'token' not in str(audit)
    assert waiter.get('/api/pos/operations').status_code==403
    assert guest.get('/api/pos/operations').status_code==401
    assert admin.get('/api/pos/operations?before_id=bad').status_code==400
    assert admin.get('/api/pos/operations').json['operations'][0]['visit_id']==visit
    with app.app_context():
        assert Order.query.count()==1 and DiningVisit.query.count()==2 and BillOperation.query.count()==1
        assert HelpRequest.query.one().table_number=='Стол 2'


def test_split_preserves_modifiers_status_quantities_and_original_receipt():
    admin,a,_,tables=setup_hall();waiter,w=login('waiter');cashier,c=login('cashier');kitchen,k=login('kitchen')
    visit=open_table(admin,a,tables[0]);salad=add_dish();rice,bulgur,_,cheese,_=config(admin,a)
    guest=app.test_client();g=join(guest,issue(admin,a,visit));key=str(uuid.uuid4())
    cart=[mod_line(1,3,[bulgur,cheese]),mod_line(salad,2,[])]
    orig=guest_order(guest,g,visit,key=key,cart=cart);oid=orig.json['order_id'];assert orig.json['total_price']==1290
    row=order_row(admin,visit,oid);soup=next(i for i in row['items'] if i['menu_item_id']==1);salad_line=next(i for i in row['items'] if i['menu_item_id']==salad)
    assert move(kitchen,k,oid,soup['id'],'cooking').status_code==200
    assert move(kitchen,k,oid,soup['id'],'ready').status_code==200
    selection=[{'item_id':soup['id'],'quantity':1},{'item_id':salad_line['id'],'quantity':2}]
    body={'lines':selection,'financial_revision':0}
    assert op(kitchen,k,visit,'split',oid,body).status_code==403
    assert op(waiter,w,visit,'split',oid,{'lines':[{'item_id':soup['id'],'quantity':3},{'item_id':salad_line['id'],'quantity':2}],'financial_revision':0}).status_code==409
    assert op(waiter,w,visit,'split',oid,{'lines':[{'item_id':soup['id'],'quantity':4}],'financial_revision':0}).status_code==409
    assert op(waiter,w,visit,'split',oid,{'lines':[selection[0],selection[0]],'financial_revision':0}).status_code==400
    receipt=str(uuid.uuid4());r=op(waiter,w,visit,'split',oid,body,receipt);assert r.status_code==200,r.json
    child=r.json['new_order_id'];assert op(waiter,w,visit,'split',oid,body,receipt).json['replayed']
    parent=order_row(admin,visit,oid);part=order_row(admin,visit,child)
    assert parent['total_price']==660 and part['total_price']==630 and parent['status']=='ready' and part['status']=='cooking'
    assert parent['financial_revision']==1 and part['financial_revision']==1 and part['split_from_order_id']==oid
    assert parent['original_total_price']==1290 and part['original_total_price']==630
    assert parent['items'][0]['id']==soup['id'] and parent['items'][0]['quantity']==2
    cloned=next(i for i in part['items'] if i['menu_item_id']==1);moved=next(i for i in part['items'] if i['menu_item_id']==salad)
    assert cloned['split_from_item_id']==soup['id'] and cloned['status']=='ready' and cloned['modifiers']==parent['items'][0]['modifiers']
    assert cloned['started_at']==parent['items'][0]['started_at'] and cloned['ready_at']==parent['items'][0]['ready_at']
    assert moved['id']==salad_line['id'] and moved['quantity']==2
    assert guest_order(guest,g,visit,key=key,cart=cart).json['total_price']==1290
    assert move(kitchen,k,oid,moved['id'],'cooking').status_code==404
    assert op(waiter,w,visit,'split',oid,body).status_code==409 # stale version
    assert staff_post(cashier,c,f'/api/order/{oid}/pay',{'method':'manual_cash'}).status_code==409
    assert pay(cashier,c,oid,1290,0).status_code==409
    assert pay(cashier,c,oid,660,1).status_code==200
    assert op(admin,a,visit,'discount',oid,{'mode':'fixed','value':1,'financial_revision':1}).status_code==409
    assert move(waiter,w,oid,soup['id'],'completed').status_code==200
    assert move(waiter,w,child,cloned['id'],'completed').status_code==200
    assert move(kitchen,k,child,moved['id'],'cooking').status_code==200
    assert move(kitchen,k,child,moved['id'],'ready').status_code==200
    assert move(waiter,w,child,moved['id'],'completed').status_code==200
    assert post(admin,a,f'/api/pos/visits/{visit}/close').status_code==409
    assert pay(cashier,c,child,630,1).status_code==200
    assert post(admin,a,f'/api/pos/visits/{visit}/close').status_code==200
    assert op(waiter,w,visit,'split',oid,body,receipt).json['replayed']
    assert admin.get('/api/sales/data').json['total_revenue']==1290
    with app.app_context():
        assert Order.query.count()==2 and BillOperation.query.count()==1
        assert OrderItemEvent.query.filter_by(order_item_id=soup['id'],status='ready').count()==1
        assert OrderItemEvent.query.filter_by(order_item_id=cloned['id'],status='ready').count()==0
        assert OrderItemModifier.query.count()==4
        assert sum(o.total_price for o in Order.query)==1290


def test_cancel_discount_and_payments_are_controlled_and_audited():
    admin,a,_,tables=setup_hall();manager,m=login('manager');waiter,w=login('waiter');cashier,c=login('cashier');kitchen,k=login('kitchen')
    visit=open_table(admin,a,tables[0]);salad=add_dish();order=staff_order(waiter,w,visit,cart=[mod_line(1,2,[]),mod_line(salad,1,[])])
    oid=order.json['order_id'];row=order_row(admin,visit,oid);i1,i2=[next(i['id'] for i in row['items'] if i['menu_item_id']==dish) for dish in (1,salad)]
    d={'mode':'percent','value':10,'financial_revision':0};cancel={'item_id':i2,'financial_revision':0}
    assert op(waiter,w,visit,'discount',oid,d).status_code==403
    assert op(cashier,c,visit,'cancel',oid,cancel).status_code==403
    assert op(manager,m,visit,'discount',oid,{**d,'value':True}).status_code==400
    assert op(manager,m,visit,'discount',oid,{**d,'value':101}).status_code==400
    assert op(manager,m,visit,'discount',oid,{**d,'mode':'fixed','value':651}).status_code==409
    assert op(manager,m,visit,'discount',oid,{**d,'reason':'x\ny'}).status_code==400
    r=op(manager,m,visit,'discount',oid,d);assert r.status_code==200
    row=order_row(admin,visit,oid);assert (row['subtotal_price'],row['discount_amount'],row['total_price'],row['financial_revision'])==(650,65,585,1)
    assert op(admin,a,visit,'cancel',oid,{**cancel,'financial_revision':1}).status_code==409
    assert op(waiter,w,visit,'split',oid,{'lines':[{'item_id':i1,'quantity':1}],'financial_revision':1}).status_code==409
    assert pay(cashier,c,oid,650,0).status_code==409
    assert pay(cashier,c,oid,585,0).status_code==409
    assert op(manager,m,visit,'discount',oid,{'mode':'fixed','value':0,'financial_revision':1}).status_code==200
    assert move(kitchen,k,oid,i2,'cooking').status_code==200
    assert op(manager,m,visit,'cancel',oid,{**cancel,'financial_revision':2,'expected_status':'confirmed'}).status_code==409
    receipt=str(uuid.uuid4());body={**cancel,'financial_revision':2,'expected_status':'cooking'};r=op(manager,m,visit,'cancel',oid,body,receipt);assert r.status_code==200,r.json
    assert op(manager,m,visit,'cancel',oid,body,receipt).json['replayed']
    row=order_row(admin,visit,oid);assert row['total_price']==500 and row['financial_revision']==3 and row['status']=='confirmed'
    cancelled=next(i for i in row['items'] if i['id']==i2);assert cancelled['status']=='cancelled' and cancelled['cancel_reason']=='Тестовая причина' and cancelled['started_at'] and cancelled['cancelled_at']
    assert move(kitchen,k,oid,i2,'ready').status_code==409
    notices=kitchen.get('/api/kds/cancellations').json['cancellations'];assert len(notices)==1
    assert notices[0]['name']=='Salad' and notices[0]['previous_status']=='cooking' and notices[0]['table']=='Стол 1'
    assert 'old_total' not in notices[0] and 'new_total' not in notices[0]
    assert waiter.get('/api/kds/cancellations').status_code==403
    assert app.test_client().get('/api/kds/cancellations').status_code==401
    assert op(manager,m,visit,'cancel',oid,{**body,'financial_revision':3}).status_code==409
    assert op(manager,m,visit,'discount',oid,{'mode':'fixed','value':50,'financial_revision':3}).status_code==200
    finish(admin,a,oid) # whole-order legacy API ignores canceled lines
    assert op(manager,m,visit,'cancel',oid,{'item_id':i1,'financial_revision':4}).status_code==409
    assert pay(cashier,c,oid,450,4).status_code==200
    assert op(manager,m,visit,'discount',oid,{'mode':'fixed','value':0,'financial_revision':4}).status_code==409
    assert pay(cashier,c,oid,450,4).status_code==200
    assert post(admin,a,f'/api/pos/visits/{visit}/close').status_code==200
    report=admin.get('/api/sales/data').json;assert report['total_revenue']==450 and report['top_items']==[['Soup',2]]
    csv=admin.get('/admin/orders/export/csv').get_data(as_text=True);assert 'ОТМЕНЕНО' in csv and 'Скидка' in csv
    hist=admin.get('/api/pos/operations').json;assert len(hist['operations'])==4 and hist['next_before_id'] is None
    assert len(admin.get('/api/pos/operations?before_id='+str(hist['operations'][0]['id'])).json['operations'])==3
    assert kitchen.get('/api/kds/cancellations').json['cancellations'][0]['name']=='Salad'
    with app.app_context():
        assert BillOperation.query.count()==4 and OrderItemEvent.query.filter_by(status='cancelled').count()==1
        assert OrderEvent.query.filter_by(order_id=oid,event_type='payment_recorded').count()==1


def test_fully_cancelled_or_free_order_can_close_without_fake_cash():
    admin,a,_,tables=setup_hall();visit=open_table(admin,a,tables[0]);r=staff_order(admin,a,visit);oid=r.json['order_id']
    iid=order_row(admin,visit,oid)['items'][0]['id']
    assert op(admin,a,visit,'cancel',oid,{'item_id':iid,'financial_revision':0}).status_code==200
    row=order_row(admin,visit,oid);assert row['status']=='cancelled' and row['total_price']==0 and row['payment_status']=='unpaid'
    assert admin.get('/api/orders/active').json==[]
    assert pay(admin,a,oid,0,1).status_code==409
    assert post(admin,a,f'/api/pos/visits/{visit}/close').status_code==200
    v2=open_table(admin,a,tables[0]);oid2=staff_order(admin,a,v2).json['order_id']
    assert op(admin,a,v2,'discount',oid2,{'mode':'percent','value':100,'financial_revision':0}).status_code==200
    assert post(admin,a,f'/api/pos/visits/{v2}/close').status_code==409
    finish(admin,a,oid2)
    assert pay(admin,a,oid2,0,1).status_code==409
    assert post(admin,a,f'/api/pos/visits/{v2}/close').status_code==200
    assert admin.get('/api/sales/data').json['paid_orders']==0


def test_migration_from_kds_keeps_order_and_item_history():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_kds')
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(10,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id,is_available) VALUES(10,'Old soup',250,10,true)"))
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(10,'fixture','synthetic','kitchen',true,1)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(10,'OLD','ready',false,CURRENT_TIMESTAMP,290)"))
        db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price,base_price,item_name,status,started_at,ready_at) VALUES(10,10,10,1,290,250,'Old soup','ready',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
        db.session.execute(text("INSERT INTO modifier_groups(id,menu_item_id,name,min_select,max_select,active) VALUES(10,10,'Sauce',0,1,true)"))
        db.session.execute(text("INSERT INTO modifier_options(id,group_id,name,price_delta,active) VALUES(10,10,'Red',40,true)"))
        db.session.execute(text("INSERT INTO order_item_modifiers(id,order_item_id,option_id,group_name,name,price_delta) VALUES(10,10,10,'Sauce','Red',40)"))
        db.session.execute(text("INSERT INTO order_item_events(id,order_item_id,actor_id,status,created_at) VALUES(10,10,10,'ready',CURRENT_TIMESTAMP)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        order=db.session.get(Order,10);line=order.items.one()
        assert order.total_price==order.original_total_price==290 and order.financial_revision==0 and order.discount_amount==0
        assert line.status=='ready' and line.modifiers[0].name=='Red' and line.ready_at and line.cancelled_at is None
        assert OrderItemEvent.query.count()==1 and BillOperation.query.count()==0


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_discount_and_cash_never_record_stale_amount():
    admin,a,_,tables=setup_hall();visit=open_table(admin,a,tables[0]);oid=staff_order(admin,a,visit).json['order_id'];cashier,c=login('cashier')
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(op,admin,a,visit,'discount',oid,{'mode':'fixed','value':50,'financial_revision':0})
        two=pool.submit(pay,cashier,c,oid,250,0)
        changed,paid=one.result(),two.result()
    assert sorted([changed.status_code,paid.status_code])==[200,409]
    with app.app_context():
        order=db.session.get(Order,oid)
        if paid.status_code==200:
            assert order.total_price==250 and order.payment_status=='recorded' and BillOperation.query.count()==0
        else:
            assert order.total_price==200 and order.payment_status=='unpaid' and BillOperation.query.count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_split_retries_create_one_child():
    admin,a,_,tables=setup_hall();visit=open_table(admin,a,tables[0]);oid=staff_order(admin,a,visit,cart=[mod_line(1,2,[])]).json['order_id']
    iid=order_row(admin,visit,oid)['items'][0]['id'];key=str(uuid.uuid4());cookie=admin.get_cookie('session').value
    def send():
        client=app.test_client();client.set_cookie('session',cookie)
        return op(client,a,visit,'split',oid,{'lines':[{'item_id':iid,'quantity':1}],'financial_revision':0},key)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:send(),range(2)))
    assert all(r.status_code==200 for r in results),[r.json for r in results]
    assert len({r.json['new_order_id'] for r in results})==1 and sum(r.json['replayed'] for r in results)==1
    with app.app_context():assert Order.query.count()==2 and BillOperation.query.count()==1 and sum(o.total_price for o in Order.query)==500


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_two_transfers_cannot_occupy_same_table():
    admin,a,room,tables=setup_hall();third=post(admin,a,'/api/pos/tables',{'room_id':room,'label':'Other','seats':4,'x':3,'y':1,'active':True}).json['id']
    visits=[open_table(admin,a,t) for t in tables];cookie=admin.get_cookie('session').value
    def send(i):
        client=app.test_client();client.set_cookie('session',cookie)
        return op(client,a,visits[i],'transfer',data={'target_table_id':third,'expected_table_id':tables[i]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,range(2)))
    assert sorted(r.status_code for r in results)==[200,409]
    with app.app_context():
        assert DiningVisit.query.filter_by(table_id=third,closed_at=None).count()==1
        assert DiningVisit.query.filter_by(closed_at=None).count()==2 and BillOperation.query.count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_transfer_serializes_with_old_qr_checkout():
    admin,a,_,tables=setup_hall();visit=open_table(admin,a,tables[0]);guest=app.test_client();g=join(guest,issue(admin,a,visit));cookie=guest.get_cookie('session').value
    def buy():
        client=app.test_client();client.set_cookie('session',cookie)
        return guest_order(client,g,visit)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(buy);two=pool.submit(op,admin,a,visit,'transfer',data={'target_table_id':tables[1],'expected_table_id':tables[0]})
        purchased,transferred=one.result(),two.result()
    assert transferred.status_code==200
    assert purchased.status_code in (200,403),purchased.json
    assert guest_order(guest,g,visit).status_code==403
    with app.app_context():
        assert Order.query.count()==(1 if purchased.status_code==200 else 0)
        assert db.session.get(DiningVisit,visit).table_id==tables[1]
        assert BillOperation.query.count()==1
