"""Synthetic warehouse catalog, exact units, ledger and concurrency regressions."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from flask_migrate import upgrade
from sqlalchemy import text

from test_foundation import app, database, login, token, staff_post, uri, TEST_HASH
from test_pos import post
from models import db, MenuItem, StaffUser, Order, CashShift, CashMovement
from stock_models import StockProduct, StockWarehouse, StockSupplier, StockBalance, StockDocument, StockDocumentLine, StockMovement, StockOperation


def master(client,t,kind,name):
    r=staff_post(client,t,f'/api/stock/{kind}',{'name':name});assert r.status_code==201,r.json
    return r.json[{'warehouses':'warehouse','suppliers':'supplier'}[kind]]['id']


def product(client,t,name='Flour',sku='F-01',base='kg',minimum='1'):
    r=staff_post(client,t,'/api/stock/products',dict(sku=sku,name=name,base_unit=base,minimum_quantity=minimum));assert r.status_code==201,r.json
    return r.json['product']['id']


def setup():
    admin,a=login('admin');warehouse,w=login('warehouse');manager,m=login('manager')
    main=master(admin,a,'warehouses','Main');kitchen=master(admin,a,'warehouses','Kitchen');supplier=master(admin,a,'suppliers','Supplier')
    flour=product(admin,a);milk=product(admin,a,'Milk','M-01','l','2');eggs=product(admin,a,'Eggs','E-01','pcs','6')
    return admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs


def line(product_id,quantity,unit='kg',**extra):return dict(product_id=product_id,quantity=quantity,unit=unit,**extra)


def doc_data(kind,source=None,target=None,supplier=None,lines=None,**extra):
    return dict(type=kind,from_warehouse_id=source,to_warehouse_id=target,supplier_id=supplier,reason='Synthetic test',reference='INV-1',lines=lines or [],**extra)


def op(client,t,path,data,key=None):return post(client,t,path,data,**{'Idempotency-Key':key or str(uuid.uuid4())})


def create(client,t,data,key=None):return op(client,t,'/api/stock/documents',data,key)


def action(client,t,ident,kind,revision=0,key=None,**extra):
    return op(client,t,f'/api/stock/documents/{ident}/{kind}',{'revision':revision,'reason':'Confirmed test',**extra},key)


def detail(client,ident):
    r=client.get(f'/api/stock/documents/{ident}');assert r.status_code==200,r.json;return r.json


def balance(client,ware,product_id):
    rows=client.get(f'/api/stock/balances?warehouse_id={ware}').json['balances']
    return next(row for row in rows if row['product_id']==product_id)


def receive(client,t,ware,supplier,lines):
    r=create(client,t,doc_data('receipt',target=ware,supplier=supplier,lines=lines));assert r.status_code==200,r.json
    doc=r.json['document_id'];r=action(client,t,doc,'post');assert r.status_code==200,r.json;return doc


def test_catalog_roles_units_revisions_and_zero_balances():
    admin,a=login('admin');manager,m=login('manager');warehouse,w=login('warehouse');cashier,c=login('cashier');guest=app.test_client();g=token(guest)
    assert guest.get('/stock').status_code==302 and guest.get('/api/stock/catalog').status_code==401
    assert cashier.get('/stock').status_code==403 and cashier.get('/api/stock/balances').status_code==403
    assert warehouse.get('/stock').status_code==200 and warehouse.get('/stock').headers['Cache-Control']=='no-store'
    assert warehouse.get('/api/orders/active').status_code==403 and warehouse.get('/api/cash/registers').status_code==403
    assert warehouse.get('/admin').status_code==403
    assert staff_post(warehouse,w,'/api/stock/products',{'sku':'DENIED','name':'Denied','base_unit':'kg'}).status_code==403
    assert staff_post(warehouse,w,'/api/stock/warehouses',{'name':'Denied'}).status_code==403
    rid=master(manager,m,'warehouses','Freezer');supplier=master(admin,a,'suppliers','Vendor')
    pid=product(admin,a,'=Synthetic','F-01','kg','0.125')
    assert staff_post(admin,a,'/api/stock/products',{'sku':' f-01 ','name':'Duplicate','base_unit':'kg'}).status_code==409
    assert staff_post(admin,a,'/api/stock/products',{'sku':'BAD','name':'Wrong','base_unit':'bad'}).status_code==400
    assert staff_post(admin,a,'/api/stock/products',{'sku':'BAD','name':'Wrong','base_unit':'pcs','minimum_quantity':'1.5'}).status_code==400
    row=balance(warehouse,rid,pid);assert row['quantity']=='0' and row['revision']==0 and row['low_stock'] and row['minimum_quantity']=='0.125'
    values=dict(sku='NEW-SKU',name='Renamed',base_unit='kg',minimum_quantity='0.25',active=True,revision=0)
    assert staff_post(admin,a,f'/api/stock/products/{pid}',{**values,'base_unit':'l'}).status_code==409
    assert staff_post(admin,a,f'/api/stock/products/{pid}',values).status_code==200
    assert staff_post(admin,a,f'/api/stock/products/{pid}',values).status_code==409
    assert staff_post(admin,a,f'/api/stock/warehouses/{rid}',{'name':'Freezer','active':False,'revision':0}).status_code==200
    assert admin.get('/api/stock/balances').json['balances']==[]
    assert staff_post(admin,a,f'/api/stock/warehouses/{rid}',{'name':'Freezer','active':True,'revision':1}).status_code==200
    assert staff_post(admin,a,f'/api/stock/suppliers/{supplier}',{'name':'Vendor','active':False,'revision':0}).status_code==200
    assert create(warehouse,w,doc_data('receipt',target=rid,supplier=supplier,lines=[line(pid,'1')])).status_code==409
    assert admin.get('/api/stock/balances?warehouse_id=bad').status_code==400
    with app.app_context():assert StockProduct.query.count()==1 and MenuItem.query.count()==2 and StockBalance.query.count()==0


def test_receipt_draft_edit_post_exact_units_cost_and_replay():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    bad=[line(flour,'0'),line(flour,'0.0001'),line(flour,'1.1','g'),line(flour,1.5),line(flour,True),line(flour,'1','l'),line(eggs,'0.5','pcs'),line(flour,'1',receipt_cost='1.001'),line(flour,'1',receipt_cost='-1')]
    for item in bad:
        assert create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[item])).status_code==400,item
    assert create(warehouse,w,doc_data('receipt',target=main,lines=[line(flour,'1')])).status_code==400
    assert create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'1'),line(flour,'2')])).status_code==400
    data=doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'1250','g',receipt_cost='123.45'),line(milk,'2.5','l',receipt_cost='80')])
    key=str(uuid.uuid4());r=create(warehouse,w,data,key);assert r.status_code==200 and not r.json['replayed'];ident=r.json['document_id']
    assert create(warehouse,w,data,key).json['replayed']
    assert create(admin,a,data,key).status_code==409
    assert create(warehouse,w,{**data,'reference':'OTHER'},key).status_code==409
    draft=detail(warehouse,ident)['document'];assert draft['receipt_cost_kopecks']==20345 and draft['status']=='draft'
    assert balance(warehouse,main,flour)['quantity']=='0'
    assert draft['lines'][0]['quantity_base']=='1.25' and draft['lines'][0]['quantity']=='1250'
    edited={**data,'lines':[line(flour,'1500','g',receipt_cost='125.01'),line(milk,'500','ml'),line(eggs,'12','pcs',receipt_cost='55.55')],'revision':0}
    r=op(warehouse,w,f'/api/stock/documents/{ident}/edit',edited);assert r.status_code==200,r.json
    draft=detail(warehouse,ident)['document'];assert draft['revision']==1 and draft['receipt_cost_kopecks'] is None
    assert action(warehouse,w,ident,'post',0).status_code==409
    posted_key=str(uuid.uuid4());r=action(warehouse,w,ident,'post',1,posted_key);assert r.status_code==200,r.json
    assert action(warehouse,w,ident,'post',1,posted_key).json['replayed']
    assert action(warehouse,w,ident,'post',1).status_code==409
    assert action(warehouse,w,ident,'void',2).status_code==409
    assert op(warehouse,w,f'/api/stock/documents/{ident}/edit',{**edited,'revision':2}).status_code==409
    assert create(warehouse,w,data,key).json['replayed']
    for p,q in [(flour,'1.5'),(milk,'0.5'),(eggs,'12')]:assert balance(warehouse,main,p)['quantity']==q
    actual=detail(warehouse,ident);assert actual['document']['posted_by']=='warehouse'
    assert [o['type'] for o in actual['operations']]==['post','edit','create']
    assert actual['operations'][1]['detail']['before']['lines'][0]['quantity']=='1250'
    assert actual['operations'][0]['detail']['movement_count']==3
    assert staff_post(admin,a,f'/api/stock/products/{flour}',dict(sku='F-01',name='Flour',base_unit='kg',minimum_quantity='1',active=False,revision=0)).status_code==409
    assert staff_post(admin,a,f'/api/stock/warehouses/{main}',dict(name='Main',active=False,revision=0)).status_code==409
    with app.app_context():assert StockDocument.query.count()==1 and StockMovement.query.count()==3 and StockOperation.query.count()==3


def test_transfer_atomic_writeoff_approval_inventory_recount_and_void():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    receive(warehouse,w,main,supplier,[line(flour,'5'),line(milk,'2','l'),line(eggs,'12','pcs')])
    # First line would succeed but a second insufficient line must roll back all changes.
    bad=create(warehouse,w,doc_data('transfer',source=main,target=kitchen,lines=[line(flour,'1'),line(milk,'3','l')])).json['document_id']
    assert action(warehouse,w,bad,'post').status_code==409
    assert balance(admin,main,flour)['quantity']=='5' and balance(admin,kitchen,flour)['quantity']=='0'
    assert action(warehouse,w,bad,'void').status_code==200
    assert detail(admin,bad)['document']['status']=='void'
    moved=create(warehouse,w,doc_data('transfer',source=main,target=kitchen,lines=[line(flour,'1500','g'),line(milk,'500','ml')])).json['document_id']
    assert action(warehouse,w,moved,'post').status_code==200
    assert balance(admin,main,flour)['quantity']=='3.5' and balance(admin,kitchen,flour)['quantity']=='1.5'
    assert balance(admin,main,milk)['quantity']=='1.5' and balance(admin,kitchen,milk)['quantity']=='0.5'
    assert create(warehouse,w,doc_data('transfer',source=main,target=main,lines=[line(flour,'1')])).status_code==400
    wo=create(warehouse,w,doc_data('writeoff',source=kitchen,lines=[line(flour,'500','g')])).json['document_id']
    assert action(warehouse,w,wo,'post').status_code==403
    assert action(manager,m,wo,'post').status_code==200 and balance(admin,kitchen,flour)['quantity']=='1'
    count_rev=balance(admin,kitchen,flour)['revision'];data=doc_data('inventory',target=kitchen,lines=[line(flour,'0',expected_revision=count_rev)])
    counted=create(warehouse,w,data).json['document_id']
    assert detail(admin,counted)['document']['lines'][0]['expected_quantity']=='1'
    assert action(warehouse,w,counted,'post').status_code==403
    # Move stock out and back to the same quantity: baseline revision still changes.
    for src,dst in [(kitchen,main),(main,kitchen)]:
        x=create(warehouse,w,doc_data('transfer',source=src,target=dst,lines=[line(flour,'500','g')])).json['document_id'];assert action(warehouse,w,x,'post').status_code==200
    assert balance(admin,kitchen,flour)['quantity']=='1'
    assert action(admin,a,counted,'post').status_code==409
    assert op(warehouse,w,f'/api/stock/documents/{counted}/edit',{**data,'revision':0}).status_code==409
    rev=balance(admin,kitchen,flour)['revision']
    updated={**data,'revision':0,'lines':[line(flour,'0',expected_revision=rev)]}
    assert op(warehouse,w,f'/api/stock/documents/{counted}/edit',updated).status_code==200
    assert action(manager,m,counted,'post',1).status_code==200
    assert balance(admin,kitchen,flour)['quantity']=='0' and balance(admin,kitchen,milk)['quantity']=='0.5' # selective count
    assert detail(admin,counted)['document']['lines'][0]['delta_quantity']=='-1'
    zero=create(warehouse,w,doc_data('inventory',target=kitchen,lines=[line(flour,'0',expected_revision=balance(admin,kitchen,flour)['revision'])])).json['document_id']
    assert action(manager,m,zero,'post').status_code==200
    assert detail(admin,zero)['operations'][0]['detail']['movement_count']==0
    rows=admin.get(f'/api/stock/movements?warehouse_id={kitchen}&product_id={flour}').json['movements'];assert rows[0]['delta_quantity']=='-1' and rows[0]['balance_after']=='0'
    assert all(r['warehouse_id']==kitchen and r['product_id']==flour for r in rows)
    assert len(admin.get('/api/stock/movements?before_id='+str(rows[0]['id'])).json['movements'])>0
    assert admin.get('/api/stock/balances/export.csv').status_code==200
    with app.app_context():
        for b in StockBalance.query:
            entries=StockMovement.query.filter_by(warehouse_id=b.warehouse_id,product_id=b.product_id).all()
            assert sum(x.delta_base for x in entries)==b.quantity_base
            if entries: assert max(entries,key=lambda x:x.id).balance_after==b.quantity_base
        assert StockMovement.query.filter_by(document_id=bad).count()==0
        assert StockMovement.query.filter_by(document_id=zero).count()==0


def test_inventory_requires_current_baseline_and_csv_is_safe():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    formula=product(admin,a,'=Synthetic formula','+SKU','pcs','0')
    assert create(warehouse,w,doc_data('inventory',target=main,lines=[line(formula,'10','pcs')])).status_code==400
    assert create(warehouse,w,doc_data('inventory',target=main,lines=[line(formula,'10','pcs',expected_revision=1)])).status_code==409
    d=create(warehouse,w,doc_data('inventory',target=main,lines=[line(formula,'10','pcs',expected_revision=0)])).json['document_id']
    assert balance(admin,main,formula)['quantity']=='0'
    assert action(manager,m,d,'post').status_code==200
    assert balance(admin,main,formula)['quantity']=='10'
    csv=warehouse.get('/api/stock/balances/export.csv?warehouse_id='+str(main)).get_data(as_text=True)
    assert "'=Synthetic formula" in csv and "'+SKU" in csv
    assert admin.get('/api/stock/documents?before_id=bad').status_code==400


def test_migration_from_cash_preserves_historical_paid_order_and_role():
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all();upgrade(directory=str(root/'migrations'),revision='20261225_cash_shifts')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(10,'fixture',:pwd,'admin',true,1)"),{'pwd':TEST_HASH})
        db.session.execute(text("INSERT INTO cash_registers(id,name,name_key,active) VALUES(10,'Cash','cash',true)"))
        db.session.execute(text("INSERT INTO cash_shifts(id,register_id,register_name,opened_by_id,opened_by_name,opening_cash,opened_at) VALUES(10,10,'Cash',10,'fixture',100,CURRENT_TIMESTAMP)"))
        db.session.execute(text("INSERT INTO orders(id,order_number,status,paid,created_at,total_price,original_total_price,payment_method,paid_at,paid_by_id,cash_shift_id) VALUES(10,'OLD','completed',true,CURRENT_TIMESTAMP,290,290,'manual_cash',CURRENT_TIMESTAMP,10,10)"))
        db.session.execute(text("INSERT INTO cash_movements(id,shift_id,order_id,order_number,kind,amount,actor_id,actor_name,reason,created_at) VALUES(10,10,10,'OLD','sale',290,10,'fixture','Test',CURRENT_TIMESTAMP)"))
        db.session.commit();upgrade(directory=str(root/'migrations'))
        assert db.session.get(Order,10).cash_shift_id==10 and CashMovement.query.one().amount==290 and CashShift.query.one().opening_cash==100
        assert StockProduct.query.count()==StockWarehouse.query.count()==StockBalance.query.count()==StockMovement.query.count()==0
        assert StaffUser.query.one().username=='fixture'
        db.session.add(StaffUser(username='warehouse',password_hash=TEST_HASH,role='warehouse'));db.session.commit()
    warehouse,w=login('warehouse');assert warehouse.get('/stock').status_code==200


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_posting_prevents_negative_balance_and_lost_updates():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    receive(warehouse,w,main,supplier,[line(flour,'5')]);cookie=warehouse.get_cookie('session').value
    docs=[create(warehouse,w,doc_data('transfer',source=main,target=kitchen,lines=[line(flour,'4')])).json['document_id'] for _ in range(2)]
    def send(ident):
        client=app.test_client();client.set_cookie('session',cookie);return action(client,w,ident,'post')
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(send,docs))
    assert sorted(r.status_code for r in rs)==[200,409],[r.json for r in rs]
    assert balance(admin,main,flour)['quantity']=='1' and balance(admin,kitchen,flour)['quantity']=='4'
    with app.app_context():assert StockMovement.query.count()==3 and StockDocument.query.filter_by(status='posted').count()==2


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_concurrent_create_and_post_replay_one_document_and_ledger():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup();cookie=warehouse.get_cookie('session').value
    data=doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'2')]);key=str(uuid.uuid4())
    def make(_):
        client=app.test_client();client.set_cookie('session',cookie);return create(client,w,data,key)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(make,range(2)))
    assert all(r.status_code==200 for r in rs),[r.json for r in rs]
    assert len({r.json['document_id'] for r in rs})==1 and sum(r.json['replayed'] for r in rs)==1
    did=rs[0].json['document_id'];receipt=str(uuid.uuid4())
    def submit(_):
        client=app.test_client();client.set_cookie('session',cookie);return action(client,w,did,'post',key=receipt)
    with ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(submit,range(2)))
    assert all(r.status_code==200 for r in rs) and sum(r.json['replayed'] for r in rs)==1
    assert balance(admin,main,flour)['quantity']=='2'
    with app.app_context():assert StockDocument.query.count()==1 and StockMovement.query.count()==1 and StockOperation.query.count()==2


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_inventory_post_and_receipt_race_does_not_overwrite_new_stock():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    receive(warehouse,w,main,supplier,[line(flour,'5')]);rev=balance(admin,main,flour)['revision']
    inv=create(warehouse,w,doc_data('inventory',target=main,lines=[line(flour,'4',expected_revision=rev)])).json['document_id']
    rec=create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'2')])).json['document_id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        i=pool.submit(action,manager,m,inv,'post');r=pool.submit(action,warehouse,w,rec,'post');ir,rr=i.result(),r.result()
    assert rr.status_code==200 and ir.status_code in (200,409), (ir.json,rr.json)
    assert balance(admin,main,flour)['quantity']==('6' if ir.status_code==200 else '7')
    with app.app_context():
        b=StockBalance.query.one();assert b.quantity_base==sum(move.delta_base for move in StockMovement.query)


@pytest.mark.skipif(uri=='sqlite://',reason='requires isolated PostgreSQL')
def test_catalog_archive_and_post_cannot_leave_stock_of_inactive_product():
    admin,a,warehouse,w,manager,m,main,kitchen,supplier,flour,milk,eggs=setup()
    doc=create(warehouse,w,doc_data('receipt',target=main,supplier=supplier,lines=[line(flour,'2')])).json['document_id']
    edit={'sku':'F-01','name':'Flour','base_unit':'kg','minimum_quantity':'1','active':False,'revision':0}
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(staff_post,admin,a,f'/api/stock/products/{flour}',edit);two=pool.submit(action,warehouse,w,doc,'post')
        archived,posted=one.result(),two.result()
    assert sorted([archived.status_code,posted.status_code])==[200,409],(archived.json,posted.json)
    with app.app_context():
        p=db.session.get(StockProduct,flour)
        q=sum(b.quantity_base for b in StockBalance.query.filter_by(product_id=flour))
        assert (p.active,q)==((True,2000) if posted.status_code==200 else (False,0))
