"""Synthetic FIFO, exact cents, historical unknown costs and profit reports."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, staff_post, uri, TEST_HASH, cash_payload
from test_stock import setup as stock_setup, receive, line, balance, doc_data, create as stock_create, action as stock_action, detail as stock_detail
from test_recipes import recipe
from test_pos import setup_hall, open_table, staff_order, post
from test_kds import mod_line, add_dish, move
from test_bills import op as bill_op
from models import db, Order, OrderItem
from stock_models import StockBalance, StockDocument, StockMovement, StockOperation
from recipe_models import RecipeConsumption
from cost_models import StockCostLayer, StockCostAllocation, StockCostValuation


def layers(client,ware=None,product=None):
    q=[]
    if ware:q.append('warehouse_id='+str(ware))
    if product:q.append('product_id='+str(product))
    r=client.get('/api/costs/layers?'+'&'.join(q));assert r.status_code==200,r.json;return r.json['layers']


def cost_balance(client,ware,product):
    r=client.get('/api/costs/balances?warehouse_id='+str(ware));assert r.status_code==200,r.json
    return next(b for b in r.json['balances'] if b['product_id']==product)


def value(client,t,layer,amount,key=None,**extra):
    data={'revision':layer['revision'],'remaining_quantity':layer['remaining_quantity'],'cost':amount,'reason':'Verified synthetic document',**extra}
    return post(client,t,f"/api/costs/layers/{layer['id']}/value",data,**{'Idempotency-Key':key or str(uuid.uuid4())})


def transfer(client,t,source,target,items):
    r=stock_create(client,t,doc_data('transfer',source=source,target=target,lines=items));assert r.status_code==200,r.json
    ident=r.json['document_id'];r=stock_action(client,t,ident,'post');assert r.status_code==200,r.json;return ident


def writeoff(client,t,source,items):
    r=stock_create(client,t,doc_data('writeoff',source=source,lines=items));assert r.status_code==200,r.json
    ident=r.json['document_id'];r=stock_action(client,t,ident,'post');assert r.status_code==200,r.json;return ident


def valued_movements(client,doc):return client.get(f'/api/stock/documents/{doc}').json['valuation_movements']


def pay(client,t,oid):return staff_post(client,t,f'/api/order/{oid}/pay',cash_payload(oid))


def report(client):
    r=client.get('/api/costs/report?days=30');assert r.status_code==200,r.json;return r.json


def test_fifo_transfers_unknown_cost_and_exact_rounding():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup()
    known=receive(warehouse,w,main,supplier,[line(eggs,'3','pcs',receipt_cost='1.00')]);unknown=receive(warehouse,w,main,supplier,[line(eggs,'2','pcs')]);free=receive(warehouse,w,main,supplier,[line(eggs,'2','pcs',receipt_cost='0')])
    assert valued_movements(admin,known)[0]['cost_kopecks']==100
    assert valued_movements(admin,unknown)[0]['cost_kopecks'] is None
    assert valued_movements(admin,free)[0]['cost_kopecks']==0
    b=cost_balance(admin,main,eggs);assert (b['quantity'],b['known_quantity'],b['unpriced_quantity'],b['known_cost_kopecks'],b['total_cost_kopecks'])==('7','5','2',100,None)
    t1=transfer(warehouse,w,main,prep,[line(eggs,'2','pcs')]);mv=valued_movements(admin,t1)
    assert [(x['delta_quantity'],x['cost_kopecks']) for x in mv]==[('-2',66),('2',66)]
    assert cost_balance(admin,prep,eggs)['total_cost_kopecks']==66
    wo=writeoff(manager,m,main,[line(eggs,'2','pcs')]);movement=valued_movements(admin,wo)[0]
    assert movement['cost_kopecks'] is None and movement['known_cost_kopecks']==34 and movement['unpriced_quantity']=='1' and movement['valuation_state']=='partial'
    t2=transfer(warehouse,w,main,prep,[line(eggs,'1','pcs')]);assert all(x['valuation_state']=='unknown' for x in valued_movements(admin,t2))
    assert cost_balance(admin,main,eggs)['total_cost_kopecks']==0 # explicit free stock is known, not unknown
    unpriced=next(l for l in layers(admin,prep,eggs) if l['remaining_cost_kopecks'] is None)
    assert unpriced['origin']=='transfer' and unpriced['remaining_quantity']=='1' and unpriced['source_layer_id']
    key=str(uuid.uuid4());r=value(manager,m,unpriced,'120.01',key);assert r.status_code==200,r.json
    assert value(manager,m,unpriced,'120.01',key).json['replayed']
    assert value(manager,m,unpriced,'121',key).status_code==409
    assert value(manager,m,unpriced,'120.01').status_code==409
    assert cost_balance(admin,prep,eggs)['total_cost_kopecks']==12067
    assert all(x['cost_kopecks'] is None for x in valued_movements(admin,t2)) # history not rewritten
    costs=[]
    for _ in range(3):
        x=writeoff(manager,m,prep,[line(eggs,'1','pcs')]);costs.append(valued_movements(admin,x)[0]['cost_kopecks'])
    assert costs==[33,33,12001] and cost_balance(admin,prep,eggs)['total_cost_kopecks']==0
    assert admin.get('/api/costs/valuations').json['valuations'][0]['cost_kopecks']==12001
    with app.app_context():
        assert StockCostValuation.query.count()==1
        assert sum(l.remaining_quantity_base for l in StockCostLayer.query.filter_by(warehouse_id=main,product_id=eggs))==2
        assert sum(l.remaining_quantity_base for l in StockCostLayer.query.filter_by(warehouse_id=prep,product_id=eggs))==0
        assert sum(l.remaining_cost_kopecks or 0 for l in StockCostLayer.query)==0
        assert StockCostAllocation.query.filter(StockCostAllocation.cost_kopecks.is_(None)).count()==2


def test_manager_only_value_remaining_and_inventory_unpriced_gain():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();kitchen,k=login('kitchen');cashier,c=login('cashier');guest=app.test_client();g=token(guest)
    assert guest.get('/costs').status_code==302 and guest.get('/api/costs/report').status_code==401
    assert warehouse.get('/costs').status_code==403 and kitchen.get('/api/costs/layers').status_code==403 and cashier.get('/api/costs/balances').status_code==403
    assert manager.get('/costs').status_code==200 and manager.get('/costs').headers['Cache-Control']=='no-store'
    receipt=receive(warehouse,w,main,supplier,[line(flour,'2')]);old=layers(admin,main,flour)[0]
    assert value(warehouse,w,old,'100').status_code==403 and value(kitchen,k,old,'100').status_code==403
    assert staff_post(admin,a,f"/api/costs/layers/{old['id']}/value",{'revision':0,'remaining_quantity':'2','cost':'100','reason':'Fixture'}).status_code==400
    assert value(admin,a,old,'',reason='Fixture').status_code==400
    assert value(admin,a,old,'1.001').status_code==400
    lost=writeoff(manager,m,main,[line(flour,'0.5')]);assert valued_movements(admin,lost)[0]['cost_kopecks'] is None
    assert value(manager,m,old,'200').status_code==409
    current=layers(admin,main,flour)[0];assert current['remaining_quantity']=='1.5' and current['revision']==1
    assert value(manager,m,current,'150.25').status_code==200
    assert cost_balance(admin,main,flour)['total_cost_kopecks']==15025 and balance(admin,main,flour)['quantity']=='1.5'
    assert valued_movements(admin,receipt)[0]['cost_kopecks'] is None and valued_movements(admin,lost)[0]['cost_kopecks'] is None
    revision=balance(admin,main,flour)['revision'];d=stock_create(warehouse,w,doc_data('inventory',target=main,lines=[line(flour,'2',expected_revision=revision)])).json['document_id']
    assert stock_action(manager,m,d,'post').status_code==200
    assert valued_movements(admin,d)[0]['valuation_state']=='unknown'
    b=cost_balance(admin,main,flour);assert b['known_quantity']=='1.5' and b['unpriced_quantity']=='0.5' and b['total_cost_kopecks'] is None
    assert admin.get('/api/costs/balances/export.csv').status_code==200 and warehouse.get('/api/costs/report/export.csv').status_code==403
    assert admin.get('/api/costs/report?days=0').status_code==400 and admin.get('/api/costs/report?days=366').status_code==400
    with app.app_context():assert StockCostValuation.query.count()==1 and StockMovement.query.count()==3


def test_recipe_actual_cost_split_and_cancelled_waste():
    admin,a,_,tables=setup_hall();warehouse,w=login('warehouse');manager,m=login('manager');kitchen,k=login('kitchen');waiter,wt=login('waiter');cashier,c=login('cashier')
    from test_stock import master,product
    main=master(admin,a,'warehouses','Main');supplier=master(admin,a,'suppliers','Supplier');flour=product(admin,a)
    v=recipe(manager,m,main,flour,'1000','900');receive(warehouse,w,main,supplier,[line(flour,'3',receipt_cost='300.01')]);visit=open_table(admin,a,tables[0])
    oid=staff_order(waiter,wt,visit,cart=[mod_line(1,3,[])]).json['order_id']
    assert staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==200
    with app.app_context():
        item=db.session.get(Order,oid).items.first();iid=item.id;assert item.actual_food_cost_kopecks==30001 and item.known_food_cost_kopecks==30001
    split=bill_op(waiter,wt,visit,'split',oid,{'lines':[{'item_id':iid,'quantity':1}],'financial_revision':0});assert split.status_code==200,split.json
    child=split.json['new_order_id']
    with app.app_context():
        item=db.session.get(Order,oid).items.first();part=db.session.get(Order,child).items.first();cid=part.id
        assert item.actual_food_cost_kopecks==20001 and part.actual_food_cost_kopecks==10000
        assert item.consumption_document_id==part.consumption_document_id
        assert RecipeConsumption.query.one().actual_cost_kopecks==30001 and RecipeConsumption.query.one().portion_count==3
    assert move(kitchen,k,child,cid,'cooking').status_code==200 # exact state retry, no valuation twice
    assert bill_op(manager,m,visit,'cancel',child,{'item_id':cid,'financial_revision':1,'expected_status':'cooking'}).status_code==200
    assert bill_op(manager,m,visit,'discount',oid,{'mode':'fixed','value':50,'financial_revision':1}).status_code==200
    assert pay(cashier,c,oid).status_code==200
    data=report(admin);s=data['summary'];d=data['dishes'][0]
    assert s['total_revenue_kopecks']==45000 and s['costed_food_cost_kopecks']==20001 and s['costed_margin_kopecks']==24999
    assert s['wasted_known_cost_kopecks']==10000 and s['wasted_known_portions']==1 and s['wasted_unknown_portions']==0
    assert d['food_cost_kopecks']==20001 and d['margin_kopecks']==24999 and d['sold_portions']==2
    assert cost_balance(admin,main,flour)['total_cost_kopecks']==0
    with app.app_context():assert RecipeConsumption.query.count()==1 and StockCostAllocation.query.count()==1 and StockDocument.query.filter_by(origin='recipe').count()==1


def test_discount_exact_kopecks_and_unknown_cost_not_full_margin():
    admin,a,_,tables=setup_hall();warehouse,w=login('warehouse');manager,m=login('manager');kitchen,k=login('kitchen');waiter,wt=login('waiter');cashier,c=login('cashier')
    from test_stock import master,product
    main=master(admin,a,'warehouses','Main');supplier=master(admin,a,'suppliers','Supplier');flour=product(admin,a);salad=add_dish()
    recipe(manager,m,main,flour,'100','90');recipe(manager,m,main,flour,'200','180',salad)
    receive(warehouse,w,main,supplier,[line(flour,'0.3',receipt_cost='30')]);visit=open_table(admin,a,tables[0])
    oid=staff_order(waiter,wt,visit,cart=[mod_line(1,1,[]),mod_line(salad,1,[])]).json['order_id']
    assert bill_op(manager,m,visit,'discount',oid,{'mode':'fixed','value':1,'financial_revision':0}).status_code==200
    assert staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==200 and pay(cashier,c,oid).status_code==200
    data=report(manager);d={x['menu_item_id']:x for x in data['dishes']};s=data['summary']
    assert d[1]['revenue_kopecks']==24938 and d[salad]['revenue_kopecks']==14962
    assert d[1]['food_cost_kopecks']==1000 and d[salad]['food_cost_kopecks']==2000
    assert s['total_revenue_kopecks']==39900 and s['costed_margin_kopecks']==36900
    # Same dish, now unknown ingredient cost. No complete dish margin or zero cost.
    receive(warehouse,w,main,supplier,[line(flour,'0.2')]);oid2=staff_order(waiter,wt,visit,cart=[mod_line(1,1,[])]).json['order_id']
    assert staff_post(kitchen,k,f'/api/order/{oid2}/status',{'status':'cooking'}).status_code==200 and pay(cashier,c,oid2).status_code==200
    with app.app_context():
        i=db.session.get(Order,oid2).items.one();assert i.actual_food_cost_kopecks is None and i.known_food_cost_kopecks==0
        # Historical recorded header-only revenue must not invent a dish or margin.
        db.session.add(Order(order_number='OLDREC',status='completed',paid=True,total_price=99,payment_method='manual_cash',paid_at=datetime.now(timezone.utc).replace(tzinfo=None)));db.session.commit()
    r=report(manager);s=r['summary'];soup=next(d for d in r['dishes'] if d['menu_item_id']==1)
    assert s['total_revenue_kopecks']==74800 and s['allocated_revenue_kopecks']==64900 and s['unallocated_revenue_kopecks']==9900
    assert s['unknown_revenue_kopecks']==25000 and s['costed_revenue_kopecks']==39900
    assert soup['food_cost_kopecks'] is None and soup['margin_kopecks'] is None and soup['unknown_portions']==1 and soup['costed_food_cost_kopecks']==1000
    assert manager.get('/api/costs/report/export.csv?days=30').status_code==200
    # Remaining unknown valuation doesn't retroactively price the cooked order.
    remaining=layers(admin,main,flour)[0];assert remaining['remaining_cost_kopecks'] is None
    assert value(admin,a,remaining,'25').status_code==200
    assert next(d for d in report(manager)['dishes'] if d['menu_item_id']==1)['food_cost_kopecks'] is None


def test_migration_seeds_only_unknown_opening_layers_and_keeps_old_movements():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_recipes')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(10,'fixture',:pwd,'admin',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active) VALUES(10,'Main','main',true)"))
        db.session.execute(text("INSERT INTO stock_suppliers(id,name,name_key,active) VALUES(10,'Vendor','vendor',true)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,active) VALUES(10,'F','f','Flour','kg',true)"))
        db.session.execute(text("INSERT INTO stock_documents(id,number,doc_type,status,to_warehouse_id,to_warehouse_name,supplier_id,supplier_name,reason,revision,created_at,created_by_id,created_by_name,posted_at,posted_by_id,posted_by_name) VALUES(10,'OLD-STOCK','receipt','posted',10,'Main',10,'Vendor','Fixture',1,CURRENT_TIMESTAMP,10,'fixture',CURRENT_TIMESTAMP,10,'fixture')"))
        db.session.execute(text("INSERT INTO stock_document_lines(id,document_id,product_id,sku,name,base_unit,input_unit,input_quantity,quantity_base,delta_base,receipt_cost_kopecks) VALUES(10,10,10,'F','Flour','kg','kg','5',5000,5000,50000)"))
        db.session.execute(text("INSERT INTO stock_movements(id,document_id,line_id,document_number,document_type,warehouse_id,warehouse_name,product_id,sku,name,base_unit,delta_base,balance_after,created_at,actor_id) VALUES(10,10,10,'OLD-STOCK','receipt',10,'Main',10,'F','Flour','kg',5000,5000,CURRENT_TIMESTAMP,10)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,5000,1)"));db.session.commit()
        upgrade(directory=str(root/'migrations'))
        layer=StockCostLayer.query.one();assert layer.origin=='opening' and layer.original_quantity_base==layer.remaining_quantity_base==5000
        assert layer.original_cost_kopecks is None and layer.remaining_cost_kopecks is None
        assert layer.source_movement_id is None and StockCostAllocation.query.count()==StockCostValuation.query.count()==0
        assert StockMovement.query.one().cost_kopecks is None and StockMovement.query.one().known_cost_kopecks is None
        assert StockMovement.query.count()==1 and StockBalance.query.one().quantity_base==5000
        assert StockDocument.query.one().lines[0].receipt_cost_kopecks==50000


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_value_and_fifo_transfer_never_double_price_or_overwrite():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();receive(warehouse,w,main,supplier,[line(flour,'2')]);layer=layers(admin,main,flour)[0]
    did=stock_create(warehouse,w,doc_data('transfer',source=main,target=prep,lines=[line(flour,'1')])).json['document_id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(value,manager,m,layer,'200');two=pool.submit(stock_action,warehouse,w,did,'post');valued,moved=one.result(),two.result()
    assert moved.status_code==200 and valued.status_code in (200,409),(moved.json,valued.json)
    src=cost_balance(admin,main,flour);dest=cost_balance(admin,prep,flour)
    if valued.status_code==200:assert src['total_cost_kopecks']==dest['total_cost_kopecks']==10000
    else:assert src['total_cost_kopecks'] is None and dest['total_cost_kopecks'] is None
    with app.app_context():assert StockCostAllocation.query.count()==1 and StockCostValuation.query.count()==(1 if valued.status_code==200 else 0)


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_distinct_fifo_writeoffs_preserve_quantity_and_kopecks():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();receive(warehouse,w,main,supplier,[line(eggs,'3','pcs',receipt_cost='1.00')]);cookie=manager.get_cookie('session').value
    docs=[stock_create(warehouse,w,doc_data('writeoff',source=main,lines=[line(eggs,'1','pcs')])).json['document_id'] for _ in range(3)]
    def send(did):
        client=app.test_client();client.set_cookie('session',cookie);return stock_action(client,m,did,'post')
    with ThreadPoolExecutor(max_workers=3) as pool:rs=list(pool.map(send,docs))
    assert all(r.status_code==200 for r in rs),[r.json for r in rs]
    assert cost_balance(admin,main,eggs)['total_cost_kopecks']==0 and balance(admin,main,eggs)['quantity']=='0'
    with app.app_context():assert sorted(r.cost_kopecks for r in StockMovement.query.filter(StockMovement.delta_base<0))==[33,33,34] and StockCostAllocation.query.count()==3


def test_cost_projection_mismatch_visible_and_no_fabricated_layers():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();receive(warehouse,w,main,supplier,[line(flour,'1',receipt_cost='100')])
    with app.app_context():
        # Simulated external/corrupt historical projection on an isolated DB.
        db.session.get(StockBalance,(main,flour)).quantity_base+=1000;db.session.commit()
    b=cost_balance(admin,main,flour);assert not b['consistent'] and b['total_cost_kopecks'] is None
    summary=admin.get('/api/costs/balances').json['summary'];assert summary['inconsistent_positions']==1 and summary['total_cost_kopecks'] is None
    d=stock_create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'1',receipt_cost='100')])).json['document_id']
    r=stock_action(warehouse,w,d,'post');assert r.status_code==409 and 'Стоимостные слои' in r.json['error']
    with app.app_context():assert StockMovement.query.count()==1 and StockCostLayer.query.count()==1 and db.session.get(StockBalance,(main,flour)).quantity_base==2000


def test_partial_recipe_cost_split_preserves_subtotal_and_unknown():
    admin,a,_,tables=setup_hall();warehouse,w=login('warehouse');manager,m=login('manager');kitchen,k=login('kitchen');waiter,wt=login('waiter')
    from test_stock import master,product
    main=master(admin,a,'warehouses','Main');supplier=master(admin,a,'suppliers','Supplier');flour=product(admin,a)
    recipe(manager,m,main,flour,'200','180');receive(warehouse,w,main,supplier,[line(flour,'0.1',receipt_cost='10.01')]);receive(warehouse,w,main,supplier,[line(flour,'0.5')]);visit=open_table(admin,a,tables[0])
    oid=staff_order(waiter,wt,visit,cart=[mod_line(1,2,[])]).json['order_id'];assert staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==200
    with app.app_context():
        item=db.session.get(Order,oid).items.first();iid=item.id;assert item.actual_food_cost_kopecks is None and item.known_food_cost_kopecks==1001
    split=bill_op(waiter,wt,visit,'split',oid,{'lines':[{'item_id':iid,'quantity':1}],'financial_revision':0});assert split.status_code==200
    child=split.json['new_order_id']
    with app.app_context():
        parent=db.session.get(Order,oid).items.first();part=db.session.get(Order,child).items.first()
        assert parent.actual_food_cost_kopecks is None and part.actual_food_cost_kopecks is None
        assert (parent.known_food_cost_kopecks,part.known_food_cost_kopecks)==(501,500)
        assert RecipeConsumption.query.one().known_cost_kopecks==1001 and RecipeConsumption.query.one().actual_cost_kopecks is None
        assert StockCostAllocation.query.count()==2 and StockMovement.query.filter_by(origin='recipe').count()==1
