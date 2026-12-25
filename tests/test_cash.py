"""Synthetic cash shifts, non-fiscal ledger, reconciliation and concurrent operations."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, create, staff_post, uri, TEST_HASH, cash_payload
from test_pos import setup_hall, open_table, staff_order, post
from models import db, CashRegister, CashShift, CashMovement, CashOperation, Order, OrderEvent


@pytest.fixture(autouse=True)
def empty_cash(database):
    # The common regressions use a synthetic open shift; these tests exercise
    # the actual register and shift opening API from an initially empty ledger.
    with app.app_context():
        CashShift.query.delete();CashRegister.query.delete();db.session.commit()
    yield


def register(client,t,name='Main cash'):
    r=staff_post(client,t,'/api/cash/registers',{'name':name});assert r.status_code==201,r.json
    return r.json['register']['id']


def request_op(client,t,path,data,key=None):
    return post(client,t,path,{'reason':'Synthetic test',**data},**{'Idempotency-Key':key or str(uuid.uuid4())})


def start(client,t,register_id,amount=1000,key=None):
    return request_op(client,t,f'/api/cash/registers/{register_id}/open',{'opening_cash':amount},key)


def movement(client,t,shift,kind,amount,revision,key=None,reason='Synthetic test'):
    return request_op(client,t,f'/api/cash/shifts/{shift}/movement',dict(kind=kind,amount=amount,revision=revision,reason=reason),key)


def close(client,t,shift,counted,expected,revision,key=None,reason='Counted cash'):
    return request_op(client,t,f'/api/cash/shifts/{shift}/close',dict(counted_cash=counted,expected_cash=expected,revision=revision,reason=reason),key)


def details(client,shift):
    r=client.get(f'/api/cash/shifts/{shift}');assert r.status_code==200,r.json
    return r.json


def pay(client,t,order_id,shift,amount=None,revision=None):
    payload=cash_payload(order_id,shift)
    if amount is not None:payload['expected_total']=amount
    if revision is not None:payload['expected_financial_revision']=revision
    return staff_post(client,t,f'/api/order/{order_id}/pay',payload)


def test_cash_roles_register_configuration_and_open_idempotency():
    admin,a=login('admin');manager,m=login('manager');cashier,c=login('cashier');waiter,w=login('waiter');guest=app.test_client();g=token(guest)
    assert guest.get('/cash').status_code==302 and guest.get('/api/cash/registers').status_code==401
    assert waiter.get('/cash').status_code==403 and waiter.get('/api/cash/shifts').status_code==403
    assert cashier.get('/cash').status_code==200
    assert cashier.get('/api/cash/registers').headers['Cache-Control']=='no-store'
    assert staff_post(cashier,c,'/api/cash/registers',{'name':'Denied'}).status_code==403
    rid=register(manager,m,'Main cash')
    assert staff_post(admin,a,'/api/cash/registers',{'name':' MAIN CASH '}).status_code==409
    assert staff_post(admin,a,'/api/cash/registers',{'name':'  '}).status_code==400
    endpoint=f'/api/cash/registers/{rid}'
    assert staff_post(admin,a,endpoint,{'name':'Main cash','active':False,'revision':0}).status_code==200
    assert start(cashier,c,rid).status_code==409
    assert staff_post(admin,a,endpoint,{'name':'Main cash','active':True,'revision':0}).status_code==409
    assert staff_post(admin,a,endpoint,{'name':'Main cash','active':True,'revision':1}).status_code==200
    assert start(waiter,w,rid).status_code==403 and start(guest,g,rid).status_code==401
    assert staff_post(cashier,c,endpoint+'/open',{'opening_cash':500,'reason':'Test'}).status_code==400
    assert start(cashier,c,rid,True).status_code==400 and start(cashier,c,rid,-1).status_code==400
    key=str(uuid.uuid4());r=start(cashier,c,rid,1000,key);assert r.status_code==200 and not r.json['replayed']
    shift=r.json['shift_id'];assert start(cashier,c,rid,1000,key).json['replayed']
    assert start(cashier,c,rid,2000,key).status_code==409
    assert start(manager,m,rid,1000,key).status_code==409
    assert start(cashier,c,rid,1000).status_code==409
    assert staff_post(admin,a,endpoint,{'name':'New name','active':True,'revision':2}).status_code==409
    assert staff_post(admin,a,endpoint,{'name':'Main cash','active':False,'revision':2}).status_code==409
    state=details(cashier,shift);assert state['shift']['opening_cash']==1000 and state['shift']['expected_cash']==1000
    assert state['shift']['opened_by']=='cashier' and state['shift']['status']=='open' and state['shift']['revision']==0
    assert state['movements']==[] and len(state['operations'])==1 and state['operations'][0]['type']=='open'
    assert close(cashier,c,shift,1000,1000,0).status_code==200
    assert staff_post(manager,m,endpoint,{'name':'Renamed','active':False,'revision':2}).status_code==200
    assert details(admin,shift)['shift']['register_name']=='Main cash' # historical snapshot
    assert start(cashier,c,rid,1000,key).json['replayed'] # never opens a new shift with an old key
    with app.app_context():assert CashShift.query.count()==1 and CashOperation.query.count()==2


def test_ledger_sale_movements_and_exact_reconciliation():
    admin,a,_,tables=setup_hall();manager,m=login('manager');cashier,c=login('cashier');waiter,w=login('waiter');kitchen,k=login('kitchen')
    rid=register(admin,a);visit=open_table(admin,a,tables[0]);oid=staff_order(waiter,w,visit).json['order_id']
    assert staff_post(cashier,c,f'/api/order/{oid}/pay',{'method':'manual_cash'}).status_code==409
    assert pay(cashier,c,oid,999).status_code==409
    shift=start(cashier,c,rid).json['shift_id'];assert pay(waiter,w,oid,shift).status_code==403
    assert pay(manager,m,oid,shift).status_code==403
    assert pay(cashier,c,oid,shift,amount=1).status_code==409
    assert pay(cashier,c,oid,shift,revision=1).status_code==409
    assert movement(cashier,c,shift,'deposit',10,0).status_code==403
    assert movement(manager,m,shift,'withdrawal',1001,0).status_code==409
    assert movement(manager,m,shift,'sale',10,0).status_code==400
    assert movement(manager,m,shift,'deposit',True,0).status_code==400
    assert movement(manager,m,shift,'deposit',1.5,0).status_code==400
    receipt=str(uuid.uuid4());r=movement(manager,m,shift,'deposit',200,0,receipt,reason='=fixture');assert r.status_code==200
    assert movement(manager,m,shift,'deposit',200,0,receipt,reason='=fixture').json['replayed']
    assert movement(manager,m,shift,'deposit',250,0,receipt,reason='=fixture').status_code==409
    assert movement(admin,a,shift,'withdrawal',100,0).status_code==409
    assert movement(admin,a,shift,'withdrawal',100,1).status_code==200
    assert pay(cashier,c,oid,shift).status_code==200
    assert pay(cashier,c,oid,shift).json['cash_shift_id']==shift
    other=register(admin,a,'Other cash');other_shift=start(cashier,c,other,0).json['shift_id']
    assert pay(cashier,c,oid,other_shift).status_code==409
    state=details(cashier,shift);s=state['shift']
    assert (s['opening_cash'],s['deposit_total'],s['withdrawal_total'],s['sales_total'],s['sales_count'],s['expected_cash'],s['revision'])==(1000,200,100,250,1,1350,3)
    assert {x['kind'] for x in state['movements']}=={'deposit','withdrawal','sale'}
    sale=next(x for x in state['movements'] if x['kind']=='sale');assert sale['order_id']==oid and sale['actor']=='cashier'
    assert details(cashier,other_shift)['movements']==[]
    assert close(cashier,c,shift,1350,1350,2).status_code==409
    assert close(cashier,c,shift,1350,1300,3).status_code==409
    assert close(cashier,c,shift,1340,1350,3).status_code==403
    key=str(uuid.uuid4());r=close(manager,m,shift,1340,1350,3,key,reason='Synthetic shortage');assert r.status_code==200
    assert close(manager,m,shift,1340,1350,3,key,reason='Synthetic shortage').json['replayed']
    assert close(manager,m,shift,1350,1350,3,key,reason='Synthetic shortage').status_code==409
    final=details(manager,shift)['shift'];assert final['status']=='closed' and final['difference']==-10 and final['counted_cash']==1340 and final['expected_cash']==1350
    assert final['closed_by']=='manager' and final['close_reason']=='Synthetic shortage' and final['revision']==4 and final['ledger_consistent']
    assert pay(cashier,c,oid,shift).status_code==200 # exact payment retry after closure creates nothing
    oid2=staff_order(waiter,w,visit).json['order_id'];assert pay(cashier,c,oid2,shift).status_code==409
    assert movement(manager,m,shift,'deposit',10,4).status_code==409
    assert movement(manager,m,shift,'deposit',200,0,receipt,reason='=fixture').json['replayed']
    assert close(cashier,c,other_shift,0,0,0).status_code==200
    new=start(admin,a,rid,300).json['shift_id'];assert new!=shift and details(admin,new)['shift']['expected_cash']==300
    assert pay(cashier,c,oid2,new).status_code==200
    hist=manager.get('/api/cash/shifts').json;assert len(hist['shifts'])==3 and hist['next_before_id'] is None
    assert len(manager.get('/api/cash/shifts?before_id='+str(new)).json['shifts'])==2
    assert waiter.get(f'/api/cash/shifts/{shift}/export.csv').status_code==403
    csv=manager.get(f'/api/cash/shifts/{shift}/export.csv');assert csv.status_code==200
    assert 'НЕФИСКАЛЬНЫЙ' in csv.get_data(as_text=True) and "'=fixture" in csv.get_data(as_text=True)
    # Closing cash is separate from finishing the guest visit.
    assert post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==409
    for order_id in (oid,oid2):
        for status in ('cooking','ready','completed'):
            assert staff_post(admin,a,f'/api/order/{order_id}/status',{'status':status}).status_code==200
    assert post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==200
    assert pay(cashier,c,oid,shift).status_code==200
    report=manager.get('/api/sales/data').json;assert report['total_revenue']==500 and report['unallocated_cash_count']==0
    with app.app_context():
        assert CashMovement.query.filter_by(kind='sale').count()==2
        assert OrderEvent.query.filter_by(event_type='payment_recorded').count()==2
        assert db.session.get(Order,oid).cash_shift_id==shift and db.session.get(Order,oid2).cash_shift_id==new
        assert CashMovement.query.filter_by(shift_id=shift).count()==3


def test_exact_close_and_no_fake_zero_sale_or_overflow():
    admin,a=login('admin');cashier,c=login('cashier');rid=register(admin,a);sid=start(cashier,c,rid,2147483647).json['shift_id']
    oid=create().json['order_id'];assert pay(cashier,c,oid,sid).status_code==409
    assert movement(admin,a,sid,'deposit',1,0).status_code==409
    assert movement(admin,a,sid,'withdrawal',2147483647,0).status_code==200
    assert close(cashier,c,sid,0,0,1).status_code==200
    assert details(cashier,sid)['shift']['difference']==0
    new=start(cashier,c,rid,0).json['shift_id']
    with app.app_context():db.session.get(Order,oid).total_price=0;db.session.commit()
    assert pay(cashier,c,oid,new).status_code==409
    assert close(cashier,c,new,0,0,0).status_code==200
    with app.app_context():assert CashMovement.query.filter_by(kind='sale').count()==0


def test_old_payment_migration_does_not_invent_registers_shifts_or_cash():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_bill_operations')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(10,'manager',:pwd,'manager',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(11,'admin',:pwd,'admin',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price,original_total_price,payment_method,paid_at,paid_by_id) VALUES(10,'OLD','completed',true,CURRENT_TIMESTAMP,290,290,'manual_cash',CURRENT_TIMESTAMP,11)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price,original_total_price) VALUES(11,'UNKNOWN','paid',true,CURRENT_TIMESTAMP,100,100)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        assert db.session.get(Order,10).cash_shift_id is None and db.session.get(Order,10).payment_status=='recorded'
        assert db.session.get(Order,11).payment_status=='legacy_unverified'
        assert CashShift.query.count()==CashRegister.query.count()==CashMovement.query.count()==CashOperation.query.count()==0
    manager,m=login('manager');admin,a=login('admin');report=manager.get('/api/sales/data').json
    assert report['total_revenue']==290 and report['unallocated_cash_count']==1 and report['unallocated_cash_total']==290 and report['legacy_unverified_count']==1
    rid=register(manager,m);sid=start(manager,m,rid,100).json['shift_id']
    assert pay(admin,a,10,sid).status_code==409 and pay(admin,a,11,sid).status_code==409
    assert details(admin,sid)['shift']['sales_total']==0 and details(admin,sid)['shift']['expected_cash']==100


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_open_and_duplicate_movement():
    admin,a=login('admin');rid=register(admin,a);cookie=admin.get_cookie('session').value;key=str(uuid.uuid4())
    def start_once(use_key):
        client=app.test_client();client.set_cookie('session',cookie);return start(client,a,rid,100,key if use_key else None)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(start_once,[True,True]))
    assert all(r.status_code==200 for r in rs) and len({r.json['shift_id'] for r in rs})==1 and sum(r.json['replayed'] for r in rs)==1
    sid=rs[0].json['shift_id'];receipt=str(uuid.uuid4())
    def deposit(_):
        client=app.test_client();client.set_cookie('session',cookie);return movement(client,a,sid,'deposit',50,0,receipt)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(deposit,range(2)))
    assert all(r.status_code==200 for r in rs) and len({r.json['movement_id'] for r in rs})==1
    assert details(admin,sid)['shift']['expected_cash']==150
    with app.app_context():assert CashShift.query.count()==1 and CashMovement.query.count()==1 and CashOperation.query.count()==2


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_simultaneous_sale_and_close_never_misreconcile():
    admin,a=login('admin');cashier,c=login('cashier');rid=register(admin,a);sid=start(cashier,c,rid,1000).json['shift_id'];oid=create().json['order_id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(pay,cashier,c,oid,sid);two=pool.submit(close,admin,a,sid,1000,1000,0)
        paid,closed=one.result(),two.result()
    assert sorted([paid.status_code,closed.status_code])==[200,409],(paid.json,closed.json)
    state=details(admin,sid)['shift']
    if paid.status_code==200:
        assert state['status']=='open' and state['expected_cash']==1500
        assert close(admin,a,sid,1500,1500,1).status_code==200
    else:
        assert state['status']=='closed' and state['expected_cash']==1000
        with app.app_context():assert db.session.get(Order,oid).payment_status=='unpaid'
    final=details(admin,sid)['shift'];assert final['difference']==0 and final['ledger_consistent']
    with app.app_context():assert CashMovement.query.filter_by(kind='sale').count()==(1 if paid.status_code==200 else 0)


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_two_registers_cannot_record_same_order_twice():
    admin,a=login('admin');cashier,c=login('cashier');shifts=[start(admin,a,register(admin,a,name),0).json['shift_id'] for name in ('One','Two')]
    oid=create().json['order_id'];cookie=cashier.get_cookie('session').value
    def send(sid):
        client=app.test_client();client.set_cookie('session',cookie);return pay(client,c,oid,sid)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(send,shifts))
    assert sorted(r.status_code for r in rs)==[200,409]
    assert sum(details(admin,sid)['shift']['sales_total'] for sid in shifts)==500
    with app.app_context():assert CashMovement.query.filter_by(kind='sale').count()==1 and OrderEvent.query.filter_by(event_type='payment_recorded').count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_distinct_open_requests_and_stale_withdrawals():
    admin,a=login('admin');rid=register(admin,a);cookie=admin.get_cookie('session').value
    def opening(_):
        client=app.test_client();client.set_cookie('session',cookie);return start(client,a,rid,100)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(opening,range(2)))
    assert sorted(r.status_code for r in rs)==[200,409]
    sid=next(r.json['shift_id'] for r in rs if r.status_code==200)
    def withdraw(_):
        client=app.test_client();client.set_cookie('session',cookie);return movement(client,a,sid,'withdrawal',80,0)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(withdraw,range(2)))
    assert sorted(r.status_code for r in rs)==[200,409]
    assert details(admin,sid)['shift']['expected_cash']==20
    with app.app_context():assert CashShift.query.count()==1 and CashMovement.query.count()==1


def test_disputed_order_total_and_form_without_shift_do_not_record_money():
    admin,a=login('admin');rid=register(admin,a);sid=start(admin,a,rid,0).json['shift_id'];oid=create().json['order_id']
    # The regular staff form must attest to the amount and explicit shift.
    result=admin.post(f'/admin/order/{oid}/record-cash',data={'csrf_token':a,'confirmed':'yes','expected_total':'500','expected_financial_revision':'0'})
    assert result.status_code==302
    with app.app_context():
        order=db.session.get(Order,oid);assert order.payment_status=='unpaid'
        order.total_price=499;db.session.commit()
    assert pay(admin,a,oid,sid).status_code==409
    assert details(admin,sid)['shift']['sales_total']==0
    with app.app_context():assert CashMovement.query.count()==0
