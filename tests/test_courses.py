"""Synthetic ordered service and existing fulfillment/financial invariants."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text
from flask_migrate import upgrade
from test_foundation import app, database, login, token, uri, ROOT, cash_payload
from test_pos import setup_hall, open_table, staff_order, guest_order, issue, join, post
from test_kds import move, add_dish
from test_bills import op, order_row
from test_recipes import recipe
from test_stock import setup as stock_setup, receive, line, balance
from models import db, Order, OrderItem, OrderEvent, OrderItemEvent
from recipe_models import RecipeConsumption
from stock_models import StockDocument


def fire(client,t,visit,oid,course):
    return post(client,t,f'/api/pos/visits/{visit}/orders/{oid}/courses/{course}/release',{})


def item(client,visit,oid,course):
    return next(i for i in order_row(client,visit,oid)['items'] if i['course_number']==course)


def serve(kitchen,k,waiter,w,oid,iid):
    assert move(kitchen,k,oid,iid,'cooking').status_code==200
    assert move(kitchen,k,oid,iid,'ready').status_code==200
    assert move(waiter,w,oid,iid,'completed').status_code==200


def test_staged_order_preparation_stock_and_payment_are_separate():
    admin,a,warehouse,wh,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup()
    r=post(admin,a,'/api/pos/rooms',{'name':'Course Hall'});rid=r.json['id']
    r=post(admin,a,'/api/pos/tables',{'room_id':rid,'label':'Course Table','seats':4,'x':1,'y':1,'active':True});tid=r.json['id']
    kitchen,k=login('kitchen');waiter,w=login('waiter');cashier,c=login('cashier')
    recipe(manager,m,main,flour,'200','180');receive(warehouse,wh,main,supplier,[line(flour,'5')]);visit=open_table(waiter,w,tid)
    cart=[{'id':1,'quantity':1,'course_number':1},{'id':1,'quantity':2,'course_number':2},{'id':1,'quantity':1,'course_number':3}]
    key=str(uuid.uuid4());res=staff_order(waiter,w,visit,key=key,cart=cart);assert res.status_code==200,res.json
    oid=res.json['order_id'];assert res.json['total_price']==1000
    assert staff_order(waiter,w,visit,key=key,cart=list(reversed(cart))).json['replayed']
    assert staff_order(waiter,w,visit,key=key,cart=[{**x,'course_number':1} for x in cart]).status_code==409
    row=order_row(waiter,visit,oid);assert row['next_course']==2 and not row['can_release_course'] and row['next_course_portions']==2
    first,second,third=[item(waiter,visit,oid,c) for c in (1,2,3)]
    assert not first['course_held'] and second['course_held'] and third['course_held']
    assert fire(kitchen,k,visit,oid,2).status_code==403
    assert fire(waiter,w,visit,oid,3).status_code==409
    assert fire(waiter,w,visit,oid,2).status_code==409
    assert move(kitchen,k,oid,second['id'],'cooking').status_code==409
    assert post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==409
    assert balance(admin,main,flour)['quantity']=='5'
    with app.app_context():assert RecipeConsumption.query.count()==0 and OrderItemEvent.query.count()==0
    serve(kitchen,k,waiter,w,oid,first['id']);assert balance(admin,main,flour)['quantity']=='4.8'
    assert order_row(waiter,visit,oid)['can_release_course']
    released=fire(waiter,w,visit,oid,2);assert released.status_code==200 and released.json['portions']==2
    saved=item(waiter,visit,oid,2)['course_released_at'];assert saved and not item(waiter,visit,oid,2)['course_held']
    assert fire(waiter,w,visit,oid,2).json['replayed']
    assert item(waiter,visit,oid,2)['course_released_at']==saved
    assert balance(admin,main,flour)['quantity']=='4.8' # release does not consume stock
    assert fire(waiter,w,visit,oid,3).status_code==409
    assert post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==409
    assert move(kitchen,k,oid,second['id'],'cooking').status_code==200
    assert move(kitchen,k,oid,second['id'],'cooking').status_code==200
    assert balance(admin,main,flour)['quantity']=='4.4'
    assert move(kitchen,k,oid,second['id'],'ready').status_code==200
    assert fire(waiter,w,visit,oid,3).status_code==409
    assert move(waiter,w,oid,second['id'],'completed').status_code==200
    assert fire(waiter,w,visit,oid,3).status_code==200
    serve(kitchen,k,waiter,w,oid,third['id']);assert balance(admin,main,flour)['quantity']=='4.2'
    pay=post(cashier,c,f'/api/order/{oid}/pay',cash_payload(oid));assert pay.status_code==200,pay.json
    assert post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==200
    with app.app_context():
        assert RecipeConsumption.query.count()==StockDocument.query.filter_by(origin='recipe').count()==3
        assert OrderEvent.query.filter_by(event_type='course_released').count()==2
        assert OrderEvent.query.filter_by(event_type='payment_recorded').count()==1
        assert Order.query.count()==1 and OrderItem.query.count()==3


def test_split_group_and_transfer_sequence_and_cancellation():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen');visit=open_table(waiter,w,tables[0])
    oid=staff_order(waiter,w,visit,cart=[{'id':1,'quantity':2,'course_number':1},{'id':1,'quantity':2,'course_number':2},{'id':1,'quantity':1,'course_number':4}]).json['order_id']
    first,second,third=[item(waiter,visit,oid,c) for c in (1,2,4)]
    part=op(waiter,w,visit,'split',oid,{'lines':[{'item_id':first['id'],'quantity':1},{'item_id':second['id'],'quantity':1}], 'financial_revision':0})
    assert part.status_code==200,part.json;child=part.json['new_order_id']
    assert item(waiter,visit,child,2)['course_held']
    serve(kitchen,k,waiter,w,oid,first['id'])
    assert fire(waiter,w,visit,child,2).status_code==409 # first course in child remains
    serve(kitchen,k,waiter,w,child,item(waiter,visit,child,1)['id'])
    assert op(waiter,w,visit,'transfer',data={'expected_table_id':tables[0],'target_table_id':tables[1]}).status_code==200
    assert order_row(waiter,visit,child)['table_label']=='Стол 2'
    assert fire(waiter,w,visit,child,2).json['portions']==2
    assert not item(waiter,visit,oid,2)['course_held'] and not item(waiter,visit,child,2)['course_held']
    assert item(waiter,visit,oid,2)['course_released_at']==item(waiter,visit,child,2)['course_released_at']
    # A canceled held course is never sent; its financial cancellation stays auditable.
    cancel=op(admin,a,visit,'cancel',oid,{'item_id':third['id'],'financial_revision':1,'expected_status':'confirmed'})
    assert cancel.status_code==200,cancel.json
    cancelled=item(waiter,visit,oid,4);assert cancelled['status']=='cancelled' and not cancelled['course_held'] and cancelled['course_released_at'] is None
    assert fire(waiter,w,visit,oid,4).status_code==409
    assert move(kitchen,k,oid,third['id'],'cooking').status_code==409
    with app.app_context():assert Order.query.filter_by(course_group_key=db.session.get(Order,oid).course_group_key).count()==2


def test_legacy_guest_and_bad_course_validation():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');visit=open_table(waiter,w,tables[0]);guest=app.test_client();g=join(guest,issue(admin,a,visit))
    for value in (True,0,7,'2',None):
        assert staff_order(waiter,w,visit,cart=[{'id':1,'quantity':1,'course_number':value}]).status_code==400
    assert staff_order(waiter,w,visit,cart=[{'id':1,'quantity':1,'course_number':2}]).status_code==400
    assert guest_order(guest,g,visit,cart=[{'id':1,'quantity':1,'course_number':2}]).status_code==400
    assert fire(guest,g,visit,1,2).status_code==401
    key=str(uuid.uuid4());r=guest_order(guest,g,visit,key=key);assert r.status_code==200;oid=r.json['order_id']
    assert guest_order(guest,g,visit,key=key).json['replayed']
    x=item(waiter,visit,oid,1);assert not x['course_held'] and x['course_released_at'] is None
    assert fire(waiter,w,visit,oid,2).status_code==404
    key=str(uuid.uuid4());r=staff_order(waiter,w,visit,key=key);assert r.status_code==200
    assert staff_order(waiter,w,visit,key=key,cart=[{'id':1,'quantity':1,'course_number':1}]).json['replayed']
    other=open_table(waiter,w,tables[1]);assert fire(waiter,w,other,r.json['order_id'],2).status_code==404


@pytest.mark.skipif(uri=='sqlite://',reason='Concurrent PostgreSQL connections required')
def test_concurrent_course_release_replays_once():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen');visit=open_table(waiter,w,tables[0]);other,o=login('cashier')
    oid=staff_order(waiter,w,visit,cart=[{'id':1,'quantity':1},{'id':1,'quantity':1,'course_number':2}]).json['order_id']
    serve(kitchen,k,waiter,w,oid,item(waiter,visit,oid,1)['id'])
    barrier=Barrier(2)
    def run(client,t):barrier.wait(timeout=10);return fire(client,t,visit,oid,2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a1=pool.submit(run,waiter,w);a2=pool.submit(run,other,o);results=[a1.result(timeout=20),a2.result(timeout=20)]
    assert all(r.status_code==200 for r in results)
    assert sum(bool(r.json.get('replayed')) for r in results)==1
    with app.app_context():assert OrderEvent.query.filter_by(event_type='course_released').count()==1


def test_old_order_migration_preserves_status():
    with app.app_context():
        db.drop_all();db.session.execute(text('DROP TABLE IF EXISTS alembic_version'));db.session.commit()
        upgrade(directory=str(ROOT/'migrations'),revision='20261229_reservations')
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(500,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id) VALUES(500,'Old food',100,500)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(500,'OLD-500','cooking',false,CURRENT_TIMESTAMP,100)"))
        db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price,status) VALUES(500,500,500,1,100,'cooking')"));db.session.commit()
        upgrade(directory=str(ROOT/'migrations'));upgrade(directory=str(ROOT/'migrations'))
        order=db.session.get(Order,500);old=db.session.get(OrderItem,500)
        assert order.course_group_key is None and old.course_number==1 and not old.course_held and old.course_released_at is None and old.status=='cooking'


def test_kitchen_ticket_excludes_held_and_receipt_keeps_amount(monkeypatch):
    import printer
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');visit=open_table(waiter,w,tables[0]);salad=add_dish()
    oid=staff_order(waiter,w,visit,cart=[{'id':1,'quantity':1},{'id':salad,'quantity':2,'course_number':2}]).json['order_id']
    class MockPrinter:
        def __init__(self):self.received=[]
        def set(self,**kwargs):pass
        def text(self,value):self.received.append(value)
        def cut(self):pass
        def close(self):pass
    mock=MockPrinter();monkeypatch.setattr(printer,'get_printer',lambda:mock)
    with app.app_context():
        order=db.session.get(Order,oid);printer.print_kitchen_order(order)
        ticket=''.join(mock.received);assert 'Soup' in ticket and 'Salad' not in ticket
        mock.received.clear();printer.print_receipt(order)
        receipt=''.join(mock.received);assert 'Soup' in receipt and 'Salad' in receipt and 'ИТОГО: 550' in receipt


@pytest.mark.skipif(uri=='sqlite://',reason='Concurrent PostgreSQL connections required')
def test_concurrent_fire_split_and_transfer_preserve_sequence_and_totals():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');other,o=login('cashier');kitchen,k=login('kitchen')
    visit=open_table(waiter,w,tables[0]);oid=staff_order(waiter,w,visit,cart=[{'id':1,'quantity':1},{'id':1,'quantity':2,'course_number':2},{'id':1,'quantity':1,'course_number':3}]).json['order_id']
    serve(kitchen,k,waiter,w,oid,item(waiter,visit,oid,1)['id']);second=item(waiter,visit,oid,2)
    barrier=Barrier(2)
    def release():barrier.wait(timeout=10);return fire(waiter,w,visit,oid,2)
    def split():barrier.wait(timeout=10);return op(other,o,visit,'split',oid,{'lines':[{'item_id':second['id'],'quantity':1}],'financial_revision':0})
    with ThreadPoolExecutor(max_workers=2) as pool:
        a1=pool.submit(release);a2=pool.submit(split);f1,f2=a1.result(timeout=20),a2.result(timeout=20)
    assert f1.status_code==f2.status_code==200,(f1.json,f2.json)
    child=f2.json['new_order_id'];assert not item(waiter,visit,oid,2)['course_held'] and not item(waiter,visit,child,2)['course_held']
    assert item(waiter,visit,oid,2)['course_released_at']==item(waiter,visit,child,2)['course_released_at']
    with app.app_context():
        assert sum(order.total_price for order in Order.query.filter_by(visit_id=visit))==1000
        assert sum(item.quantity for item in OrderItem.query)==4
        assert OrderEvent.query.filter_by(event_type='course_released').count() in (1,2)
    serve(kitchen,k,waiter,w,oid,item(waiter,visit,oid,2)['id']);serve(kitchen,k,waiter,w,child,item(waiter,visit,child,2)['id'])
    barrier=Barrier(2)
    def third():barrier.wait(timeout=10);return fire(waiter,w,visit,oid,3)
    def transfer():barrier.wait(timeout=10);return op(other,o,visit,'transfer',data={'expected_table_id':tables[0],'target_table_id':tables[1]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        b1=pool.submit(third);b2=pool.submit(transfer);r1,r2=b1.result(timeout=20),b2.result(timeout=20)
    assert r1.status_code==r2.status_code==200,(r1.json,r2.json)
    assert not item(waiter,visit,oid,3)['course_held'] and order_row(waiter,visit,child)['table_label']=='Стол 2'
    assert fire(waiter,w,visit,oid,3).json['replayed']
