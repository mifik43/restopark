"""Synthetic recipe versioning, exact preparation writeoffs and concurrency."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, create as guest_create, staff_post, uri, TEST_HASH
from test_pos import setup_hall, open_table, staff_order, guest_order, issue, join, post
from test_stock import setup as stock_setup, receive, line, balance, doc_data, create as stock_create, action as stock_action
from test_kds import config, mod_line, add_dish, move
from test_bills import op as bill_op, order_row
from models import db, StaffUser, Order, OrderItem, OrderItemEvent, MenuItem
from stock_models import StockBalance, StockDocument, StockDocumentLine, StockMovement, StockOperation
from recipe_models import RecipeVersion, RecipeIngredient, RecipeCoveredOption, OrderItemRecipeIngredient, RecipeConsumption, RecipeOperation


def ingredient(product,gross,net,unit='g',option=None):return dict(product_id=product,unit=unit,gross=gross,net=net,modifier_option_id=option)


def payload(warehouse,ingredients,menu_id=1,covered=None,**extra):
    return dict(menu_item_id=menu_id,warehouse_id=warehouse,output_label='1 порция',instructions='Смешать.\nПодать.',reason='Synthetic recipe',
                covered_option_ids=covered or [],ingredients=ingredients,**extra)


def operation(client,t,path,data,key=None):return post(client,t,path,data,**{'Idempotency-Key':key or str(uuid.uuid4())})


def draft(client,t,data,key=None):return operation(client,t,'/api/recipes/versions',data,key)


def action(client,t,ident,kind,rev=0,key=None,**extra):return operation(client,t,f'/api/recipes/versions/{ident}/{kind}',{'revision':rev,'reason':'Synthetic approval',**extra},key)


def publish(client,t,ident,current=None,revision=0,key=None):return action(client,t,ident,'publish',revision,key,expected_published_id=current)


def detail(client,ident):
    r=client.get(f'/api/recipes/versions/{ident}');assert r.status_code==200,r.json;return r.json


def order_item(oid):
    with app.app_context():return db.session.get(Order,oid).items.first().to_dict()


def recipe(client,t,warehouse,product,gross='200',net='180',menu_id=1,current=None):
    r=draft(client,t,payload(warehouse,[ingredient(product,gross,net)],menu_id));assert r.status_code==200,r.json
    ident=r.json['recipe_id'];r=publish(client,t,ident,current);assert r.status_code==200,r.json;return ident


def test_recipe_receipt_and_rejection_are_bound_to_operation_snapshot():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup()
    body=payload(main,[ingredient(flour,'200','180')]);create_key=str(uuid.uuid4())
    first=draft(manager,m,body,create_key);assert first.status_code==200
    ident=first.json['recipe_id'];expected=dict(recipe_id=ident,request_key=create_key,operation='create',menu_item_id=1,revision=0,status='draft',replayed=False)
    assert first.json==expected
    # Old journal results only stored recipe_id. The immutable audit after
    # must recover exact original context, not the current modified version.
    with app.app_context():op=RecipeOperation.query.filter_by(request_key=create_key).one();op.result={'recipe_id':ident};db.session.commit()
    edit_key=str(uuid.uuid4());edited={**body,'revision':0,'instructions':'Edited'}
    changed=operation(manager,m,f'/api/recipes/versions/{ident}/edit',edited,edit_key);assert changed.json==dict(recipe_id=ident,request_key=edit_key,operation='edit',menu_item_id=1,revision=1,status='draft',replayed=False)
    assert draft(manager,m,body,create_key).json=={**expected,'replayed':True}
    conflict_key=str(uuid.uuid4());conflict=publish(manager,m,ident,revision=0,key=conflict_key)
    assert conflict.status_code==409 and conflict.json==dict(error='Техкарта уже изменилась. Обновите экран.',code='recipe_not_committed',request_key=conflict_key,operation='publish',recipe_id=ident,menu_item_id=1,expected_revision=0)
    invalid_key=str(uuid.uuid4());invalid=draft(manager,m,{**body,'ingredients':[ingredient(flour,'0','0')]},invalid_key)
    assert invalid.status_code==400 and invalid.json['code']=='recipe_not_committed' and invalid.json['request_key']==invalid_key and invalid.json['recipe_id'] is None and invalid.json['expected_revision'] is None
    reused=draft(manager,m,{**body,'instructions':'Different'},create_key);assert reused.status_code==409 and 'code' not in reused.json
    other=draft(admin,a,body,create_key);assert other.status_code==409 and 'code' not in other.json
    pub_key=str(uuid.uuid4());published=publish(manager,m,ident,revision=1,key=pub_key);assert published.json==dict(recipe_id=ident,request_key=pub_key,operation='publish',menu_item_id=1,revision=2,status='published',replayed=False)
    retire_key=str(uuid.uuid4());retired=action(manager,m,ident,'retire',2,retire_key);assert retired.json==dict(recipe_id=ident,request_key=retire_key,operation='retire',menu_item_id=1,revision=3,status='retired',replayed=False)
    assert publish(manager,m,ident,revision=1,key=pub_key).json=={**published.json,'replayed':True}
    assert operation(manager,m,f'/api/recipes/versions/{ident}/edit',edited,edit_key).json=={**changed.json,'replayed':True}
    with app.app_context():
        assert RecipeVersion.query.count()==1 and RecipeOperation.query.count()==4
        assert StockDocument.query.count()==StockMovement.query.count()==0 and db.session.get(RecipeVersion,ident).revision==3


def test_recipe_permissions_exact_norms_and_versions_with_modifier_review():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();kitchen,k=login('kitchen');guest=app.test_client();g=token(guest);cashier,c=login('cashier')
    assert guest.get('/recipes').status_code==302 and guest.get('/api/recipes/catalog').status_code==401
    assert cashier.get('/recipes').status_code==403 and warehouse.get('/recipes').status_code==200 and kitchen.get('/recipes').status_code==200
    assert warehouse.get('/recipes').headers['Cache-Control']=='no-store'
    rice,bulgur,inactive,cheese,greens=config(admin,a);covered=[rice,bulgur,cheese,greens]
    lines=[ingredient(flour,'200','180'),ingredient(flour,'50','40',option=rice),ingredient(flour,'100','90',option=bulgur),ingredient(milk,'100','80','ml',cheese)]
    data=payload(main,lines,covered=covered)
    assert draft(kitchen,k,data).status_code==403 and draft(warehouse,w,data).status_code==403
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'100','110')]}).status_code==400
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'0','0')]}).status_code==400
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'1.1','1','g')]}).status_code==400
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'1','1','l')]}).status_code==400
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'100','90'),ingredient(flour,'200','180')]}).status_code==400
    assert draft(manager,m,{**data,'ingredients':[ingredient(flour,'100','90',option=rice)]}).status_code==400
    assert draft(manager,m,{**data,'covered_option_ids':covered+[inactive]}).status_code==409
    partial=payload(main,[ingredient(flour,'200','180')],covered=[])
    key=str(uuid.uuid4());r=draft(manager,m,partial,key);assert r.status_code==200 and not r.json['replayed'];ident=r.json['recipe_id']
    assert draft(manager,m,partial,key).json['replayed']
    assert draft(admin,a,partial,key).status_code==409
    assert draft(manager,m,{**partial,'output_label':'changed'},key).status_code==409
    assert publish(manager,m,ident).status_code==409 # explicit review of all active options
    edited={**data,'revision':0};assert operation(manager,m,f'/api/recipes/versions/{ident}/edit',edited).status_code==200
    assert publish(manager,m,ident,revision=0).status_code==409
    assert publish(manager,m,ident,current=999,revision=1).status_code==409
    key=str(uuid.uuid4());r=publish(manager,m,ident,revision=1,key=key);assert r.status_code==200,r.json
    assert publish(manager,m,ident,revision=1,key=key).json['replayed']
    first=detail(kitchen,ident);r=first['recipe'];assert r['status']=='published' and r['version_number']==1 and r['instructions']=='Смешать.\nПодать.'
    assert r['ingredients'][0]['gross_base']=='0.2' and set(x['id'] for x in r['covered_options'])==set(covered)
    assert [o['type'] for o in first['operations']]==['publish','edit','create']
    assert operation(admin,a,f'/api/recipes/versions/{ident}/edit',{**edited,'revision':2}).status_code==409
    assert action(admin,a,ident,'void',2).status_code==409
    v2=draft(manager,m,{**data,'output_label':'Новая порция'}).json['recipe_id']
    v3=draft(manager,m,data).json['recipe_id']
    assert publish(manager,m,v3,ident).status_code==200
    assert detail(kitchen,ident)['recipe']['status']=='retired'
    assert publish(manager,m,v2,v3).status_code==409 # cannot activate an older draft
    assert action(manager,m,v2,'void').status_code==200
    assert action(manager,m,v3,'retire',1).status_code==200
    assert guest_create(guest,g,cart=[mod_line(1,1,[rice])]).status_code==409 # retired managed dish cannot silently bypass ledger
    assert next(x for x in admin.get('/api/recipes/catalog').json['menu_items'] if x['id']==1)['published_recipe_id'] is None
    with app.app_context():assert RecipeVersion.query.filter_by(status='published').count()==0 and StockMovement.query.count()==0


def test_checkout_snapshots_modifier_gross_version_and_deducts_once_on_cooking():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();kitchen,k=login('kitchen');waiter,wt=login('waiter')
    rice,bulgur,_,cheese,greens=config(admin,a);covered=[rice,bulgur,cheese,greens]
    lines=[ingredient(flour,'200','180'),ingredient(flour,'50','40',option=rice),ingredient(flour,'100','90',option=bulgur),ingredient(milk,'100','80','ml',cheese)]
    data=payload(main,lines,covered=covered);v1=draft(manager,m,data).json['recipe_id'];assert publish(manager,m,v1).status_code==200
    receive(warehouse,w,main,supplier,[line(flour,'5'),line(milk,'2','l')]);guest=app.test_client();g=token(guest);key=str(uuid.uuid4())
    cart=[mod_line(1,2,[rice,cheese])];r=guest_create(guest,g,cart=cart,key=key);assert r.status_code==200,r.json;oid=r.json['order_id'];item=order_item(oid)
    assert item['recipe_state']=='planned' and item['recipe_version_id']==v1 and item['recipe_version_number']==1
    limited=next(o for o in waiter.get('/api/orders/active').json if o['id']==oid)['items'][0]
    assert limited['recipe_state']=='planned' and limited['recipe_ingredients']==[] and limited['recipe_instructions'] is None
    assert {x['name']:(x['gross_base'],x['net_base']) for x in item['recipe_ingredients']}=={'Flour':('0.25','0.22'),'Milk':('0.1','0.08')}
    assert balance(admin,main,flour)['quantity']=='5' and balance(admin,main,milk)['quantity']=='2'
    v2=draft(manager,m,{**data,'ingredients':[ingredient(flour,'800','700'),*lines[1:]]}).json['recipe_id'];assert publish(manager,m,v2,v1).status_code==200
    assert guest_create(guest,g,cart=cart,key=key).json['replayed'] and order_item(oid)['recipe_version_id']==v1
    oid2=guest_create(guest,g,cart=[mod_line(1,10,[bulgur,cheese])]).json['order_id'];item2=order_item(oid2);assert item2['recipe_version_id']==v2
    cooking=move(kitchen,k,oid,item['id'],'cooking');assert cooking.status_code==200,cooking.json
    cooked=order_item(oid);assert cooked['recipe_state']=='consumed' and cooked['consumption_document_id']
    assert move(kitchen,k,oid,item['id'],'cooking').status_code==200
    assert balance(admin,main,flour)['quantity']=='4.5' and balance(admin,main,milk)['quantity']=='1.8'
    assert move(kitchen,k,oid,item['id'],'ready').status_code==200
    assert move(waiter,wt,oid,item['id'],'completed').status_code==200
    doc=warehouse.get('/api/stock/documents/'+str(cooked['consumption_document_id'])).json
    assert doc['document']['origin']=='recipe' and doc['document']['status']=='posted' and doc['document']['posted_by']=='kitchen'
    assert doc['operations'][0]['detail']['recipe_version_id']==v1 and doc['operations'][0]['detail']['portion_count']==2
    assert {line['name']:line['delta_quantity'] for line in doc['document']['lines']}=={'Flour':'-0.5','Milk':'-0.2'}
    r=move(kitchen,k,oid2,item2['id'],'cooking');assert r.status_code==409 and 'Недостаточный остаток' in r.json['error']
    assert order_item(oid2)['status']=='confirmed' and order_item(oid2)['recipe_state']=='planned'
    assert balance(admin,main,flour)['quantity']=='4.5' and balance(admin,main,milk)['quantity']=='1.8'
    receive(warehouse,w,main,supplier,[line(flour,'10')]);assert move(kitchen,k,oid2,item2['id'],'cooking').status_code==200
    assert balance(admin,main,flour)['quantity']=='5.5' and balance(admin,main,milk)['quantity']=='0.8'
    missing=add_dish();third=guest_create(guest,g,cart=[mod_line(missing,1,[])]).json['order_id'];iid=order_item(third);assert iid['recipe_state']=='missing'
    assert move(kitchen,k,third,iid['id'],'cooking').status_code==200 and order_item(third)['consumption_document_id'] is None
    # Replacing current modifier IDs without updating the published card cannot silently omit their ingredients.
    new_rice,*_=config(admin,a)
    assert guest_create(guest,g,cart=[mod_line(1,1,[new_rice])]).status_code==409
    assert guest_create(guest,g,cart=cart,key=key).json['replayed']
    with app.app_context():
        assert RecipeConsumption.query.count()==2 and StockDocument.query.filter_by(origin='recipe').count()==2
        assert StockMovement.query.filter_by(origin='recipe').count()==4
        for b in StockBalance.query:assert b.quantity_base==sum(m.delta_base for m in StockMovement.query.filter_by(warehouse_id=b.warehouse_id,product_id=b.product_id))


def test_split_before_after_cooking_cancellation_and_no_second_consumption():
    admin,a,_,tables=setup_hall();warehouse,w=login('warehouse');manager,m=login('manager');kitchen,k=login('kitchen');waiter,wt=login('waiter')
    from test_stock import master,product
    main=master(admin,a,'warehouses','Main');supplier=master(admin,a,'suppliers','Supplier');flour=product(admin,a)
    recipe_id=recipe(manager,m,main,flour,'200','180');receive(warehouse,w,main,supplier,[line(flour,'5')]);visit=open_table(admin,a,tables[0])
    oid=staff_order(waiter,wt,visit,cart=[mod_line(1,3,[])]).json['order_id'];parent=order_item(oid)
    split=bill_op(waiter,wt,visit,'split',oid,{'lines':[{'item_id':parent['id'],'quantity':1}],'financial_revision':0});assert split.status_code==200,split.json
    pre=split.json['new_order_id'];assert order_item(pre)['recipe_state']=='planned' and order_item(pre)['recipe_ingredients']==parent['recipe_ingredients']
    assert move(kitchen,k,oid,parent['id'],'cooking').status_code==200
    consumed=order_item(oid);assert consumed['recipe_state']=='consumed' and balance(admin,main,flour)['quantity']=='4.6'
    split=bill_op(waiter,wt,visit,'split',oid,{'lines':[{'item_id':parent['id'],'quantity':1}],'financial_revision':1});assert split.status_code==200,split.json
    after=split.json['new_order_id'];child=order_item(after);assert child['recipe_state']=='consumed' and child['consumption_document_id']==consumed['consumption_document_id']
    assert move(kitchen,k,after,child['id'],'cooking').status_code==200
    assert move(kitchen,k,pre,order_item(pre)['id'],'cooking').status_code==200
    assert balance(admin,main,flour)['quantity']=='4.4'
    r=bill_op(manager,m,visit,'cancel',after,{'item_id':child['id'],'financial_revision':1,'expected_status':'cooking'});assert r.status_code==200,r.json
    assert order_item(after)['recipe_state']=='consumed' and balance(admin,main,flour)['quantity']=='4.4'
    extra=staff_order(waiter,wt,visit,cart=[mod_line(1,1,[])]).json['order_id'];i=order_item(extra)
    assert bill_op(manager,m,visit,'cancel',extra,{'item_id':i['id'],'financial_revision':0,'expected_status':'confirmed'}).status_code==200
    assert order_item(extra)['recipe_state']=='planned' and order_item(extra)['consumption_document_id'] is None
    assert move(kitchen,k,extra,i['id'],'cooking').status_code==409
    assert balance(admin,main,flour)['quantity']=='4.4'
    with app.app_context():
        assert RecipeConsumption.query.count()==2 and sorted(x.portion_count for x in RecipeConsumption.query)==[1,2]
        assert StockDocument.query.filter_by(origin='recipe').count()==2 and StockMovement.query.filter_by(origin='recipe').count()==2
        assert db.session.get(OrderItem,child['id']).consumption_document_id==consumed['consumption_document_id']


def test_whole_order_preparation_is_atomic_and_inventory_snapshot_goes_stale():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();kitchen,k=login('kitchen');salad=add_dish()
    v1=recipe(manager,m,main,flour,'400','300');v2=recipe(manager,m,main,flour,'700','600',salad)
    receive(warehouse,w,main,supplier,[line(flour,'1')]);guest=app.test_client();g=token(guest)
    oid=guest_create(guest,g,cart=[mod_line(1,1,[]),mod_line(salad,1,[])]).json['order_id']
    r=staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'});assert r.status_code==409
    assert balance(admin,main,flour)['quantity']=='1'
    with app.app_context():assert RecipeConsumption.query.count()==0 and StockDocument.query.filter_by(origin='recipe').count()==0 and {x.status for x in db.session.get(Order,oid).items}=={'confirmed'}
    receive(warehouse,w,main,supplier,[line(flour,'2')]);baseline=balance(admin,main,flour)['revision']
    inv=stock_create(warehouse,w,doc_data('inventory',target=main,lines=[line(flour,'3',expected_revision=baseline)])).json['document_id']
    r=staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'});assert r.status_code==200,r.json
    assert balance(admin,main,flour)['quantity']=='1.9'
    assert stock_action(manager,m,inv,'post').status_code==409
    assert staff_post(kitchen,k,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==200
    with app.app_context():assert RecipeConsumption.query.count()==2 and StockMovement.query.filter_by(origin='recipe').count()==2


def test_migration_from_stock_keeps_old_order_and_manual_balances():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_stock')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(10,'fixture',:pwd,'admin',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO categories(id,name,slug) VALUES(10,'Old','old')"))
        db.session.execute(text("INSERT INTO menu_items(id,name,price,category_id,is_available) VALUES(10,'Legacy dish',250,10,true)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price) VALUES(10,'OLD','confirmed',false,CURRENT_TIMESTAMP,250)"))
        db.session.execute(text("INSERT INTO order_items(id,order_id,menu_item_id,quantity,price,item_name,base_price,status) VALUES(10,10,10,1,250,'Legacy dish',250,'confirmed')"))
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active) VALUES(10,'Main','main',true)"))
        db.session.execute(text("INSERT INTO stock_suppliers(id,name,name_key,active) VALUES(10,'Vendor','vendor',true)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,active) VALUES(10,'F','f','Flour','kg',true)"))
        db.session.execute(text("INSERT INTO stock_documents(id,number,doc_type,status,to_warehouse_id,to_warehouse_name,supplier_id,supplier_name,reason,revision,created_at,created_by_id,created_by_name,posted_at,posted_by_id,posted_by_name) VALUES(10,'OLD-STOCK','receipt','posted',10,'Main',10,'Vendor','Fixture',1,CURRENT_TIMESTAMP,10,'fixture',CURRENT_TIMESTAMP,10,'fixture')"))
        db.session.execute(text("INSERT INTO stock_document_lines(id,document_id,product_id,sku,name,base_unit,input_unit,input_quantity,quantity_base,delta_base) VALUES(10,10,10,'F','Flour','kg','kg','5',5000,5000)"))
        db.session.execute(text("INSERT INTO stock_movements(id,document_id,line_id,document_number,document_type,warehouse_id,warehouse_name,product_id,sku,name,base_unit,delta_base,balance_after,created_at,actor_id) VALUES(10,10,10,'OLD-STOCK','receipt',10,'Main',10,'F','Flour','kg',5000,5000,CURRENT_TIMESTAMP,10)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,5000,1)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        item=db.session.get(OrderItem,10);assert item.recipe_state=='legacy' and item.recipe_version_id is None and not item.recipe_ingredients
        assert StockDocument.query.one().origin=='manual' and StockMovement.query.one().origin=='manual'
        assert StockBalance.query.one().quantity_base==5000 and RecipeConsumption.query.count()==RecipeVersion.query.count()==0
        db.session.add(StaffUser(username='kitchen',password_hash=TEST_HASH,role='kitchen'));db.session.commit()
    kitchen,k=login('kitchen');assert move(kitchen,k,10,10,'cooking').status_code==200
    with app.app_context():assert StockBalance.query.one().quantity_base==5000 and RecipeConsumption.query.count()==0


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_parallel_preparations_and_duplicate_retry_serialize_stock():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup();kitchen,k=login('kitchen')
    recipe(manager,m,main,flour,'400','300');receive(warehouse,w,main,supplier,[line(flour,'0.5')]);guest=app.test_client();g=token(guest)
    ids=[guest_create(guest,g,cart=[mod_line(1,1,[])]).json['order_id'] for _ in range(2)];pairs=[(oid,order_item(oid)['id']) for oid in ids];cookie=kitchen.get_cookie('session').value
    def send(pair):
        client=app.test_client();client.set_cookie('session',cookie);return move(client,k,*pair,'cooking')
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(send,pairs))
    assert sorted(r.status_code for r in rs)==[200,409],[r.json for r in rs]
    winner=pairs[next(i for i,r in enumerate(rs) if r.status_code==200)]
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(send,[winner,winner]))
    assert all(r.status_code==200 for r in rs)
    assert balance(admin,main,flour)['quantity']=='0.1'
    with app.app_context():assert RecipeConsumption.query.count()==1 and StockMovement.query.filter_by(origin='recipe').count()==1


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_publish_and_multi_variant_checkout_snapshot_one_consistent_version():
    admin,a,warehouse,w,manager,m,main,prep,supplier,flour,milk,eggs=stock_setup()
    rice,bulgur,_,cheese,greens=config(admin,a);covered=[rice,bulgur,cheese,greens]
    data=payload(main,[ingredient(flour,'200','180')],covered=covered)
    v1=draft(manager,m,data).json['recipe_id'];assert publish(manager,m,v1).status_code==200
    v2=draft(manager,m,{**data,'ingredients':[ingredient(flour,'300','250')]}).json['recipe_id']
    guest=app.test_client();g=token(guest);cart=[mod_line(1,1,[rice]),mod_line(1,1,[bulgur])]
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(guest_create,guest,g,cart=cart);two=pool.submit(publish,manager,m,v2,v1);accepted,changed=one.result(),two.result()
    assert accepted.status_code==200 and changed.status_code==200,(accepted.json,changed.json)
    with app.app_context():
        lines=db.session.get(Order,accepted.json['order_id']).items.all();assert len(lines)==2
        captured={i.recipe_version_id for i in lines};assert captured in ({v1},{v2})
        assert {i.recipe_ingredients[0].gross_base for i in lines}==({200} if captured=={v1} else {300})
        assert RecipeConsumption.query.count()==0 and StockMovement.query.count()==0
