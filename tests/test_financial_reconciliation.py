"""Cross-module financial invariants and local accounting-day regressions."""
from test_foundation import app, database, login, staff_post  # noqa:F401
from test_payments import new_order, operation, complete, get_order
from test_cash import pay
from test_pos import setup_hall, open_table, staff_order
from models import db, Order, CashMovement
from payment_models import PaymentEvent
from datetime import datetime
import csv
import io
from openpyxl import load_workbook


def test_local_accounting_boundary_includes_today_and_excludes_future(monkeypatch):
    a,at=login('admin');m,mt=login('manager')
    old,current,future=[new_order() for _ in range(3)]
    for i,ident in enumerate((old,current,future)):
        r=operation(a,at,ident,'sale',0,500,'SALE-'+str(i))
        assert r.status_code==200,r.json
    complete(old)
    assert operation(m,mt,old,'refund',0,100,'REF-OLD').status_code==200
    # Local Jan 3 begins Jan 2 at 21:00 UTC in Moscow.
    # A refund from Jan 2's sale belongs to Jan 3 (date of return).
    with app.app_context():
        for ident,at_utc in ((old,datetime(2026,1,2,20,59,59)),(current,datetime(2026,1,2,21)),(future,datetime(2026,1,2,21,31))):
            order=db.session.get(Order,ident);order.paid_at=order.created_at=at_utc
            PaymentEvent.query.filter_by(order_id=ident,kind='sale').one().created_at=at_utc
        PaymentEvent.query.filter_by(order_id=old,kind='refund').one().created_at=datetime(2026,1,2,21,15)
        db.session.commit()
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Moscow')
    monkeypatch.setattr('payments.now_utc',lambda:datetime(2026,1,2,21,30))
    report=m.get('/api/sales/data?days=1').json
    assert (report['start'],report['end'],report['timezone'])==('2026-01-03','2026-01-03','Europe/Moscow')
    assert report['paid_orders']==1 and report['total_orders']==1 and report['total_revenue']==500
    assert report['refunds_total']==100 and report['net_revenue']==400
    assert report['daily_revenue']=={'2026-01-03':400}
    cost=m.get('/api/costs/report?days=1').json
    assert cost['start']==cost['end']=='2026-01-03'
    assert cost['summary']['total_revenue_kopecks']==50000 and cost['summary']['net_revenue_kopecks']==40000
    exported=m.get('/admin/orders/export/csv?days=1').get_data(as_text=True)
    rows=list(csv.DictReader(io.StringIO(exported)))
    assert len(rows)==1 and rows[0]['Дата (местное время)']=='03.01.2026 00:00'
    # Shift boundary with a DST change: elapsed time is not always days*24h.
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Berlin')
    monkeypatch.setattr('payments.now_utc',lambda:datetime(2026,3,29,23,30))
    from payments import accounting_period
    with app.app_context():
        since,until,start,end=accounting_period(2)
        assert since==datetime(2026,3,28,23) and (start,end)==('2026-03-29','2026-03-30')


def test_mixed_cash_discrepancy_excluded_and_no_duplicate_after_lost_header():
    a,at=login('admin');m,mt=login('manager');c,ct=login('cashier')
    mixed=new_order();card=new_order()
    assert operation(c,ct,mixed,'sale',200,300,'MIXED-1').status_code==200
    assert operation(c,ct,card,'sale',0,500,'CARD-1').status_code==200
    complete(mixed)
    # Simulate damaged/imported financial rows which disagree with headers.
    with app.app_context():
        CashMovement.query.filter_by(order_id=mixed).one().amount=201
        second=db.session.get(Order,card);second.paid=False
        db.session.commit()
    mixed_detail=get_order(m,mixed)
    assert mixed_detail['payment_reconciliation']=='requires_review' and not mixed_detail['refundable']
    assert operation(m,mt,mixed,'refund',100,0).status_code==409
    report=m.get('/api/sales/data').json
    assert report['total_revenue']==0 and report['reconciliation_count']==2 and report['reconciliation_total']==1000
    summary=m.get('/api/costs/report').json['summary']
    assert summary['total_revenue_kopecks']==0 and summary['reconciliation_total_kopecks']==100000
    assert get_order(c,card)['payment_reconciliation']=='requires_review'
    # A lost order.paid bit must not allow the old all-cash route or the new
    # card route to create a second receipt for the same order.
    assert pay(c,ct,card,1).status_code==409
    assert operation(c,ct,card,'sale',0,500,'CARD-ANOTHER').status_code==409
    with app.app_context():
        assert PaymentEvent.query.count()==2 and CashMovement.query.count()==1


def test_pos_refund_keeps_bill_settled_visible_in_every_order_export():
    admin,a,_,tables=setup_hall();m,mt=login('manager');c,ct=login('cashier');w,wt=login('waiter')
    visit=open_table(w,wt,tables[0])
    oid=staff_order(w,wt,visit).json['order_id']
    assert operation(c,ct,oid,'sale',100,150,'POS-T1').status_code==200
    complete(oid)
    assert operation(m,mt,oid,'refund',100,150,'REF-T1').status_code==200
    v=admin.get(f'/api/pos/visits/{visit}').json
    assert v['visit']['can_close'] and v['visit']['recorded_paid']==250 and v['visit']['balance']==0
    assert v['visit']['refunded_total']==250 and v['visit']['net_recorded']==0
    assert v['orders'][0]['cash_paid']==100 and v['orders'][0]['card_paid']==150
    assert v['orders'][0]['refunded_total']==250 and v['orders'][0]['net_recorded']==0
    csv_result=m.get('/admin/orders/export/csv').get_data(as_text=True)
    records=list(csv.DictReader(io.StringIO(csv_result)));assert len(records)==1
    row=records[0]
    assert row['Получено наличными']=='100' and row['Получено картой']=='150'
    assert row['Возвращено наличными (вся история заказа)']=='100' and row['Возвращено на карту (вся история заказа)']=='150'
    assert row['Нетто поступлений (вся история заказа)']=='0'
    excel=m.get('/admin/orders/export/excel')
    assert excel.status_code==200
    values=list(load_workbook(io.BytesIO(excel.data),read_only=True).active.values)
    assert dict(zip(values[0],values[1]))['Нетто поступлений (вся история заказа)']==0
    for url in ('/admin/orders/export/print','/admin/orders'):
        assert 'Возвращено 250 ₽ · Нетто 0 ₽' in m.get(url).get_data(as_text=True)
    # Ensure no payment can be made again after refund. Close succeeds with
    # zero balance even though net settlement is zero.
    assert operation(c,ct,oid,'sale',250,0).status_code==409
    assert staff_post(w,wt,f'/api/pos/visits/{visit}/close',{}).status_code==200


def test_pos_corrupt_cash_cannot_close_or_edit_bill():
    admin,a,_,tables=setup_hall();c,ct=login('cashier');w,wt=login('waiter')
    visit=open_table(w,wt,tables[0]);oid=staff_order(w,wt,visit).json['order_id']
    assert operation(c,ct,oid,'sale',250,0).status_code==200
    complete(oid)
    with app.app_context():
        CashMovement.query.filter_by(order_id=oid).one().amount=249;db.session.commit()
    status=admin.get(f'/api/pos/visits/{visit}').json['visit']
    assert status['reconciliation_count']==1 and not status['can_close'] and status['net_recorded'] is None
    assert staff_post(w,wt,f'/api/pos/visits/{visit}/close',{}).status_code==409
    with app.app_context():
        db.session.get(Order,oid).paid=False;db.session.commit()
    import uuid
    r=admin.post(f'/api/pos/visits/{visit}/orders/{oid}/discount',json=dict(reason='Changed',financial_revision=1,mode='fixed',value=1),
         headers={'X-CSRFToken':a,'Idempotency-Key':str(uuid.uuid4())})
    assert r.status_code==409,r.json


def test_legacy_order_without_creation_timestamp_is_not_fabricated():
    a,at=login('admin');oid=new_order()
    with app.app_context():
        order=db.session.get(Order,oid);order.created_at=None;db.session.commit()
        assert order.to_dict()['created_at'] is None
    response=a.get('/admin/orders')
    assert response.status_code==200 and 'Дата неизвестна' in response.get_data(as_text=True)


def test_database_timestamp_convention_is_naive_utc():
    from datetime import timezone
    from sqlalchemy import text
    oid=new_order()
    with app.app_context():
        if db.engine.dialect.name=='postgresql':
            assert db.session.execute(text("SHOW TIME ZONE")).scalar_one()=='UTC'
            server_time=db.session.execute(text("SELECT CURRENT_TIMESTAMP::timestamp")).scalar_one()
            assert abs((datetime.now(timezone.utc).replace(tzinfo=None)-server_time).total_seconds())<10
        created=db.session.get(Order,oid).created_at
        assert created.tzinfo is None
        assert abs((datetime.now(timezone.utc).replace(tzinfo=None)-created).total_seconds())<10
