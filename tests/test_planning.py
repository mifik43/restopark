"""Management-only estimates, served demand, exact quantities; synthetic data."""
from test_foundation import app, database, login, staff_post  # noqa:F401
from datetime import timedelta
from test_stock import setup, receive, line, balance
from test_batches import tracked, lot, day
from test_recipes import recipe, payload, ingredient, draft, publish
from test_purchases import new, action_po, order_line
from test_kds import config, add_dish
from models import db, Order, OrderItem, OrderItemModifier, MenuItem, ModifierOption, StaffUser
from stock_models import StockBalance, StockMovement, StockDocument
from cost_models import StockCostLayer
from purchase_models import PurchaseOrder
from batch_policy import business_date
from planning import local_utc


def costing(client,mid=1):
    r=client.get('/api/planning/costs')
    assert r.status_code==200,r.json
    return next(x for x in r.json['rows'] if x['id']==mid)


def forecast(client,wh,history=7,horizon=7):
    response=client.get('/api/planning/forecast',query_string=dict(warehouse_id=wh,history=history,horizon=horizon))
    assert response.status_code==200,response.json
    return response.json


def history(mid,qty,opts=(),offset=-2,status='completed',paid=False,served=True,split_from=None):
    """Simulated historical records: never invoke real payments or cooking."""
    with app.app_context():
        order=Order(order_number='TEST'+str(Order.query.count()+1),status=status,paid=paid,total_price=qty*250)
        db.session.add(order);db.session.flush()
        item=OrderItem(order_id=order.id,menu_item_id=mid,quantity=qty,price=250,status=status,
            served_at=local_utc(business_date()+timedelta(days=offset)) if served else None,split_from_item_id=split_from)
        if status=='cancelled':
            item.cancelled_at=local_utc(business_date()+timedelta(days=offset))
            item.cancelled_by_id=StaffUser.query.filter_by(role='admin').one().id
            item.cancel_reason='Fixture'
        for opt_id in opts:
            opt=db.session.get(ModifierOption,opt_id)
            item.modifiers.append(OrderItemModifier(option_id=opt_id,name=opt.name,group_name='Synthetic',price_delta=opt.price_delta))
        db.session.add(item);db.session.commit()
        return item.id


def test_cost_weighted_gross_not_net_expiry_and_options():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    rice,bulgur,_,cheese,greens=config(a,at)
    card=draft(m,mt,payload(main,[ingredient(flour,'200','180'),ingredient(flour,'50','40',option=rice),
        ingredient(flour,'100','90',option=bulgur),ingredient(milk,'100','80','ml',cheese)],covered=[rice,bulgur,cheese,greens])).json['recipe_id']
    assert publish(m,mt,card).status_code==200
    receive(w,wt,main,sup,[line(flour,'1',receipt_cost='999')])
    tracked(a,at,flour)
    receive(w,wt,main,sup,[lot(flour,'0.6','NEAR',2,'12'),lot(flour,'1.4','LONG',10,'14'),lot(flour,'5','OLD',-1,None)])
    receive(w,wt,prep,sup,[lot(flour,'10','OTHER',14,'1000')])
    receive(w,wt,main,sup,[line(milk,'1','l')])
    result=costing(m)
    assert result['required'] and result['coverage_current'] and result['base']=={
        'price':'250.00','cost':'2.60','margin':'247.40','food_cost_pct':'1.04'}
    opts={o['name']:o for o in result['options']}
    assert opts['Рис']['cost']=='0.65' and opts['Рис']['margin']=='-0.65' and opts['Рис']['food_cost_pct'] is None
    assert opts['Булгур']['cost']=='1.30'
    assert opts['Сыр']['cost'] is None and opts['Сыр']['missing']==['Milk']
    assert opts['Зелень']['cost']=='0.00' # explicit covered option with no extra product
    assert costing(m,2)['base']['cost'] is None
    assert m.get('/planning').status_code==200
    assert m.get('/planning').headers['Cache-Control']=='no-store'
    # Any unpriced usable stock means the average is unknown, not zero.
    receive(w,wt,main,sup,[lot(flour,'1','UNPRICED',6,None)])
    assert costing(m)['base']['cost'] is None
    with app.app_context():
        assert StockDocument.query.count()==5 and StockMovement.query.count()==7
        assert StockCostLayer.query.count()==7


def test_forecast_complete_local_days_modifiers_split_and_inbound():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    rice,bulgur,inactive,cheese,greens=config(a,at)
    card=draft(m,mt,payload(main,[ingredient(flour,'200','180'),ingredient(flour,'50','40',option=rice),
        ingredient(flour,'100','90',option=bulgur),ingredient(milk,'100','80','ml',cheese)],covered=[rice,bulgur,cheese,greens])).json['recipe_id']
    assert publish(m,mt,card).status_code==200
    tracked(a,at,flour)
    receive(w,wt,main,sup,[lot(flour,'0.6','NEAR',2,'12'),lot(flour,'1.4','LONG',10,'14'),lot(flour,'5','OLD',-1,'20')])
    for q,d in [('0.5',3),('2',10),('0.4',1)]:
        oid=new(m,mt,main,sup,[order_line(flour,q)],due=day(d));assert action_po(m,mt,oid,'approve',0).status_code==200
        if d==1:
            with app.app_context():
                db.session.get(PurchaseOrder,oid).due_on=business_date()-timedelta(days=1);db.session.commit()
    new(m,mt,main,sup,[order_line(flour,'9')]) # draft does not count
    other=new(m,mt,prep,sup,[order_line(flour,'5')]);assert action_po(m,mt,other,'approve',0).status_code==200
    original=history(1,6,(rice,cheese),offset=-7,paid=True)
    history(1,3,(rice,cheese),split_from=original)
    history(1,5,(bulgur,),offset=-1)
    history(1,50,(rice,),offset=0)
    history(1,50,(rice,),offset=-8)
    history(1,50,(rice,),status='cancelled')
    history(1,50,(rice,),status='ready')
    history(1,50,(rice,),served=False)
    history(1,2,(inactive,)) # invalid current configuration
    history(1,1,(rice,bulgur)) # impossible configuration
    history(2,4) # currently unavailable
    add_dish()
    with app.app_context():
        before=(StockDocument.query.count(),StockMovement.query.count(),PurchaseOrder.query.count(),OrderItem.query.count())
    report=forecast(m,main)
    assert report['days_with_servings']==3
    assert report['observed_portions']==21 and report['modeled_portions']==14 and report['warehouse_portions']==14
    assert report['unseen']==['Salad'] and sum(x['portions'] for x in report['exclusions'])==7
    rows={r['product_id']:r for r in report['rows']}
    assert rows[flour]['demand']=='3.75' and rows[milk]['demand']=='0.9'
    assert rows[flour]['usable']=='2' and rows[flour]['durable']=='1.4'
    assert rows[flour]['inbound']=='0.5' and rows[flour]['overdue']=='0.4' and rows[flour]['after_horizon']=='2'
    assert rows[flour]['suggestion']=='2.85'
    assert forecast(m,prep)['rows']==[]
    one_day=forecast(m,main,horizon=1)
    assert next(row for row in one_day['rows'] if row['product_id']==flour)['demand']=='0.536'
    with app.app_context():
        assert before==(StockDocument.query.count(),StockMovement.query.count(),PurchaseOrder.query.count(),OrderItem.query.count())
        db.session.get(StockBalance,(main,flour)).quantity_base+=1;db.session.commit()
    assert next(row for row in forecast(m,main)['rows'] if row['product_id']==flour)['suggestion'] is None
    assert costing(m)['base']['cost'] is None


def test_no_history_no_forecast_missing_card_and_role_restrictions():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    for path in ('/planning','/api/planning/costs','/api/planning/forecast?warehouse_id='+str(main),'/api/planning/forecast.csv?warehouse_id='+str(main)):
        guest=app.test_client()
        assert guest.get(path).status_code==(302 if path=='/planning' else 401)
        assert w.get(path).status_code==403
        assert m.get(path).status_code==200
    assert m.get('/api/planning/forecast').status_code==400
    assert m.get('/api/planning/forecast?warehouse_id=999').status_code==400
    assert m.get('/api/planning/forecast?warehouse_id=1&history=91').status_code==400
    assert m.get('/api/planning/forecast?warehouse_id=1&horizon=0').status_code==400
    assert m.get('/api/planning/costs?page=-1').status_code==400
    assert m.get('/api/planning/costs?q=%25').json['rows']==[]
    assert m.get('/api/planning/costs?q=Soup').json['rows'][0]['name']=='Soup'
    with app.app_context():
        db.session.add(MenuItem(name='Борщ',price=150,category_id=1,is_available=False));db.session.commit()
    assert m.get('/api/planning/costs?q=БОРЩ').json['rows'][0]['name']=='Борщ'
    empty=forecast(m,main)
    assert empty['observed_portions']==0 and empty['rows']==[] and empty['unseen']==['Soup']
    history(1,3)
    unavailable=forecast(m,main)
    assert unavailable['exclusions'][0]['reason']=='Нет опубликованной техкарты'
    assert unavailable['rows']==[]
    page=m.get('/planning',query_string={'tab':'forecast','warehouse_id':main})
    assert 'Неполное покрытие' in page.get_data(as_text=True)


def test_current_card_not_old_snapshot_and_formula_safe_csv():
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    old=recipe(m,mt,main,flour,gross='100',net='80')
    history(1,7)
    recipe(m,mt,main,flour,gross='333',net='300',current=old)
    assert forecast(m,main)['rows'][0]['demand']=='2.331'
    with app.app_context():
        from stock_models import StockProduct
        db.session.get(StockProduct,flour).name='=SYNTHETIC'
        db.session.commit()
    output=m.get('/api/planning/forecast.csv',query_string={'warehouse_id':main,'history':7,'horizon':7})
    assert output.status_code==200 and output.headers['Cache-Control']=='no-store'
    assert "'=SYNTHETIC" in output.get_data(as_text=True)
    assert 'Расчётный сценарий' in output.get_data(as_text=True)


def test_report_refuses_truncated_history(monkeypatch):
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    recipe(m,mt,main,flour)
    history(1,1);history(1,1)
    monkeypatch.setattr('planning.HISTORY_LIMIT',1)
    assert m.get('/api/planning/forecast',query_string={'warehouse_id':main}).status_code==422


def test_local_calendar_boundaries_dst_and_explicit_zero_price(monkeypatch):
    from datetime import date, datetime
    a,at,w,wt,m,mt,main,prep,sup,flour,milk,eggs=setup()
    # IANA timezone is respected, including a 23-hour local calendar day.
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Berlin')
    with app.app_context():
        assert local_utc(date(2026,3,29))==datetime(2026,3,28,23)
        assert local_utc(date(2026,3,30))-local_utc(date(2026,3,29))==timedelta(hours=23)
    recipe(m,mt,main,flour)
    assert costing(m)['base']['cost'] is None # no stock
    receive(w,wt,main,sup,[line(flour,'1',receipt_cost='0')])
    assert costing(m)['base']['cost']=='0.00' # explicitly priced at zero
    assert costing(m)['base']['food_cost_pct']=='0.00'
    history(1,7,offset=-7)
    history(1,100,offset=0)
    assert forecast(m,main)['observed_portions']==7
