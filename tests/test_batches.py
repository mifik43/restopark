"""Real stock posting and KDS regressions for physical lots."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import uuid

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from batch_policy import business_date
from models import db,Order
from stock_models import StockBalance, StockDocument, StockDocumentLine, StockMovement
from cost_models import StockCostLayer, StockCostAllocation
from recipe_models import RecipeConsumption
from test_foundation import app, database, login, staff_post, token, uri, TEST_HASH  # noqa:F401
from test_stock import setup, receive, line, balance, doc_data, create, action, detail, master, product
from test_costs import cost_balance
from test_recipes import recipe, order_item
from test_pos import setup_hall, open_table, staff_order
from test_kds import mod_line, move


def day(offset=0):
    with app.app_context():return (business_date()+timedelta(days=offset)).isoformat()


def batch_rows(client,wh=None,product_id=None,state='all'):
    params={'state':state}
    if wh:params['warehouse_id']=wh
    if product_id:params['product_id']=product_id
    response=client.get('/api/stock/batches',query_string=params)
    assert response.status_code==200,response.json
    return response.json


def get_batch(client,code,wh):
    return next(b for b in batch_rows(client,wh)['batches'] if b['batch_code']==code)


def tracked(client,t,product_id,active=True):
    p=next(x for x in client.get('/api/stock/catalog').json['products'] if x['id']==product_id)
    response=staff_post(client,t,f'/api/stock/products/{product_id}',{
        'sku':p['sku'],'name':p['name'],'base_unit':p['base_unit'],'minimum_quantity':p['minimum_quantity'],
        'active':True,'revision':p['revision'],'expiry_required':active})
    assert response.status_code==200,response.json


def lot(product_id,qty,code,expiry,price='10.00',unit='kg'):
    return line(product_id,qty,unit,batch_code=code,manufactured_on=day(-4),expires_on=day(expiry),receipt_cost=price)


def test_receipt_multiple_lots_validation_and_no_fabricated_date():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=setup()
    # Existing untracked material remains explicitly unknown, not invented.
    receive(warehouse,w,main,supplier,[line(flour,'2',receipt_cost='8')])
    legacy=batch_rows(warehouse,main,flour,'unknown')['batches'][0]
    assert legacy['expires_on'] is None and legacy['batch_code'] is None and legacy['usable']
    tracked(admin,a,flour)
    assert not batch_rows(warehouse,main,flour,'unknown')['batches'][0]['usable']
    for bad in [line(flour,'1'),line(flour,'1',batch_code='A'),
                line(flour,'1',expires_on=day(4)),line(flour,'1',batch_code='A',expires_on='2026-02-31'),
                line(flour,'1',batch_code='A',manufactured_on=day(1),expires_on=day(2)),
                line(flour,'1',batch_code='A',manufactured_on=day(-1),expires_on=day(-2))]:
        assert create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[bad])).status_code==400
    assert create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[lot(flour,'1','DUP',3),lot(flour,'1','dup',4)])).status_code==400
    d=receive(warehouse,w,main,supplier,[lot(flour,'1','EARLY',0,'9'),lot(flour,'2','LATER',12,'20'),lot(flour,'0.5','EXPIRED',-1,'5')])
    rows=batch_rows(warehouse,main,flour)
    assert rows['counts']==dict(expired=1,soon=1,fresh=1,unknown=1)
    summary=warehouse.get('/api/stock/batches?summary=1&warehouse_id='+str(main)).json
    assert summary['counts']==rows['counts'] and summary['required_without_expiry']==1 and summary['batches']==[]
    assert len(batch_rows(warehouse,main,flour,'unknown_required')['batches'])==1
    assert get_batch(warehouse,'EARLY',main)['usable'] # inclusive last day
    expired=get_batch(warehouse,'EXPIRED',main)
    assert expired['receipt_document_id']==d and expired['supplier_name']=='Supplier' and not expired['usable']
    b=balance(warehouse,main,flour)
    assert (b['quantity'],b['usable_quantity'],b['expired_quantity'],b['unknown_expiry_quantity'])==('5.5','3','0.5','2')
    assert len(detail(warehouse,d)['document']['lines'])==3
    with app.app_context():
        assert StockDocumentLine.query.filter_by(document_id=d).count()==3
        assert StockCostLayer.query.count()==4
    guest=app.test_client();cashier,c=login('cashier');kitchen,k=login('kitchen')
    assert guest.get('/api/stock/batches').status_code==401
    assert cashier.get('/api/stock/batches').status_code==403 and kitchen.get('/api/stock/batches').status_code==403
    assert warehouse.get('/api/stock/batches?state=bad').status_code==400


def test_fefo_transfer_trace_provenance_and_exact_expired_writeoff():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=setup()
    older=receive(warehouse,w,main,supplier,[lot(flour,'2','LONG',15,'20')])
    shorter=receive(warehouse,w,main,supplier,[lot(flour,'3','SHORT',2,'1.00')])
    expired=receive(warehouse,w,main,supplier,[lot(flour,'1','OLD',-1,'13')])
    row=get_batch(warehouse,'SHORT',main);old=get_batch(warehouse,'OLD',main)
    tx=create(warehouse,w,doc_data('transfer',source=main,target=prep,lines=[line(flour,'2')])).json['document_id']
    assert action(warehouse,w,tx,'post').status_code==200
    dst=get_batch(warehouse,'SHORT',prep)
    assert dst['source_layer_id']==row['id'] and dst['receipt_movement_id']==row['receipt_movement_id']
    assert dst['expires_on']==row['expires_on'] and dst['receipt_document_id']==shorter
    trace=warehouse.get(f"/api/stock/batches/{row['id']}/trace").json
    assert {x['warehouse_id'] for x in trace['related']}=={main,prep}
    assert trace['allocations'][0]['document_id']==tx
    assert cost_balance(admin,prep,flour)['total_cost_kopecks']==66
    assert get_batch(warehouse,'LONG',main)['remaining_quantity']=='2'
    assert get_batch(warehouse,'OLD',main)['remaining_quantity']=='1'
    # Untargeted loss cannot silently assign a physical batch.
    wo=create(warehouse,w,doc_data('writeoff',source=main,lines=[line(flour,'1')])).json['document_id']
    assert action(manager,m,wo,'post').status_code==409
    target=line(flour,'1',target_layer_id=old['id'],target_layer_revision=old['revision'])
    doc=create(warehouse,w,doc_data('writeoff',source=main,lines=[target])).json['document_id']
    assert action(warehouse,w,doc,'post').status_code==403
    key=str(uuid.uuid4());assert action(manager,m,doc,'post',key=key).status_code==200
    assert action(manager,m,doc,'post',key=key).json['replayed']
    d=detail(warehouse,doc)
    assert d['valuation_movements'][0]['cost_kopecks']==1300
    assert d['batch_movements'][0]['batch_code']=='OLD'
    assert batch_rows(warehouse,main,flour,'expired')['counts']['expired']==0
    trace=warehouse.get(f"/api/stock/batches/{old['id']}/trace").json
    assert trace['batch']['remaining_quantity']=='0' and trace['allocations'][0]['document_id']==doc
    # Foreign physical location/forged target rejected.
    assert create(warehouse,w,doc_data('writeoff',source=main,lines=[line(flour,'1',target_layer_id=dst['id'],target_layer_revision=dst['revision'])])).status_code==409
    with app.app_context():
        assert StockCostAllocation.query.count()==2
        assert sum(l.remaining_cost_kopecks for l in StockCostLayer.query)==2100
        assert sum(b.quantity_base for b in StockBalance.query)==5000


def test_kitchen_cannot_consume_expired_or_undated_required_stock_and_cost_is_traceable():
    admin,a,_,tables=setup_hall();warehouse,w=login('warehouse');manager,m=login('manager');kitchen,k=login('kitchen');waiter,wt=login('waiter')
    main=master(admin,a,'warehouses','Main');supplier=master(admin,a,'suppliers','Supplier');flour=product(admin,a)
    receive(warehouse,w,main,supplier,[line(flour,'1',receipt_cost='4')]);tracked(admin,a,flour)
    receive(warehouse,w,main,supplier,[lot(flour,'1','BAD',-1,'8')]);recipe(manager,m,main,flour,'200','180')
    visit=open_table(admin,a,tables[0]);oid=staff_order(waiter,wt,visit,cart=[mod_line(1,1,[])]).json['order_id'];item=order_item(oid)
    r=move(kitchen,k,oid,item['id'],'cooking');assert r.status_code==409,r.json
    assert order_item(oid)['status']=='confirmed' and order_item(oid)['recipe_state']=='planned'
    with app.app_context(): assert RecipeConsumption.query.count()==0 and StockDocument.query.filter_by(origin='recipe').count()==0
    # Two dated lots: the newer one expires first and is consumed instead.
    receive(warehouse,w,main,supplier,[lot(flour,'0.2','LATE',10,'20')])
    receipt=receive(warehouse,w,main,supplier,[lot(flour,'0.2','FIRST',0,'11')])
    assert move(kitchen,k,oid,item['id'],'cooking').status_code==200
    assert move(kitchen,k,oid,item['id'],'cooking').status_code==200
    cooked=order_item(oid)
    with app.app_context():
        assert RecipeConsumption.query.one().actual_cost_kopecks==1100
        assert StockDocument.query.filter_by(origin='recipe').count()==1
    d=detail(warehouse,cooked['consumption_document_id'])
    assert d['batch_movements'][0]['batch_code']=='FIRST'
    assert balance(warehouse,main,flour)['usable_quantity']=='0.2'
    assert balance(warehouse,main,flour)['quantity']=='2.2'
    consumed=warehouse.get(f"/api/stock/batches/{d['batch_movements'][0]['layer_id']}/trace").json
    assert consumed['batch']['receipt_document_id']==receipt and consumed['batch']['remaining_quantity']=='0'
    assert consumed['allocations'][0]['origin']=='recipe'


def test_stale_batch_revision_and_inventory_shortage_do_not_change_stock():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=setup()
    receive(warehouse,w,main,supplier,[lot(flour,'2','X',2)])
    b=get_batch(warehouse,'X',main)
    draft=create(warehouse,w,doc_data('writeoff',source=main,lines=[line(flour,'1',target_layer_id=b['id'],target_layer_revision=b['revision'])])).json['document_id']
    tx=create(warehouse,w,doc_data('transfer',source=main,target=prep,lines=[line(flour,'0.5')])).json['document_id']
    assert action(warehouse,w,tx,'post').status_code==200
    assert action(manager,m,draft,'post').status_code==409
    assert detail(warehouse,draft)['document']['status']=='draft'
    current=balance(warehouse,main,flour)
    inv=create(manager,m,doc_data('inventory',target=main,lines=[line(flour,'0.5',expected_revision=current['revision'])])).json['document_id']
    assert action(manager,m,inv,'post').status_code==409
    assert balance(warehouse,main,flour)['quantity']=='1.5'
    # When all remaining stock is expired or untracked-for-expiry normal transfers fail.
    tracked(admin,a,milk)
    receive(warehouse,w,main,supplier,[lot(milk,'1','M',-1,unit='l')])
    tx2=create(warehouse,w,doc_data('transfer',source=main,target=prep,lines=[line(milk,'1','l')])).json['document_id']
    assert action(warehouse,w,tx2,'post').status_code==409
    assert balance(warehouse,prep,milk)['quantity']=='0'


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_two_concurrent_physical_disposals_of_same_revision_only_one_post():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=setup()
    receive(warehouse,w,main,supplier,[lot(eggs,'3','EX',-1,price='1',unit='pcs')])
    b=get_batch(warehouse,'EX',main);cookie=manager.get_cookie('session').value
    payload=doc_data('writeoff',source=main,lines=[line(eggs,'2','pcs',target_layer_id=b['id'],target_layer_revision=b['revision'])])
    docs=[create(warehouse,w,payload).json['document_id'] for _ in range(2)]
    def send(did):
        client=app.test_client();client.set_cookie('session',cookie);return action(client,m,did,'post')
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(send,docs))
    assert sorted(r.status_code for r in rs)==[200,409]
    assert get_batch(warehouse,'EX',main)['remaining_quantity']=='1'
    assert cost_balance(admin,main,eggs)['total_cost_kopecks']==34


def test_calendar_boundary_uses_restaurant_timezone():
    with app.app_context():
        old=app.config['RESTAURANT_TIMEZONE']
        try:
            app.config['RESTAURANT_TIMEZONE']='Europe/Moscow'
            assert business_date(datetime(2026,1,1,20,59,tzinfo=timezone.utc)).isoformat()=='2026-01-01'
            assert business_date(datetime(2026,1,1,21,0,tzinfo=timezone.utc)).isoformat()=='2026-01-02'
        finally:app.config['RESTAURANT_TIMEZONE']=old


def test_upgrade_existing_fifo_layer_keeps_date_unknown_and_cost():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_costs')
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active) VALUES(10,'Main','main',true)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,active) VALUES(10,'F','f','Flour','kg',true)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,2000,1)"))
        db.session.execute(text("INSERT INTO stock_cost_layers(id,warehouse_id,product_id,origin,original_quantity_base,remaining_quantity_base,original_cost_kopecks,remaining_cost_kopecks,created_at) VALUES(10,10,10,'opening',2000,2000,420,420,CURRENT_TIMESTAMP)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        layer=db.session.get(StockCostLayer,10)
        assert layer.remaining_quantity_base==2000 and layer.remaining_cost_kopecks==420
        assert layer.batch_code is None and layer.expires_on is None and layer.receipt_movement_id is None
