"""Supplier quotations, exact weighted receipt prices and actual delivery facts."""
from test_foundation import app, database, login, token, uri, staff_post  # noqa:F401
from pathlib import Path
from datetime import timedelta
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from flask_migrate import upgrade
from sqlalchemy import text
from test_stock import setup, receive, line, product, master, balance, doc_data, create, action, op
from test_batches import tracked, lot, day
from test_purchases import new, action_po, accept, order_line
from models import db
from stock_models import StockBalance, StockDocument, StockDocumentLine, StockMovement
from purchase_models import PurchaseOrder, PurchaseReceipt
from supplier_models import SupplierOffer, SupplierOfferOperation
from batch_policy import business_date
from planning import local_utc


def quote(pid,sid,q='1',total='2.00',unit='kg',start=None,end=None,**extra):
    return dict(product_id=pid,supplier_id=sid,input_unit=unit,quantity=q,total=total,
        valid_from=start or day(),valid_until=end or day(5),lead_days=None,reference='Synthetic quote',terms='Only this lot',**extra)


def offer(client,t,payload,key=None):
    return op(client,t,'/api/suppliers/offers',payload,key)


def withdraw(client,t,ident,key=None,revision=0):
    return op(client,t,f'/api/suppliers/offers/{ident}/withdraw',dict(revision=revision,reason='New terms'),key)


def comparison(client,pid,q=None):
    params={'product_id':pid}
    if q is not None:params['quantity']=q
    r=client.get('/api/suppliers/offers',query_string=params)
    assert r.status_code==200,r.json
    return r.json


def prices(client,pid,supplier=None,days=30):
    params={'product_id':pid,'days':days}
    if supplier:params['supplier_id']=supplier
    result=client.get('/api/suppliers/history',query_string=params)
    assert result.status_code==200,result.json
    return result.json


def metrics(client,days=30):
    r=client.get('/api/suppliers/performance',query_string={'days':days})
    assert r.status_code==200,r.json
    return r.json


def date_receipt(doc,offset):
    with app.app_context():
        d=db.session.get(StockDocument,doc)
        d.posted_at=local_utc(business_date()+timedelta(days=offset))+timedelta(hours=1)
        db.session.commit()


def set_due(oid,offset):
    with app.app_context():
        p=db.session.get(PurchaseOrder,oid);p.due_on=business_date()+timedelta(days=offset);db.session.commit()


def test_price_history_weighted_rates_actual_only_and_unknown_lines():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    second=master(a,at,'suppliers','Second')
    one=receive(w,wt,main,sup,[line(flour,'1',receipt_cost='20.00')]);date_receipt(one,-2)
    two=receive(w,wt,main,sup,[line(flour,'500','g',receipt_cost='15.00')]);date_receipt(two,-1)
    # This draft must never contribute prices.
    assert create(w,wt,doc_data('receipt',target=main,supplier=sup,lines=[line(flour,'9',receipt_cost='0')])).status_code==200
    # Planned prices aren't actual costs. A fully unpriced receipt remains unknown.
    oid=new(m,mt,main,second,[order_line(flour,'1','2.50')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    assert accept(w,wt,oid,1,'Unknown price',[line(flour,'1')]).status_code==200
    report=prices(m,flour)
    assert len(report['rows'])==3
    s=next(x for x in report['suppliers'] if x['supplier_id']==sup)
    assert (s['quantity'],s['known_quantity'],s['known_amount'],s['unit_price'])==('1.5','1.5','35.00','23.33')
    assert (s['latest_price'],s['previous_price'],s['delta'],s['change_percent'],s['price_increased'])==('30.00','20.00','10.00','50.00',True)
    unknown=next(x for x in report['suppliers'] if x['supplier_id']==second)
    assert unknown['unit_price'] is None and unknown['known_amount'] is None and unknown['unknown_quantity']=='1'
    assert len(prices(m,flour,sup,1)['rows'])==0
    # Mixed-price multi-lot receipt: known portion must not be the full price.
    tracked(a,at,flour)
    three=receive(w,wt,main,sup,[lot(flour,'1','Known',5,'0'),lot(flour,'1','Unknown',5,None)])
    report=prices(m,flour,sup)
    latest=report['rows'][0]
    assert latest['document_id']==three and latest['unit_price'] is None and latest['known_unit_price']=='0.00'
    assert latest['known_amount']=='0.00' and latest['total_amount'] is None and latest['unknown_quantity']=='1'
    s=report['suppliers'][0]
    assert s['unit_price'] is None and s['known_unit_price']=='14.00' and s['latest_price'] is None and s['delta'] is None
    assert s['known_amount']=='35.00' and s['quantity']=='3.5' and s['known_quantity']=='2.5'
    assert balance(w,main,flour)['quantity']=='4.5'
    # Formula-safe CSV; historical data never rewritten by reads.
    weird=product(a,at,'=Synthetic','E-FORMULA','pcs','0')
    supplier=master(a,at,'suppliers','=Synthetic vendor')
    receive(w,wt,main,supplier,[line(weird,'2','pcs',receipt_cost='0')])
    exported=m.get('/api/suppliers/history/export.csv',query_string={'product_id':weird})
    assert exported.status_code==200 and "'=Synthetic vendor" in exported.get_data(as_text=True)
    with app.app_context():assert SupplierOffer.query.count()==0 and StockMovement.query.count()==6


def test_quotes_exact_quantity_comparison_and_immutable_audit():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    second=master(a,at,'suppliers','Second')
    payload=quote(flour,sup,'1000','8','g')
    key=str(uuid.uuid4());first=offer(m,mt,payload,key)
    assert first.status_code==200,first.json
    one=first.json['offer_id']
    assert offer(m,mt,payload,key).json['replayed']
    assert offer(a,at,payload,key).status_code==409
    assert offer(m,mt,{**payload,'total':'7'},key).status_code==409
    two=offer(m,mt,quote(flour,second,'1','6')).json['offer_id']
    big=offer(m,mt,quote(flour,sup,'10','30')).json['offer_id']
    expired=offer(m,mt,quote(flour,sup,'1','0',start=day(-2),end=day(-1))).json['offer_id']
    future=offer(m,mt,quote(flour,sup,'1','1',start=day(1),end=day(2))).json['offer_id']
    data=comparison(m,flour,'1')
    by={r['id']:r for r in data['rows']}
    assert data['exact_offer_count']==2 and by[two]['best'] and not by[one]['best']
    assert by[big]['unit_price']=='3.00' and not by[big]['best'] and by[big]['exact_quantity'] is False
    assert by[expired]['status']=='expired' and by[future]['status']=='future'
    assert not any(r['best'] for r in comparison(m,flour)['rows'])
    assert comparison(m,flour,'0.5')['exact_offer_count']==0
    bad=(dict(quantity='0'),dict(quantity='1.1',input_unit='g'),dict(input_unit='l'),dict(total=None),dict(total='1.111'),
        dict(valid_from=day(3),valid_until=day(1)),dict(lead_days=True),dict(reference=''),dict(product_id=True),dict(supplier_id=999))
    for changes in bad:
        assert offer(m,mt,{**payload,**changes}).status_code in (400,409),changes
    assert offer(w,wt,payload).status_code==403
    assert m.post('/api/suppliers/offers',json=payload).status_code==400
    revoke_key=str(uuid.uuid4())
    assert withdraw(m,mt,two,revoke_key).status_code==200
    assert withdraw(m,mt,two,revoke_key).json['replayed']
    assert withdraw(m,mt,two,revision=1).status_code==409
    current={r['id']:r for r in comparison(m,flour,'1')['rows']}
    assert current[two]['status']=='withdrawn' and current[two]['withdrawn_by']=='manager' and current[one]['best']
    assert staff_post(a,at,f'/api/stock/suppliers/{sup}',dict(name='Supplier',active=False,revision=0)).status_code==200
    assert not any(r['best'] for r in comparison(m,flour,'1')['rows'])
    assert offer(m,mt,payload).status_code==409
    assert balance(w,main,flour)['quantity']=='0'
    with app.app_context():
        assert SupplierOffer.query.count()==5 and SupplierOfferOperation.query.count()==6
        assert StockDocument.query.count()==0 and StockMovement.query.count()==0 and PurchaseOrder.query.count()==0


def test_performance_actual_receipt_dates_shortage_pending_and_reconciliation():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    second=master(a,at,'suppliers','Second')
    def approved(items=None,supplier=sup):
        oid=new(m,mt,main,supplier,items or [order_line(flour,'2')])
        assert action_po(m,mt,oid,'approve',0).status_code==200
        return oid
    # Multiple goods, two receipts accepted by the planned date.
    on=approved([order_line(flour,'2'),order_line(milk,'1')])
    r=accept(w,wt,on,1,'A',[line(flour,'1'),line(milk,'1','l')]);assert r.status_code==200,r.json
    date_receipt(r.json['document_id'],-3)
    r=accept(w,wt,on,2,'B',[line(flour,'1')]);assert r.status_code==200,r.json
    date_receipt(r.json['document_id'],-2);set_due(on,-2)
    late=approved();r=accept(w,wt,late,1,'L',[line(flour,'2')]);assert r.status_code==200
    date_receipt(r.json['document_id'],-1);set_due(late,-2)
    short=approved();r=accept(w,wt,short,1,'SHORT',[line(flour,'1')]);assert r.status_code==200
    assert action_po(m,mt,short,'close',2).status_code==200;set_due(short,-1)
    late_open=approved();set_due(late_open,-1)
    waiting=approved();set_due(waiting,0)
    cancelled=approved();assert action_po(m,mt,cancelled,'cancel',1).status_code==200;set_due(cancelled,-1)
    # Draft and unrelated manual receipt aren't evidence of on-time fulfilment.
    new(m,mt,main,sup,[order_line(flour,'1')]);receive(w,wt,main,sup,[line(flour,'2',receipt_cost='3')])
    inconsistent=approved(supplier=second);set_due(inconsistent,-1)
    with app.app_context():
        order=db.session.get(PurchaseOrder,inconsistent);order.lines[0].received_base=1000;db.session.commit()
    report=metrics(m)
    s=next(x for x in report['suppliers'] if x['supplier_id']==sup)
    assert (s['orders'],s['on_time'],s['late_received'],s['closed_short'],s['overdue_open'],s['pending'],s['unknown'])==(5,1,1,1,1,1,0)
    assert s['evaluated']==4 and s['on_time_percent']=='25.00'
    unknown=next(x for x in report['suppliers'] if x['supplier_id']==second)
    assert unknown['unknown']==1 and unknown['on_time_percent'] is None
    row=next(x for x in report['orders'] if x['order_id']==short)
    assert row['short_lines'][0]['ordered']=='2' and row['short_lines'][0]['received']=='1'
    assert len(metrics(m,1)['orders'])==1


def test_manager_only_pages_apis_filters_and_form_submission():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    guest=app.test_client()
    for path in ('/api/suppliers/history','/api/suppliers/offers','/api/suppliers/performance','/api/suppliers/history/export.csv'):
        path+='?product_id='+str(flour)
        assert guest.get(path).status_code==401 and w.get(path).status_code==403
    assert w.get('/suppliers').status_code==403 and guest.get('/suppliers').status_code==302
    assert m.get('/suppliers').status_code==200 and m.get('/suppliers').headers['Cache-Control']=='no-store'
    assert m.get('/api/suppliers/history?product_id=999').status_code==404
    assert m.get('/api/suppliers/history?product_id=1&days=999').status_code==400
    assert m.get('/api/suppliers/offers?product_id=1&quantity=0.0001').status_code==400
    payload=quote(flour,sup);payload.update(csrf_token=mt,request_key=str(uuid.uuid4()),lead_days='')
    result=m.post('/suppliers/offers',data=payload,follow_redirects=True)
    assert result.status_code==200 and 'Synthetic quote' in result.get_data(as_text=True)
    with app.app_context():assert SupplierOffer.query.count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='real PostgreSQL row lock')
def test_competing_withdrawals_and_same_key_replay():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    ident=offer(m,mt,quote(flour,sup)).json['offer_id']
    def send(key):
        c,t=login('manager');r=withdraw(c,t,ident,key);return r.status_code,r.json
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,[str(uuid.uuid4()),str(uuid.uuid4())]))
    assert sorted(status for status,_ in results)==[200,409]
    ident=offer(m,mt,quote(flour,sup)).json['offer_id'];key=str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,[key,key]))
    assert [status for status,_ in results]==[200,200]
    assert sorted(result['replayed'] for _,result in results)==[False,True]


def test_migration_adds_supplier_offers_without_inventing_history():
    with app.app_context():
        db.drop_all()
        root=str(Path(__file__).resolve().parents[1]/'migrations')
        upgrade(directory=root,revision='20261227_purchases')
        db.session.execute(text("INSERT INTO stock_suppliers(id,name,name_key,active,revision) VALUES(88,'Legacy','legacy',true,0)"))
        db.session.commit()
        upgrade(directory=root)
        assert SupplierOffer.query.count()==0 and SupplierOfferOperation.query.count()==0
        assert db.session.execute(text('SELECT name FROM stock_suppliers WHERE id=88')).scalar_one()=='Legacy'
