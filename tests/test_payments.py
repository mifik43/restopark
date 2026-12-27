"""Actual manual channel records, refund integrity and no fake fiscal success."""
from test_foundation import app, database, login, create, staff_post, uri, TEST_HASH  # noqa:F401
from test_cash import register, start, close, details, pay, movement
from test_kds import move
from models import db, Order, CashMovement, CashShift, OrderEvent, OrderItem
from payment_models import PaymentEvent, ExternalFiscalEvidence
from pathlib import Path
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from flask_migrate import upgrade
from sqlalchemy import text
import uuid
import pytest


def new_order():
    result=create()
    assert result.status_code==200,result.json
    return result.json['order_id']


def get_order(client,oid):
    r=client.get(f'/api/payments/orders/{oid}');assert r.status_code==200,r.json
    return r.json['order']


def operation(client,t,oid,kind,cash,card,reference=None,shift=1,key=None,revision=None,total=None,confirmed=True,**extra):
    with app.app_context():
        order=db.session.get(Order,oid)
        actual_total,actual_revision=order.total_price,order.financial_revision
    data=dict(confirmed=confirmed,expected_total=actual_total if total is None else total,
        expected_financial_revision=actual_revision if revision is None else revision,cash_shift_id=shift,
        cash_amount=cash,card_amount=card,card_reference=reference,reason='Synthetic confirmation',**extra)
    return client.post(f'/api/payments/orders/{oid}/{kind}',json=data,headers={'X-CSRFToken':t,'Idempotency-Key':key or str(uuid.uuid4())})


def complete(oid):
    kitchen,k=login('kitchen');waiter,w=login('waiter')
    with app.app_context():ids=[i.id for i in db.session.get(Order,oid).items]
    for ident in ids:
        for target in ('cooking','ready','completed'):
            client,csrf=(waiter,w) if target=='completed' else (kitchen,k)
            r=move(client,csrf,oid,ident,target)
            assert r.status_code==200,r.json


def fiscal(client,t,event_id,key=None,fn='1234567890123456',fd='12',fp='1234567',confirmed=True):
    return client.post(f'/api/payments/events/{event_id}/external-fiscal-document',json={
        'confirmed':confirmed,'fiscal_drive':fn,'document_number':fd,'fiscal_sign':fp},
        headers={'X-CSRFToken':t,'Idempotency-Key':key or str(uuid.uuid4())})


def test_mixed_sale_refund_shift_reports_and_external_evidence():
    a,at=login('admin');m,mt=login('manager');c,ct=login('cashier');w,wt=login('waiter');guest=app.test_client()
    oid=new_order()
    assert guest.get('/payments').status_code==302 and guest.get('/api/payments/orders').status_code==401
    assert w.get('/api/payments/orders').status_code==403 and c.get('/payments').status_code==200
    assert c.get('/payments').headers['Cache-Control']=='no-store'
    assert m.get('/api/payments/orders').headers['Cache-Control']=='no-store'
    assert operation(m,mt,oid,'sale',200,300,'POS-T123').status_code==403
    assert operation(c,ct,oid,'sale',200,300,'POS-T123',confirmed=False).status_code==400
    assert operation(c,ct,oid,'sale',201,300,'POS-T123').status_code==409
    assert operation(c,ct,oid,'sale',200,300,'4111111111111111').status_code==400
    assert operation(c,ct,oid,'sale',200,300,'POS-T123',pan='synthetic').status_code==400
    assert operation(c,ct,oid,'sale',200,300,'POS-T123',revision=100).status_code==409
    assert operation(c,ct,oid,'sale',200,300,'POS-T123',shift=999).status_code==409
    key=str(uuid.uuid4())
    result=operation(c,ct,oid,'sale',200,300,'POS-T123',key=key,revision=0)
    assert result.status_code==200,result.json
    event=result.json['event_id']
    assert operation(c,ct,oid,'sale',200,300,'POS-T123',key=key,revision=0).json['replayed']
    assert operation(c,ct,oid,'sale',201,299,'POS-T123',key=key,revision=0).status_code==409
    assert operation(a,at,oid,'sale',200,300,'POS-T123',key=key,revision=0).status_code==409
    assert pay(c,ct,oid,1).status_code==409 # legacy endpoint cannot re-record mixed
    o=get_order(c,oid)
    assert (o['cash_paid'],o['card_paid'],o['payment_status'],o['payment_method'])==(200,300,'recorded','manual_mixed')
    assert o['events'][0]['fiscal_status']=='not_sent' and o['events'][0]['external_fiscal_document'] is None
    s=details(c,1)
    assert s['shift']['expected_cash']==1200 and s['shift']['sales_total']==200
    assert s['shift']['card_sales_total']==300 and len(s['card_movements'])==1 and len(s['movements'])==1
    assert s['movements'][0]['amount']==200
    assert fiscal(c,ct,event).status_code==403
    assert fiscal(m,mt,event,confirmed=False).status_code==400
    fiscal_key=str(uuid.uuid4());r=fiscal(m,mt,event,key=fiscal_key)
    assert r.status_code==200 and r.json['status']=='external_document_recorded_unverified'
    assert fiscal(m,mt,event,key=fiscal_key).json['replayed']
    assert fiscal(m,mt,event,fd='13').status_code==409
    assert get_order(c,oid)['events'][0]['external_fiscal_document']['document_number']=='12'
    assert operation(m,mt,oid,'refund',50,50,'REF-T111').status_code==409 # no refund before fulfillment
    complete(oid)
    assert operation(c,ct,oid,'refund',50,50,'REF-T111').status_code==403
    assert operation(m,mt,oid,'refund',201,0).status_code==409 # original channel cap
    refkey=str(uuid.uuid4())
    r=operation(m,mt,oid,'refund',100,200,'REF-T111',key=refkey,revision=1)
    assert r.status_code==200,r.json
    assert operation(m,mt,oid,'refund',100,200,'REF-T111',key=refkey,revision=1).json['replayed']
    assert fiscal(m,mt,r.json['event_id']).status_code==409 # do not duplicate FN+FD
    assert get_order(m,oid)['status']=='completed'
    o=get_order(m,oid);assert (o['cash_refundable'],o['card_refundable'])==(100,100)
    s=details(c,1);assert s['shift']['expected_cash']==1100 and s['shift']['card_refunds_total']==200 and s['shift']['cash_refunds_total']==100
    assert {x['kind'] for x in s['movements']}=={'sale','refund'}
    assert operation(m,mt,oid,'refund',0,101,'REF-T222').status_code==409
    assert operation(m,mt,oid,'refund',100,100,'REF-T222').status_code==200
    assert not get_order(m,oid)['refundable'] and get_order(m,oid)['payment_status']=='recorded'
    s=details(c,1);assert s['shift']['expected_cash']==1000 and s['shift']['card_refunds_total']==300
    report=m.get('/api/sales/data').json
    assert (report['total_revenue'],report['cash_sales'],report['card_sales'],report['refunds_total'],report['net_revenue'])==(500,200,300,500,0)
    cost=m.get('/api/costs/report').json['summary']
    assert cost['total_revenue_kopecks']==50000 and cost['refunds_total_kopecks']==50000 and cost['net_revenue_kopecks']==0
    assert close(c,ct,1,1000,1000,s['shift']['revision']).status_code==200
    assert operation(m,mt,oid,'refund',100,200,'REF-T111',key=refkey,revision=1).json['replayed']
    export=m.get('/api/cash/shifts/1/export.csv').get_data(as_text=True)
    assert 'Возврат наличными' in export and 'Возврат на карту' in export and 'REF-T222' in export
    with app.app_context():
        assert PaymentEvent.query.count()==3 and ExternalFiscalEvidence.query.count()==1 and CashMovement.query.filter_by(order_id=oid).count()==1
        assert OrderEvent.query.filter_by(order_id=oid,event_type='refund_recorded').count()==2
        assert db.session.get(Order,oid).paid and all(i.status=='completed' for i in db.session.get(Order,oid).items)


def test_card_only_and_manual_legacy_refund_and_reference_uniqueness():
    a,at=login('admin');m,mt=login('manager');c,ct=login('cashier')
    rid=register(m,mt,'Zero till');sid=start(c,ct,rid,0).json['shift_id']
    oid=new_order();oid2=new_order()
    key=str(uuid.uuid4())
    assert operation(c,ct,oid,'sale',0,500,'SALE-CC1',shift=sid,key=key).status_code==200
    assert operation(c,ct,oid2,'sale',0,500,'sale-cc1',shift=sid).status_code==409
    complete(oid)
    assert operation(m,mt,oid,'refund',0,500,'RETURN-CC1',shift=sid).status_code==200
    assert details(c,sid)['shift']['expected_cash']==0 and details(c,sid)['shift']['card_sales_total']==500
    assert close(c,ct,sid,0,0,2).status_code==200
    assert operation(c,ct,oid,'sale',0,500,'SALE-CC1',shift=sid,key=key,revision=0).json['replayed']
    # Legacy cash must have a matching cash entry. A real refund may be logged
    # in a different current shift, but only if enough cash is present there.
    assert pay(c,ct,oid2,1).status_code==200
    complete(oid2)
    assert get_order(m,oid2)['payment_source']=='verified_legacy_cash_movement'
    other=start(m,mt,rid,0).json['shift_id']
    assert operation(m,mt,oid2,'refund',1,0,shift=other).status_code==409
    assert operation(m,mt,oid2,'refund',0,1,'RETURN-CC2',shift=1).status_code==409
    assert operation(m,mt,oid2,'refund',500,0,shift=1).status_code==200
    assert details(c,1)['shift']['expected_cash']==1000
    with app.app_context():
        o=Order(order_number='UNALLOCATED',status='completed',paid=True,total_price=99,payment_method='manual_cash',paid_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.session.add(o);db.session.commit();legacy=o.id
    assert get_order(m,legacy)['cash_paid'] is None
    assert operation(m,mt,legacy,'refund',99,0,shift=1).status_code==409


def test_refund_date_independent_of_original_sale():
    a,at=login('admin');m,mt=login('manager')
    oid=new_order();assert operation(a,at,oid,'sale',0,500,'OLD-1').status_code==200
    complete(oid)
    ago=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=80)
    with app.app_context():
        db.session.get(Order,oid).paid_at=ago;PaymentEvent.query.filter_by(order_id=oid,kind='sale').one().created_at=ago;db.session.commit()
    assert operation(m,mt,oid,'refund',0,200,'NEW-1').status_code==200
    stats=m.get('/api/sales/data?days=7').json
    assert stats['total_revenue']==0 and stats['refunds_total']==200 and stats['net_revenue']==-200
    assert sum(stats['daily_revenue'].values())==-200
    cost=m.get('/api/costs/report?days=7').json['summary']
    assert cost['total_revenue_kopecks']==0 and cost['net_revenue_kopecks']==-20000


def test_migration_does_not_invent_external_payments_or_fiscal_evidence():
    # Earlier schema has only cash movements; this migration is additive,
    # including when integrated after other new modules.
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all()
        upgrade(directory=str(root/'migrations'),revision='20261227_purchases')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(20,'manager',:pwd,'manager',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price,original_total_price,payment_method,paid_at,paid_by_id) VALUES(20,'UNALLOC','completed',true,CURRENT_TIMESTAMP,290,290,'manual_cash',CURRENT_TIMESTAMP,20)"))
        db.session.commit()
        upgrade(directory=str(root/'migrations'))
        assert PaymentEvent.query.count()==ExternalFiscalEvidence.query.count()==0 and db.session.get(Order,20).payment_method=='manual_cash'


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_competing_sale_and_refund_lock_financial_revision():
    a,at=login('admin');oid=new_order();cookie=a.get_cookie('session').value
    def concurrent(kind,ref,key,revision,cash,card):
        client=app.test_client();client.set_cookie('session',cookie)
        return operation(client,at,oid,kind,cash,card,ref,key=key,revision=revision)
    keys=[str(uuid.uuid4()) for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(lambda i:concurrent('sale','SALE'+str(i),keys[i],0,200,300),range(2)))
    assert sorted(r.status_code for r in result)==[200,409]
    complete(oid)
    key=str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(lambda _:concurrent('refund','REF1',key,1,200,300),range(2)))
    assert [r.status_code for r in result]==[200,200] and sum(r.json['replayed'] for r in result)==1
    with app.app_context():
        assert PaymentEvent.query.count()==2 and CashMovement.query.filter_by(order_id=oid).count()==1
        assert db.session.get(CashShift,1).revision==2
