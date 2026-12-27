"""Loss reports must not turn sales, returns or yield variance into fake losses."""
from test_foundation import app, database, login, staff_post  # noqa:F401
from datetime import timedelta
from test_stock import setup, receive, line, balance, doc_data, create, action, product
from test_costs import transfer, writeoff
from test_recipes import recipe
from test_production import publish, item, post_body, post
from test_pos import setup_hall, open_table, staff_order
from test_kds import mod_line, move
from test_bills import op as bill_op
from stock_models import StockDocument, StockMovement
from cost_models import StockCostLayer
from settlement_models import SupplierReturn
from models import db, StaffUser, Order, OrderItem
from planning import local_utc
from batch_policy import business_date


def get(client,kind='writeoff',**extra):
    r=client.get('/api/losses/report',query_string={'kind':kind,**extra})
    assert r.status_code==200,r.json
    return r.json


def test_stock_losses_exclude_returns_transfers_receipts_and_positive_counts():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    rid=receive(w,wt,main,sup,[line(flour,'4',receipt_cost='40'),line(milk,'1','l')])
    transfer(w,wt,main,prep,[line(flour,'1')])
    writeoff(m,mt,main,[line(flour,'0.5')])
    writeoff(m,mt,main,[line(milk,'0.2','l')])
    ret=writeoff(m,mt,main,[line(flour,'0.1')])
    # Fixture of explicit return linkage; dedicated settlement tests verify
    # actual return endpoint authorization, transaction and provenance.
    with app.app_context():
        layer=StockCostLayer.query.filter_by(warehouse_id=main,product_id=flour).one()
        user=StaffUser.query.filter_by(role='manager').one()
        db.session.add(SupplierReturn(document_id=ret,receipt_document_id=rid,receipt_movement_id=layer.receipt_movement_id,
            layer_id=layer.id,supplier_id=sup,supplier_name='Supplier',reference='RET',reference_key='ret',reason='Fixture return',
            quantity_base=100,cost_kopecks=100,actor_id=user.id,actor_name=user.username));db.session.commit()
    rev=balance(a,main,flour)['revision']
    did=create(w,wt,doc_data('inventory',target=main,lines=[line(flour,'1.9',expected_revision=rev)])).json['document_id']
    assert action(m,mt,did,'post').status_code==200
    rev=balance(a,main,flour)['revision']
    did=create(w,wt,doc_data('inventory',target=main,lines=[line(flour,'2',expected_revision=rev)])).json['document_id']
    assert action(m,mt,did,'post').status_code==200
    report=get(m,warehouse_id=main)
    s=report['summaries'];manual=s['writeoff'];inv=s['shortage']
    assert manual['count']==2 and manual['known_cost']=='5.00' and manual['total_cost'] is None
    assert manual['unknown_positions']==1 and inv['count']==1 and inv['total_cost']=='5.00'
    assert {row['name']:row['quantity'] for row in manual['groups']}=={'Flour':'0.5','Milk':'0.2'}
    assert next(row for row in manual['groups'] if row['name']=='Milk')['unknown_quantity']=='0.2'
    assert ret not in [row['document_id'] for row in report['details']]
    assert get(m,warehouse_id=prep)['summaries']['writeoff']['count']==0
    assert m.get('/losses').status_code==200
    assert m.get('/api/losses/export.csv').headers['Cache-Control']=='no-store'
    assert w.get('/api/losses/report').status_code==403 and w.get('/losses').status_code==403
    assert app.test_client().get('/api/losses/report').status_code==401
    assert m.get('/api/losses/report?days=0').status_code==400


def test_prepared_cancellations_cost_once_after_split_and_no_legacy_zero():
    a,at,_,tables=setup_hall();m,mt=login('manager');w,wt=login('warehouse');k,kt=login('kitchen');waiter,tt=login('waiter')
    from test_stock import master
    main=master(a,at,'warehouses','Main');sup=master(a,at,'suppliers','Supplier');flour=product(a,at)
    recipe(m,mt,main,flour,'1000','950')
    receive(w,wt,main,sup,[line(flour,'3',receipt_cost='300.01')])
    visit=open_table(a,at,tables[0])
    oid=staff_order(waiter,tt,visit,cart=[mod_line(1,3,[])]).json['order_id']
    assert staff_post(k,kt,f'/api/order/{oid}/status',{'status':'cooking'}).status_code==200
    with app.app_context():iid=db.session.get(Order,oid).items.first().id
    split=bill_op(waiter,tt,visit,'split',oid,{'lines':[{'item_id':iid,'quantity':1}],'financial_revision':0})
    assert split.status_code==200
    child=split.json['new_order_id']
    with app.app_context():cid=db.session.get(Order,child).items.first().id
    assert bill_op(m,mt,visit,'cancel',child,{'item_id':cid,'financial_revision':1,'expected_status':'cooking'}).status_code==200
    # Historical prepared but unpriced and no recorded warehouse.
    with app.app_context():
        user=StaffUser.query.filter_by(role='manager').one()
        when=local_utc(business_date())
        old=Order(order_number='LEGACY-CANCEL',status='cancelled',total_price=0)
        db.session.add(old);db.session.flush()
        db.session.add(OrderItem(order_id=old.id,menu_item_id=1,quantity=2,price=250,status='cancelled',
            started_at=when,cancelled_at=when,cancelled_by_id=user.id,cancel_reason='Legacy unpriced'))
        db.session.commit()
    report=get(m,kind='prepared');summary=report['summaries']['prepared']
    assert summary['portions']==3 and summary['unknown_portions']==2 and summary['known_cost']=='100.00' and summary['total_cost'] is None
    scoped=get(m,kind='prepared',warehouse_id=main)['summaries']['prepared']
    assert scoped['portions']==1 and scoped['total_cost']=='100.00'
    assert report['summaries']['writeoff']['count']==0
    assert len(report['details'])==2


def test_production_output_deficit_separate_from_surplus_not_currency():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    out=product(a,at,'Dough','DOUGH','kg','0')
    receive(w,wt,main,sup,[line(flour,'4',receipt_cost='100')])
    card=publish(m,mt,out,[item(flour,'1')],out='1')
    for actual in ('0.8','1.1'):
        r=post(m,mt,card,post_body(main,prep,[item(flour,'1')],actual=actual))
        assert r.status_code==200,r.json
    report=get(m,kind='yield');summary=report['summaries']['yield']
    assert (summary['count'],summary['below_plan'],summary['above_plan'])==(2,1,1)
    assert summary['groups'][0]['planned']=='2' and summary['groups'][0]['actual']=='1.9'
    assert summary['groups'][0]['short']=='0.2' and summary['groups'][0]['extra']=='0.1'
    assert report['summaries']['writeoff']['count']==0 and 'known_cost' not in summary
    assert get(m,kind='yield',warehouse_id=main)['summaries']['yield']['count']==0


def test_integrated_supplier_offer_receipt_return_credit_and_loss_are_distinct():
    from test_suppliers import quote,offer,prices,comparison
    from test_purchases import new,action_po,accept,order_line
    from test_batches import tracked,lot,get_batch
    from test_supplier_settlements import post_return,returns,entry,net
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    tracked(a,at,flour)
    assert offer(m,mt,quote(flour,sup,'2','10.00')).status_code==200
    assert comparison(m,flour,'2')['rows'][0]['best']
    assert prices(m,flour)['rows']==[] and net(m,sup) is None
    oid=new(m,mt,main,sup,[order_line(flour,'2','10.00')]);assert action_po(m,mt,oid,'approve',0).status_code==200
    receipt=accept(w,wt,oid,1,'ACTUAL-INVOICE',[lot(flour,'2','INACTUAL',7,'12.30')])
    assert receipt.status_code==200,receipt.json
    did=receipt.json['document_id']
    assert prices(m,flour)['rows'][0]['total_amount']=='12.30'
    assert net(m,sup) is None
    assert entry(m,mt,sup,'invoice','12.30','ACTUAL-INVOICE',receipt_document_id=did).status_code==200
    r=post_return(m,mt,get_batch(w,'INACTUAL',main),'0.5','ACTUAL-RETURN')
    assert r.status_code==200,r.json
    ret=returns(m)[0]
    assert ret['cost_kopecks']==307 and balance(w,main,flour)['quantity']=='1.5'
    assert net(m,sup)==1230
    assert prices(m,flour)['rows'][0]['total_amount']=='12.30'
    assert get(m)['summaries']['writeoff']['count']==0
    assert entry(m,mt,sup,'credit','4.00','ACTUAL-CREDIT',return_id=ret['id']).status_code==200
    assert entry(m,mt,sup,'payment','5.00','ACTUAL-PAY').status_code==200
    assert net(m,sup)==330
    # Returns do not restate supplier price history and credits do not alter
    # the physical stock or pretend to be guest payment/refunds.
    assert balance(w,main,flour)['quantity']=='1.5'
    assert prices(m,flour)['rows'][0]['unit_price']=='6.15'
    from payment_models import PaymentEvent
    with app.app_context():assert PaymentEvent.query.count()==0
