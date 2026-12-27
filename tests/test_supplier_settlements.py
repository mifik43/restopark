"""Supplier returns and documented balances; synthetic transactions only."""
from test_foundation import app, database, login, token, uri, TEST_HASH  # noqa:F401
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import uuid
import pytest
from sqlalchemy import text
from flask_migrate import upgrade
from test_stock import setup, receive, line, balance, doc_data, create, action, detail, op, master
from test_batches import lot, day, get_batch
from models import db
from stock_models import StockBalance,StockDocument,StockMovement
from cost_models import StockCostAllocation,StockCostLayer
from settlement_models import SupplierReturn,SupplierEntry,SupplierLedgerOperation


def return_payload(layer,amount='0.5',ref='RETURN-1'):
    return dict(layer_id=layer['id'],layer_revision=layer['revision'],quantity=amount,reference=ref,reason='Actually returned synthetic lot')


def post_return(client,t,layer,amount='0.5',ref='RETURN-1',key=None):
    return op(client,t,'/api/supplier-returns',return_payload(layer,amount,ref),key)


def returns(client):
    r=client.get('/api/supplier-returns');assert r.status_code==200,r.json;return r.json['returns']


def net(client,sid):
    r=client.get('/api/supplier-settlements/suppliers');assert r.status_code==200,r.json
    line=next(x for x in r.json['suppliers'] if x['id']==sid)
    return int(line['net_kopecks']) if line['net_kopecks'] is not None else None


def entry_data(sid,kind,amount,ref,**fields):
    return dict(supplier_id=sid,kind=kind,amount=amount,reference=ref,reason='Synthetic verified source',
                confirmed=True,document_date=day(),**fields)


def entry(client,t,sid,kind,amount,ref,key=None,**fields):
    return op(client,t,'/api/supplier-settlements/entries',entry_data(sid,kind,amount,ref,**fields),key)


def reverse(client,t,ident,key=None,ref='CORR-1'):
    return op(client,t,'/api/supplier-settlements/reversals',dict(entry_id=ident,reference=ref,reason='Actual correction',
        document_date=day(),confirmed=True),key)


def test_return_exact_cost_expiry_provenance_and_replay():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    old=receive(w,wt,main,sup,[lot(flour,'2','EXPIRED',-1,'1.01')])
    fresh=receive(w,wt,main,sup,[lot(flour,'3','FRESH',5,'10.99')])
    layer=get_batch(w,'EXPIRED',main)
    # A stock receipt or return does not imply financial debt/credit.
    assert net(m,sup) is None
    assert post_return(w,wt,layer).status_code==403
    assert post_return(m,mt,layer,'2.1').status_code==409
    assert post_return(m,mt,layer,'0').status_code==400
    key=str(uuid.uuid4());r=post_return(m,mt,layer,'1',key=key)
    assert r.status_code==200,r.json
    ident=r.json['return_id']
    assert post_return(m,mt,layer,'1',key=key).json['replayed']
    assert post_return(m,mt,layer,'0.5',key=key).status_code==409
    assert post_return(a,at,layer,'1',key=key).status_code==409
    assert post_return(m,mt,layer,'1',ref='STALE').status_code==409
    assert balance(w,main,flour)['quantity']=='4'
    assert get_batch(w,'FRESH',main)['remaining_quantity']=='3'
    latest=get_batch(w,'EXPIRED',main)
    assert latest['remaining_quantity']=='1'
    assert post_return(m,mt,latest,'0.5',ref='return-1').status_code==409
    ret=returns(m)[0]
    assert ret['id']==ident and ret['receipt_document_id']==old and ret['supplier_id']==sup
    assert ret['cost_kopecks']==50 and ret['quantity']=='1' # exact floor, residual remains
    assert 'cost_kopecks' not in returns(w)[0]
    doc=detail(w,ret['document_id'])
    assert doc['document']['type']=='writeoff' and doc['document']['status']=='posted'
    assert doc['supplier_return']['id']==ident and doc['supplier_return']['receipt_document_id']==old
    assert detail(w,old)['return_count']==1
    assert w.get('/api/stock/documents').json['documents'][0]['supplier_return_id']==ident
    assert w.get('/api/stock/movements').json['movements'][0]['supplier_return_id']==ident
    assert action(m,mt,ret['document_id'],'void',revision=1).status_code==409
    assert post_return(m,mt,latest,'1','RETURN-2').status_code==200
    assert returns(m)[0]['cost_kopecks']==51 and net(m,sup) is None
    assert get_batch(w,'FRESH',main)['remaining_quantity']=='3'
    with app.app_context():
        assert SupplierReturn.query.count()==2 and SupplierEntry.query.count()==0
        assert StockDocument.query.filter_by(doc_type='writeoff').count()==2
        assert [x.cost_kopecks for x in StockCostAllocation.query.order_by(StockCostAllocation.id)]==[50,51]


def test_transferred_lot_and_unknown_cost_not_inventory_or_other_supplier():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    other=master(a,at,'suppliers','Other')
    receipt=receive(w,wt,main,sup,[lot(flour,'2','MOVED',5,None)])
    receive(w,wt,main,other,[lot(flour,'1','OTHER',6,'4')])
    tx=create(w,wt,doc_data('transfer',source=main,target=prep,lines=[line(flour,'1')])).json['document_id']
    assert action(w,wt,tx,'post').status_code==200
    moved=get_batch(w,'MOVED',prep)
    q=w.get('/api/supplier-returns/layers',query_string={'supplier_id':sup,'warehouse_id':prep}).json
    assert q['layers'][0]['id']==moved['id'] and q['layers'][0]['receipt_document_id']==receipt
    assert post_return(m,mt,moved,'0.7').status_code==200
    latest=returns(m)[0]
    assert latest['receipt_document_id']==receipt and latest['cost_kopecks'] is None
    assert balance(w,prep,flour)['quantity']=='0.3'
    assert get_batch(w,'MOVED',main)['remaining_quantity']=='1' and get_batch(w,'OTHER',main)['remaining_quantity']=='1'
    inv=create(m,mt,doc_data('inventory',target=prep,lines=[line(milk,'1','l',expected_revision=0)])).json['document_id']
    assert action(m,mt,inv,'post').status_code==200
    with app.app_context():
        l=StockCostLayer.query.filter_by(origin='inventory').one()
        payload=dict(id=l.id,revision=l.revision)
    assert post_return(m,mt,payload,'0.5').status_code==409
    assert all(x['id']!=payload['id'] for x in w.get('/api/supplier-returns/layers').json['layers'])


def test_role_acl_financial_documents_credit_distinct_reversal_and_csv():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    cashier,ct=login('cashier');guest=app.test_client()
    for path in ('/api/supplier-returns','/api/supplier-returns/layers','/api/supplier-settlements/suppliers','/api/supplier-settlements/entries'):
        assert guest.get(path).status_code==401 and cashier.get(path).status_code==403
    assert w.get('/supplier-returns').status_code==200 and w.get('/supplier-settlements').status_code==403
    assert w.get('/api/supplier-settlements/suppliers').status_code==403
    assert entry(w,wt,sup,'invoice','5','NO').status_code==403
    assert m.post('/api/supplier-settlements/entries',json=entry_data(sup,'invoice','1','NO-CSRF')).status_code==400
    other=master(a,at,'suppliers','Other')
    receipt=receive(w,wt,main,sup,[lot(flour,'1','A',5,'2.00')]);assert net(m,sup) is None
    assert post_return(m,mt,get_batch(w,'A',main),'0.5').status_code==200
    return_id=returns(m)[0]['id']
    assert entry(m,mt,other,'invoice','120','FOREIGN',receipt_document_id=receipt).status_code==409
    assert entry(m,mt,other,'credit','7','FOREIGN',return_id=return_id).status_code==409
    assert entry(m,mt,sup,'invoice','0','ZERO').status_code==400
    unconfirmed=entry_data(sup,'invoice','1','UNCONFIRMED');unconfirmed['confirmed']=False
    assert op(m,mt,'/api/supplier-settlements/entries',unconfirmed).status_code==400
    key=str(uuid.uuid4());r=entry(m,mt,sup,'invoice','120.01','=INV-1',key,receipt_document_id=receipt)
    assert r.status_code==200,r.json
    assert entry(m,mt,sup,'invoice','120.01','=INV-1',key,receipt_document_id=receipt).json['replayed']
    assert entry(m,mt,sup,'invoice','121','=INV-1',key,receipt_document_id=receipt).status_code==409
    assert entry(m,mt,sup,'invoice','120','INV-2',receipt_document_id=receipt).status_code==409
    assert entry(m,mt,sup,'invoice','120','=inv-1').status_code==409
    assert net(m,sup)==12001
    assert entry(m,mt,sup,'payment','50','BANK-1').status_code==200
    credit=entry(m,mt,sup,'credit','7.25','CREDIT-1',return_id=return_id)
    assert credit.status_code==200,credit.json
    cid=credit.json['entry_id'];assert net(m,sup)==6276
    assert entry(m,mt,sup,'credit','1','CREDIT-2',return_id=return_id).status_code==409
    key=str(uuid.uuid4());r=reverse(m,mt,cid,key);assert r.status_code==200,r.json
    assert reverse(m,mt,cid,key).json['replayed']
    assert net(m,sup)==7001 and reverse(m,mt,cid,ref='OTHER-CORR').status_code==409
    assert reverse(m,mt,r.json['entry_id'],ref='BAD-CORR').status_code==409
    assert entry(m,mt,sup,'credit','6','CREDIT-2',return_id=return_id).status_code==200
    assert net(m,sup)==6401 and returns(m)[0]['cost_kopecks']==100
    rows=m.get('/api/supplier-settlements/entries',query_string={'supplier_id':sup}).json['entries']
    assert next(x for x in rows if x['id']==cid)['reversed_by']
    csv=m.get('/api/supplier-settlements/export.csv',query_string={'supplier_id':sup})
    assert csv.status_code==200 and "'=INV-1" in csv.get_data(as_text=True)
    with app.app_context():assert SupplierEntry.query.count()==5 and StockDocument.query.filter_by(doc_type='writeoff').count()==1


def test_opening_balance_bounds_and_inactive_supplier():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    data=entry_data(sup,'opening','20','ACT',opening_direction='advance');data['document_date']=day(-2)
    assert op(m,mt,'/api/supplier-settlements/entries',data).status_code==200
    assert net(m,sup)==-2000
    assert entry(m,mt,sup,'opening','2','NEW',opening_direction='payable').status_code==409
    prior=entry_data(sup,'invoice','50','EARLY');prior['document_date']=day(-3)
    assert op(m,mt,'/api/supplier-settlements/entries',prior).status_code==409
    future=entry_data(sup,'invoice','50','FUTURE');future['document_date']=day(1)
    assert op(m,mt,'/api/supplier-settlements/entries',future).status_code==400
    assert entry(m,mt,sup,'invoice','50','CURRENT').status_code==200
    assert net(m,sup)==3000
    # Inactive supplier can still settle outstanding balances/returns.
    from test_foundation import staff_post
    assert staff_post(a,at,f'/api/stock/suppliers/{sup}',dict(name='Supplier',active=False,revision=0)).status_code==200
    assert entry(m,mt,sup,'payment','30','PAY-01').status_code==200
    assert net(m,sup)==0


@pytest.mark.skipif(not uri.startswith('postgresql'),reason='PostgreSQL row-lock concurrency')
def test_competing_returns_and_receipt_link_serialized():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    receipt=receive(w,wt,main,sup,[lot(flour,'1','A',3,'3.00')]);layer=get_batch(w,'A',main)
    clients=[login('manager'),login('admin')]
    with ThreadPoolExecutor(max_workers=2) as pool:
        out=list(pool.map(lambda x:post_return(x[1][0],x[1][1],layer,'0.7','RET-'+str(x[0])),enumerate(clients)))
    assert sorted(x.status_code for x in out)==[200,409]
    assert balance(w,main,flour)['quantity']=='0.3'
    with ThreadPoolExecutor(max_workers=2) as pool:
        out=list(pool.map(lambda x:entry(x[1][0],x[1][1],sup,'invoice','3','INV-'+str(x[0]),receipt_document_id=receipt),enumerate(clients)))
    assert sorted(x.status_code for x in out)==[200,409] and net(m,sup)==300


def test_migration_from_procurement_does_not_infer_old_balances():
    with app.app_context():
        db.drop_all();db.session.execute(text('DROP TABLE IF EXISTS alembic_version'));db.session.commit()
        migrations=str(Path(__file__).resolve().parents[1]/'migrations')
        upgrade(directory=migrations,revision='20261227_purchases')
        db.session.execute(text("INSERT INTO stock_suppliers(id,name,name_key,active,revision) VALUES(10,'Old','old',true,0)"))
        db.session.execute(text("INSERT INTO stock_warehouses(id,name,name_key,active,revision) VALUES(10,'Old','old',true,0)"))
        db.session.execute(text("INSERT INTO stock_products(id,sku,sku_key,name,base_unit,minimum_base,active,revision,expiry_required) VALUES(10,'OLD','old','Old flour','kg',0,true,0,false)"))
        db.session.execute(text("INSERT INTO stock_balances(warehouse_id,product_id,quantity_base,revision) VALUES(10,10,2000,1)"))
        db.session.execute(text("INSERT INTO stock_cost_layers(id,warehouse_id,product_id,origin,original_quantity_base,remaining_quantity_base,original_cost_kopecks,remaining_cost_kopecks,created_at,revision) VALUES(10,10,10,'opening',2000,2000,421,421,CURRENT_TIMESTAMP,0)"))
        db.session.commit()
        upgrade(directory=migrations)
        assert db.session.get(StockBalance,(10,10)).quantity_base==2000
        assert db.session.get(StockCostLayer,10).remaining_cost_kopecks==421
        assert SupplierReturn.query.count()==SupplierEntry.query.count()==SupplierLedgerOperation.query.count()==0
