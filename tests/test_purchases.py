"""Supplier order planning, exact partial receipts, access and rollback."""
from test_foundation import app, database, login, token, uri, TEST_HASH, staff_post  # noqa:F401
from pathlib import Path
from datetime import timedelta
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from flask_migrate import upgrade
from sqlalchemy import text
from test_stock import setup, receive, line, product, balance, doc_data, create, action, detail, op
from test_batches import tracked, lot, day, get_batch
from test_costs import cost_balance
from models import db
from purchase_models import PurchaseOrder,PurchaseLine,PurchaseReceipt,PurchaseOperation
from stock_models import StockBalance,StockDocument,StockMovement
from cost_models import StockCostLayer


def order_line(pid,q,cost=None):return dict(product_id=pid,quantity=q,planned_cost=cost)


def order_body(wh,sup,items,due=None):
    return dict(warehouse_id=wh,supplier_id=sup,due_on=due or day(2),lines=items,reason='Planned synthetic delivery')


def new(client,t,wh,sup,items,key=None,due=None):
    r=op(client,t,'/api/purchases/orders',order_body(wh,sup,items,due),key);assert r.status_code==200,r.json
    return r.json['order_id']


def action_po(client,t,oid,action,revision,key=None,**extra):
    return op(client,t,f'/api/purchases/orders/{oid}/{action}',dict(revision=revision,reason='Confirmed synthetic operation',**extra),key)


def get_order(client,oid):
    r=client.get(f'/api/purchases/orders/{oid}');assert r.status_code==200,r.json;return r.json


def accept(client,t,oid,revision,ref,lines,key=None):
    return action_po(client,t,oid,'receive',revision,key,reference=ref,lines=lines)


def need(client,wh,pid):
    r=client.get('/api/purchases/needs',query_string={'warehouse_id':wh});assert r.status_code==200,r.json
    return next(x for x in r.json['rows'] if x['product_id']==pid)


def test_need_uses_usable_and_approved_inbound_not_drafts_or_other_warehouses():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    # Flour minimum 1 kg; 0.6 kg fresh, 2 kg expired, 1 kg undated required.
    tracked(a,at,flour)
    receive(w,wt,main,sup,[lot(flour,'0.6','FRESH',5,'10'),lot(flour,'2','EXPIRED',-1,'3')])
    # Existing unknown expiry for a different product is allowed until tracked.
    assert need(m,main,flour)['usable_quantity']=='0.6'
    assert need(m,main,flour)['deficit_quantity']=='0.4'
    draft=new(m,mt,main,sup,[order_line(flour,'0.2')]);other=new(m,mt,prep,sup,[order_line(flour,'2')])
    assert need(m,main,flour)['suggested_quantity']=='0.4'
    assert action_po(m,mt,other,'approve',0).status_code==200
    assert need(m,main,flour)['expected_quantity']=='0'
    assert action_po(m,mt,draft,'approve',0).status_code==200
    row=need(m,main,flour);assert row['expected_quantity']=='0.2' and row['suggested_quantity']=='0.2'
    # Simulate clock passing the due date without inventing a delivery.
    with app.app_context():
        o=db.session.get(PurchaseOrder,draft);o.due_on=o.due_on-timedelta(days=5);db.session.commit()
    assert get_order(m,draft)['order']['overdue']
    assert need(m,main,flour)['overdue_quantity']=='0.2'
    # Unreconciled physical stock never becomes a recommendation.
    with app.app_context():
        b=db.session.get(StockBalance,(main,flour));b.quantity_base+=1;db.session.commit()
    assert need(m,main,flour)['suggested_quantity'] is None
    assert action_po(m,mt,draft,'cancel',1).status_code==200
    assert need(m,main,flour)['expected_quantity']=='0'


def test_partial_acceptance_exact_cost_multiple_lots_receipt_links_and_completion():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    tracked(a,at,flour)
    oid=new(m,mt,main,sup,[order_line(flour,'2','99.99'),order_line(milk,'1','15')]);assert balance(w,main,flour)['quantity']=='0'
    assert action_po(m,mt,oid,'approve',0).status_code==200
    # Planned prices are not copied. Different actual lot prices, including unknown.
    items=[lot(flour,'0.3','LOT-A',5,'10.01'),lot(flour,'0.7','LOT-B',9,None)]
    key=str(uuid.uuid4());r=accept(w,wt,oid,1,'Invoice 1',items,key);assert r.status_code==200,r.json
    did=r.json['document_id'];assert not r.json['replayed']
    assert accept(w,wt,oid,1,'Invoice 1',items,key).json['replayed']
    assert accept(w,wt,oid,1,'Invoice modified',items,key).status_code==409
    assert accept(m,mt,oid,1,'Invoice 1',items,key).status_code==409
    o=get_order(w,oid)
    assert o['order']['status']=='partial' and o['order']['revision']==2 and o['order']['planned_cost_kopecks']==11499
    assert o['known_actual_cost_kopecks']==1001 and o['actual_cost_kopecks'] is None
    flour_line=next(l for l in o['order']['lines'] if l['product_id']==flour)
    assert (flour_line['received'],flour_line['remaining'])==('1','1')
    assert balance(w,main,flour)['quantity']=='1' and cost_balance(a,main,flour)['total_cost_kopecks'] is None
    assert get_batch(w,'LOT-A',main)['receipt_document_id']==did
    sd=detail(w,did);assert sd['purchase_order_id']==oid and sd['document']['type']=='receipt' and sd['document']['status']=='posted'
    assert accept(w,wt,oid,2,'invoice 1',[lot(flour,'1','NEW',5,'2')]).status_code==409
    assert accept(w,wt,oid,2,'Invoice 2',[lot(flour,'1.1','NEW',5,'2')]).status_code==409
    assert action(w,wt,did,'void',revision=1).status_code==409
    r=accept(w,wt,oid,2,'Invoice 2',[lot(flour,'1','NEW',5,'2'),line(milk,'1','l',receipt_cost='0')]);assert r.status_code==200,r.json
    final=get_order(m,oid);assert final['order']['status']=='received' and final['order']['closed_by']=='warehouse'
    assert final['known_actual_cost_kopecks']==1201 and final['actual_cost_kopecks'] is None
    assert balance(w,main,flour)['quantity']=='2' and balance(w,main,milk)['quantity']=='1'
    assert accept(w,wt,oid,3,'Invoice 3',[lot(flour,'1','EXTRA',5,'3')]).status_code==409
    assert need(w,main,flour)['expected_quantity']=='0'
    with app.app_context():
        assert PurchaseReceipt.query.count()==2 and StockDocument.query.filter_by(doc_type='receipt').count()==2
        assert StockMovement.query.count()==4 and PurchaseOperation.query.count()==4


def test_roles_draft_edit_stale_revision_cancel_and_short_close():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    guest=app.test_client();cashier,c=login('cashier');kitchen,k=login('kitchen')
    assert guest.get('/api/purchases/catalog').status_code==401 and cashier.get('/purchases').status_code==403
    assert kitchen.get('/api/purchases/orders').status_code==403 and w.get('/purchases').headers['Cache-Control']=='no-store'
    payload=order_body(main,sup,[order_line(flour,'1')])
    assert op(w,wt,'/api/purchases/orders',payload).status_code==403
    assert m.post('/api/purchases/orders',json=payload).status_code==400
    key=str(uuid.uuid4());oid=new(m,mt,main,sup,[order_line(flour,'1')],key)
    assert op(m,mt,'/api/purchases/orders',payload,key).json['replayed']
    assert accept(w,wt,oid,0,'Invoice 0',[line(flour,'1')]).status_code==409
    edited=order_body(prep,sup,[order_line(flour,'3','30')]);edited['revision']=0
    assert op(m,mt,f'/api/purchases/orders/{oid}/edit',edited).status_code==200
    assert op(m,mt,f'/api/purchases/orders/{oid}/edit',edited).status_code==409
    assert action_po(w,wt,oid,'approve',1).status_code==403
    assert action_po(m,mt,oid,'approve',0).status_code==409
    assert action_po(m,mt,oid,'approve',1).status_code==200
    assert op(m,mt,f'/api/purchases/orders/{oid}/edit',{**edited,'revision':2}).status_code==409
    assert action_po(m,mt,oid,'close',2).status_code==409
    assert accept(w,wt,oid,2,'Invoice 1',[line(flour,'1',receipt_cost='7')]).status_code==200
    assert action_po(m,mt,oid,'cancel',3).status_code==409
    assert action_po(w,wt,oid,'close',3).status_code==403
    assert action_po(m,mt,oid,'close',3).status_code==200
    d=get_order(w,oid);assert d['order']['status']=='closed' and d['order']['lines'][0]['remaining']=='2'
    assert d['actual_cost_kopecks']==700 and d['order']['closed_by']=='manager'
    assert balance(w,prep,flour)['quantity']=='1' and balance(w,main,flour)['quantity']=='0'
    assert need(w,prep,flour)['expected_quantity']=='0'
    audit=next(x for x in d['operations'] if x['type']=='edit');assert audit['detail']['before']['warehouse_id']==main
    draft=new(m,mt,main,sup,[order_line(flour,'1')]);assert action_po(m,mt,draft,'cancel',0).status_code==200
    assert action_po(m,mt,draft,'approve',1).status_code==409


def test_receipt_rejects_bad_lots_overdelivery_and_rollback_on_stock_discrepancy():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    tracked(a,at,flour)
    for bad in ([order_line(flour,'0')],[order_line(flour,1.2)],[order_line(eggs,'0.5')],
                [order_line(flour,'1'),order_line(flour,'2')],[order_line(flour,'1','1.001')]):
        assert op(m,mt,'/api/purchases/orders',order_body(main,sup,bad)).status_code==400
    assert op(m,mt,'/api/purchases/orders',order_body(main,sup,[order_line(flour,'1')],day(-1))).status_code==400
    oid=new(m,mt,main,sup,[order_line(flour,'1'),order_line(milk,'1')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    for bad,status in [([line(eggs,'1','pcs')],400),([line(flour,'1')],400),([lot(flour,'1.1','EXTRA',3)],409),
                       ([lot(flour,'0.3','DUP',3),lot(flour,'0.4','dup',3)],400),
                       ([lot(flour,'1','X',3),line(milk,'1','kg')],400)]:
        r=accept(w,wt,oid,1,'Invoice bad',bad);assert r.status_code==status,r.json
    # Introduce a synthetic layer discrepancy for the second ingredient. The
    # first receipt movement is rolled back with the entire delivery.
    with app.app_context():
        db.session.add(StockBalance(warehouse_id=main,product_id=milk,quantity_base=1,revision=1));db.session.commit()
    r=accept(w,wt,oid,1,'Rollback',[lot(flour,'1','VALID',3),line(milk,'1','l')]);assert r.status_code==409,r.json
    assert balance(w,main,flour)['quantity']=='0' and get_order(w,oid)['order']['status']=='approved'
    with app.app_context():assert PurchaseReceipt.query.count()==0 and StockDocument.query.count()==0 and StockCostLayer.query.count()==0


def test_export_formula_safety_and_known_zero_receipt_cost():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    weird=product(a,at,'=Synthetic','E-FORMULA','pcs','0')
    oid=new(m,mt,main,sup,[order_line(weird,'2','0')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    res=w.get('/api/purchases/orders/'+str(oid)+'/export.csv');assert res.status_code==200 and "'=Synthetic" in res.get_data(as_text=True)
    assert accept(w,wt,oid,1,'Zero invoice',[line(weird,'2','pcs',receipt_cost='0')]).status_code==200
    assert get_order(w,oid)['actual_cost_kopecks']==0 and cost_balance(a,main,weird)['total_cost_kopecks']==0
    guest=app.test_client();assert guest.get('/api/purchases/orders/'+str(oid)+'/export.csv').status_code==401


@pytest.mark.skipif(uri=='sqlite://',reason='real PostgreSQL row lock')
def test_competing_receipts_cannot_overreceive_and_same_uuid_replays():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    oid=new(m,mt,main,sup,[order_line(flour,'3')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    def send(args):
        rev,ref,key,q=args;client,t=login('warehouse');r=accept(client,t,oid,rev,ref,[line(flour,q)],key);return r.status_code,r.json
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,[(1,'A',str(uuid.uuid4()),'2'),(1,'B',str(uuid.uuid4()),'2')]))
    assert sorted(code for code,_ in results)==[200,409],results
    key=str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs=list(pool.map(send,[(2,'C',key,'1'),(2,'C',key,'1')]))
    assert [code for code,_ in outputs]==[200,200] and sorted(r['replayed'] for _,r in outputs)==[False,True]
    assert balance(w,main,flour)['quantity']=='3' and get_order(m,oid)['order']['status']=='received'
    with app.app_context():assert PurchaseReceipt.query.count()==2


def test_upgrade_preserves_preexisting_stock_and_creates_empty_purchases():
    with app.app_context():
        db.drop_all()
        upgrade(directory=str(Path(__file__).resolve().parents[1]/'migrations'),revision='20261227_production')
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active,revision) VALUES(10,'Old','old',true,0)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,minimum_base,active,revision,expiry_required) VALUES(10,'OLD','old','Old flour','kg',0,true,0,false)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,2000,1)"))
        db.session.execute(text("INSERT INTO stock_cost_layers(id,warehouse_id,product_id,origin,original_quantity_base,remaining_quantity_base,original_cost_kopecks,remaining_cost_kopecks,created_at,revision) VALUES(10,10,10,'opening',2000,2000,421,421,CURRENT_TIMESTAMP,0)"))
        db.session.commit()
        upgrade(directory=str(Path(__file__).resolve().parents[1]/'migrations'))
        assert db.session.get(StockBalance,(10,10)).quantity_base==2000
        assert db.session.get(StockCostLayer,10).remaining_cost_kopecks==421
        assert PurchaseOrder.query.count()==0 and PurchaseReceipt.query.count()==0

def test_open_purchase_prevents_disabling_required_catalog_and_cost_variance():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    oid=new(m,mt,main,sup,[order_line(flour,'1','10')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    catalog=a.get('/api/stock/catalog').json
    prod=next(p for p in catalog['products'] if p['id']==flour)
    product_data=dict(sku=prod['sku'],name=prod['name'],base_unit=prod['base_unit'],minimum_quantity=prod['minimum_quantity'],active=False,revision=prod['revision'])
    assert staff_post(a,at,f'/api/stock/products/{flour}',product_data).status_code==409
    for kind,ref,records in [('warehouses',main,catalog['warehouses']),('suppliers',sup,catalog['suppliers'])]:
        rec=next(r for r in records if r['id']==ref)
        assert staff_post(a,at,f'/api/stock/{kind}/{ref}',dict(name=rec['name'],revision=rec['revision'],active=False)).status_code==409
    assert accept(w,wt,oid,1,'Final',[line(flour,'1',receipt_cost='8')]).status_code==200
    record=get_order(m,oid);assert record['cost_variance_kopecks']==-200
    rec=next(r for r in catalog['suppliers'] if r['id']==sup)
    assert staff_post(a,at,f'/api/stock/suppliers/{sup}',dict(name=rec['name'],revision=rec['revision'],active=False)).status_code==200
