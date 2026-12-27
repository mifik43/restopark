"""Transactional production with synthetic stock, FEFO, costs, and immutable history."""
from test_foundation import app, database, login, token, uri, TEST_HASH  # noqa:F401
from datetime import timedelta
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text
from test_stock import setup, receive, line, product, balance, doc_data, create, action, detail, op
from test_batches import tracked, lot, day, get_batch
from test_costs import cost_balance, transfer
from models import db
from production_models import ProductionCard, ProductionRun, ProductionOperation
from stock_models import StockBalance, StockDocument, StockMovement
from cost_models import StockCostLayer, StockCostAllocation


def item(pid,q):return dict(product_id=pid,quantity=q)


def card_body(pid,ingredients,expected=None,out='1.5'):
    return dict(output_product_id=pid,expected_published_id=expected,output_quantity=out,ingredients=ingredients,
        instructions='Synthetic preparation',reason='Approved composition')


def publish(client,t,pid,ingredients,expected=None,out='1.5',key=None):
    r=op(client,t,'/api/production/cards',card_body(pid,ingredients,expected,out),key)
    assert r.status_code==200,r.json
    return r.json['card_id']


def post_body(source,target,ingredients,actual='1.5',batch_count=1,expiry=None):
    return dict(from_warehouse_id=source,to_warehouse_id=target,ingredients=ingredients,actual_output=actual,
        batch_count=batch_count,expires_on=expiry if expiry is not None else day(2),reason='Actual batch accounted')


def post(client,t,cid,data,key=None):return op(client,t,f'/api/production/cards/{cid}/post',data,key)


def output_fixture():
    a,at,w,wt,m,mt,main,prep,supplier,flour,milk,eggs=setup()
    out=product(a,at,'Dough','DOUGH','kg','0')
    return a,at,w,wt,m,mt,main,prep,supplier,flour,milk,eggs,out


def test_production_exact_fefo_cost_and_output_trace_across_transfer():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    tracked(a,at,flour)
    receive(w,wt,main,sup,[lot(flour,'2','EXPIRED',-1,'90'),lot(flour,'4','LATE',10,'30'),lot(flour,'3','EARLY',1,'1.00')])
    receive(w,wt,main,sup,[line(milk,'1','l',receipt_cost='2.00')])
    cid=publish(m,mt,out,[item(flour,'1.9'),item(milk,'0.5')])
    payload=post_body(main,prep,[item(flour,'2'),item(milk,'0.5')],actual='1.4')
    key=str(uuid.uuid4());r=post(m,mt,cid,payload,key);assert r.status_code==200,r.json
    result=r.json;assert not result['replayed'];rid=result['run_id'];did=result['document_id']
    assert post(m,mt,cid,payload,key).json['replayed'] is True
    assert post(m,mt,cid,{**payload,'actual_output':'1.3'},key).status_code==409
    assert post(a,at,cid,payload,key).status_code==409
    assert balance(w,main,flour)['quantity']=='7' and get_batch(w,'EARLY',main)['remaining_quantity']=='1'
    assert get_batch(w,'EXPIRED',main)['remaining_quantity']=='2'
    assert balance(w,prep,out)['quantity']=='1.4'
    assert cost_balance(a,prep,out)['total_cost_kopecks']==166
    r=w.get(f'/api/production/runs/{rid}').json['run']
    assert r['actual_cost_kopecks']==166 and r['unit_cost_display']=='1.19' and r['output_variance']=='-0.1' and r['planned_output']=='1.5'
    assert {l['name']:l['variance'] for l in r['ingredients']}=={'Flour':'0.1','Milk':'0'}
    assert r['manufactured_on']==day() and r['expires_on']==day(2)
    d=detail(w,did);assert d['document']['type']==d['document']['origin']=='production' and d['document']['supplier_id'] is None
    assert d['document']['status']=='posted'
    by_name={v['name']:v for v in d['valuation_movements']}
    assert by_name['Dough']['cost_kopecks']==166 and by_name['Dough']['delta_quantity']=='1.4'
    assert by_name['Flour']['cost_kopecks']==66 and by_name['Flour']['delta_quantity']=='-2'
    batch=get_batch(w,r['batch_code'],prep);assert batch['origin']=='production' and batch['receipt_document_id'] is None and batch['production_document_id']==did
    tx=transfer(w,wt,prep,main,[line(out,'0.4')])
    arrival=get_batch(w,r['batch_code'],main)
    assert arrival['production_movement_id']==batch['production_movement_id'] and arrival['source_layer_id']==batch['id']
    assert arrival['production_document_id']==did and arrival['receipt_document_id'] is None
    trace=w.get(f"/api/stock/batches/{arrival['id']}/trace").json
    assert {x['warehouse_id'] for x in trace['related']}=={main,prep} and trace['arrival']['document_id']==tx
    assert cost_balance(a,main,out)['total_cost_kopecks']==47 and cost_balance(a,prep,out)['total_cost_kopecks']==119
    assert action(m,mt,did,'void',revision=1).status_code==409
    with app.app_context():
        assert ProductionRun.query.count()==1 and ProductionOperation.query.filter_by(operation_type='post').count()==1
        assert StockDocument.query.filter_by(origin='production').count()==1
        assert sum(l.remaining_cost_kopecks or 0 for l in StockCostLayer.query)==12300 # receipts: 90+30+1+2


def test_unknown_input_cost_is_not_fabricated_and_same_warehouse_supported():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    receive(w,wt,main,sup,[line(flour,'1',receipt_cost='10'),line(milk,'1','l')])
    cid=publish(m,mt,out,[item(flour,'0.5'),item(milk,'0.2')])
    r=post(m,mt,cid,post_body(main,main,[item(flour,'0.5'),item(milk,'0.2')],actual='0.7'))
    assert r.status_code==200,r.json
    run=m.get('/api/production/runs/'+str(r.json['run_id'])).json['run']
    assert run['known_input_cost_kopecks']==500 and run['actual_cost_kopecks'] is None
    assert cost_balance(a,main,out)['known_quantity']=='0' and cost_balance(a,main,out)['total_cost_kopecks'] is None
    assert get_batch(w,run['batch_code'],main)['origin']=='production'
    d=detail(a,r.json['document_id'])
    outmove=next(x for x in d['valuation_movements'] if x['name']=='Dough')
    assert outmove['valuation_state']=='unknown' and outmove['cost_kopecks'] is None


def test_card_versions_roles_cycle_and_stale_post():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    guest=app.test_client();cashier,c=login('cashier');kitchen,k=login('kitchen')
    assert guest.get('/api/production/catalog').status_code==401
    assert cashier.get('/production').status_code==403 and kitchen.get('/api/production/runs').status_code==403
    assert w.get('/production').status_code==200 and w.get('/production').headers['Cache-Control']=='no-store'
    payload=card_body(out,[item(flour,'1')]);assert op(w,wt,'/api/production/cards',payload).status_code==403
    assert m.post('/api/production/cards',json=payload).status_code==400
    key=str(uuid.uuid4());v1=publish(m,mt,out,[item(flour,'1')],key=key)
    assert op(m,mt,'/api/production/cards',payload,key).json['replayed'] is True
    assert op(m,mt,'/api/production/cards',card_body(out,[item(flour,'2')])).status_code==409
    assert op(m,mt,'/api/production/cards',card_body(flour,[item(out,'1')])).status_code==409
    assert op(m,mt,'/api/production/cards',card_body(out,[item(out,'1')],v1)).status_code==400
    assert op(m,mt,'/api/production/cards',card_body(out,[item(flour,'1'),item(flour,'2')],v1)).status_code==400
    assert op(m,mt,'/api/production/cards',card_body(out,[item(eggs,'0.5')],v1)).status_code==400
    v2=publish(m,mt,out,[item(flour,'2')],v1)
    cards=w.get('/api/production/cards?product_id='+str(out)).json['cards']
    assert [(x['version'],x['status'],x['ingredients'][0]['quantity']) for x in cards]==[(2,'published','2'),(1,'retired','1')]
    receive(w,wt,main,sup,[line(flour,'4')])
    assert post(m,mt,v1,post_body(main,prep,[item(flour,'1')])).status_code==409
    assert post(w,wt,v2,post_body(main,prep,[item(flour,'2')])).status_code==403
    assert create(m,mt,doc_data('production',source=main,target=prep,lines=[line(out,'1')])).status_code==400
    assert op(m,mt,f'/api/production/cards/{v2}/retire',{'reason':'Retire'}).status_code==200
    assert post(m,mt,v2,post_body(main,prep,[item(flour,'2')])).status_code==409
    assert publish(m,mt,out,[item(flour,'3')])!=v2
    with app.app_context():assert ProductionRun.query.count()==0 and len(ProductionCard.query.all())==3


def test_validation_and_atomic_rollback_on_ingredient_or_output_discrepancy():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    tracked(a,at,flour);receive(w,wt,main,sup,[lot(flour,'5','OLD',-1,'100'),lot(flour,'1','OK',1,'5')])
    receive(w,wt,main,sup,[line(milk,'1','l',receipt_cost='1')]);cid=publish(m,mt,out,[item(flour,'1'),item(milk,'0.5')])
    data=post_body(main,prep,[item(flour,'1'),item(milk,'0.5')])
    for overrides,status in [({'ingredients':[item(flour,'1')]},400),({'ingredients':[item(flour,'1.1'),item(milk,'0.5')]},409),
        ({'actual_output':'0'},400),({'actual_output':1.2},400),({'expires_on':day(-1)},400),
        ({'batch_count':1001},400),({'to_warehouse_id':9999},409)]:
        res=post(m,mt,cid,{**data,**overrides});assert res.status_code==status,res.json
    # Deliberately simulate a pre-existing inconsistency in output layers.
    # This failure occurs AFTER input valuations have been attempted.
    with app.app_context():
        db.session.add(StockBalance(warehouse_id=prep,product_id=out,quantity_base=1,revision=1));db.session.commit()
    assert post(m,mt,cid,data).status_code==409
    assert get_batch(w,'OK',main)['remaining_quantity']=='1'
    assert balance(w,main,milk)['quantity']=='1'
    with app.app_context():
        assert StockDocument.query.filter_by(origin='production').count()==0 and ProductionRun.query.count()==0
        assert StockCostAllocation.query.count()==0


@pytest.mark.skipif(uri=='sqlite://',reason='real PostgreSQL row locking')
def test_competing_production_posts_serialized_and_replay():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    receive(w,wt,main,sup,[line(flour,'3',receipt_cost='1')]);cid=publish(m,mt,out,[item(flour,'2')],out='1')
    payload=post_body(main,prep,[item(flour,'2')],actual='1')
    def send(key):
        client,t=login('manager');r=post(client,t,cid,payload,key);return r.status_code,r.json
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(send,[str(uuid.uuid4()),str(uuid.uuid4())]))
    assert sorted(code for code,_ in results)==[200,409],results
    receive(w,wt,main,sup,[line(flour,'3',receipt_cost='1')])
    key=str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(send,[key,key]))
    assert [code for code,_ in results]==[200,200],results
    assert sorted(r['replayed'] for _,r in results)==[False,True]
    assert balance(w,main,flour)['quantity']=='2' and balance(w,prep,out)['quantity']=='2'
    with app.app_context():assert ProductionRun.query.count()==2


def test_upgrade_from_batches_preserves_old_layers_and_costs():
    with app.app_context():
        db.drop_all()
        upgrade(directory=str(Path(__file__).resolve().parents[1]/'migrations'),revision='20261227_batches')
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active,revision) VALUES(10,'Old','old',true,0)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,minimum_base,active,revision,expiry_required) VALUES(10,'OLD','old','Old flour','kg',0,true,0,false)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,2000,1)"))
        db.session.execute(text("INSERT INTO stock_cost_layers(id,warehouse_id,product_id,origin,original_quantity_base,remaining_quantity_base,original_cost_kopecks,remaining_cost_kopecks,created_at,revision) VALUES(10,10,10,'opening',2000,2000,421,421,CURRENT_TIMESTAMP,0)"))
        db.session.execute(text("INSERT INTO staff_users(id,username,role,password_hash,is_active,session_version) VALUES(10,'fixture','admin',:pw,true,1)"),{'pw':TEST_HASH})
        db.session.execute(text("INSERT INTO stock_suppliers(id,name,name_key,active,revision) VALUES(10,'Vendor','vendor',true,0)"))
        db.session.execute(text("INSERT INTO stock_documents(id,number,doc_type,origin,status,to_warehouse_id,to_warehouse_name,supplier_id,supplier_name,reason,revision,created_at,created_by_id,created_by_name,posted_at,posted_by_id,posted_by_name) VALUES(10,'OLD-RECEIPT','receipt','manual','posted',10,'Old',10,'Vendor','Fixture',1,CURRENT_TIMESTAMP,10,'fixture',CURRENT_TIMESTAMP,10,'fixture')"))
        db.session.execute(text("INSERT INTO stock_document_lines(id,document_id,product_id,sku,name,base_unit,input_unit,input_quantity,quantity_base,delta_base,receipt_cost_kopecks,batch_code,manufactured_on,expires_on) VALUES(10,10,10,'OLD','Old flour','kg','kg','1',1000,1000,50,'OLDLOT','2026-01-01','2026-01-04')"))
        db.session.execute(text("INSERT INTO stock_movements(id,document_id,line_id,document_number,document_type,origin,warehouse_id,warehouse_name,product_id,sku,name,base_unit,delta_base,balance_after,created_at,actor_id,cost_kopecks,known_cost_kopecks,unpriced_quantity_base) VALUES(10,10,10,'OLD-RECEIPT','receipt','manual',10,'Old',10,'OLD','Old flour','kg',1000,3000,CURRENT_TIMESTAMP,10,50,50,0)"))
        db.session.execute(text("INSERT INTO stock_cost_layers(id,warehouse_id,product_id,origin,source_movement_id,receipt_movement_id,batch_code,manufactured_on,expires_on,original_quantity_base,remaining_quantity_base,original_cost_kopecks,remaining_cost_kopecks,created_at,revision) VALUES(11,10,10,'receipt',10,10,'OLDLOT','2026-01-01','2026-01-04',1000,1000,50,50,CURRENT_TIMESTAMP,0)"))
        db.session.execute(text("UPDATE stock_balances SET quantity_base=3000 WHERE warehouse_id=10 AND product_id=10"))
        db.session.commit();upgrade(directory=str(Path(__file__).resolve().parents[1]/'migrations'))
        layer=db.session.get(StockCostLayer,10)
        assert layer.remaining_quantity_base==2000 and layer.remaining_cost_kopecks==421 and layer.production_movement_id is None
        old=db.session.get(StockCostLayer,11)
        assert old.batch_code=='OLDLOT' and old.receipt_movement_id==10 and old.production_movement_id is None and old.remaining_cost_kopecks==50
        assert db.session.get(StockBalance,(10,10)).quantity_base==3000 and ProductionRun.query.count()==0
        assert db.session.get(StockDocument,10).origin=='manual' and db.session.get(StockMovement,10).cost_kopecks==50

def test_output_consumed_by_menu_recipe_exactly_once():
    from test_recipes import recipe,order_item
    from test_pos import setup_hall,open_table,staff_order
    from test_kds import mod_line,move
    from recipe_models import RecipeConsumption
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    receive(w,wt,main,sup,[line(flour,'2',receipt_cost='1.01')])
    cid=publish(m,mt,out,[item(flour,'2')],out='1')
    r=post(m,mt,cid,post_body(main,prep,[item(flour,'2')],actual='1'));assert r.status_code==200,r.json
    # The output product is an ordinary ingredient in a menu recipe; no
    # recursive raw-material deduction is performed during menu cooking.
    recipe(m,mt,prep,out,'250','250')
    _,_,_,tables=setup_hall();waiter,wt2=login('waiter');kitchen,kt=login('kitchen')
    visit=open_table(a,at,tables[0]);order=staff_order(waiter,wt2,visit,cart=[mod_line(1,2,[])]).json['order_id'];it=order_item(order)
    assert move(kitchen,kt,order,it['id'],'cooking').status_code==200
    assert move(kitchen,kt,order,it['id'],'cooking').status_code==200
    assert balance(w,main,flour)['quantity']=='0' and balance(w,prep,out)['quantity']=='0.5'
    with app.app_context():
        consumption=RecipeConsumption.query.one()
        assert consumption.actual_cost_kopecks==50
        allocation=StockCostAllocation.query.join(StockMovement).filter(StockMovement.document_id==consumption.stock_document_id).one()
        assert db.session.get(StockCostLayer,allocation.layer_id).production_movement_id is not None


@pytest.mark.skipif(uri=='sqlite://',reason='real PostgreSQL concurrent graph update')
def test_concurrent_card_publishes_cannot_create_graph_cycle():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs,out=output_fixture()
    # Initialize the singleton in create_all test databases. Production
    # migrations already create it. The two requested cards together form a
    # cycle, yet either one of them alone is valid.
    publish(m,mt,out,[item(flour,'1')])
    x=product(a,at,'Sauce A','SA','kg','0');y=product(a,at,'Sauce B','SB','kg','0')
    def send(pair):
        client,t=login('manager');r=op(client,t,'/api/production/cards',card_body(pair[0],[item(pair[1],'1')]))
        return r.status_code,r.json
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(send,[(x,y),(y,x)]))
    assert sorted(code for code,_ in results)==[200,409],results
    with app.app_context():
        assert ProductionCard.query.filter(ProductionCard.output_product_id.in_([x,y])).count()==1
