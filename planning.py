"""Read-only menu food-cost estimates and purchasing forecasts.

A current weighted cost is not historical cost or a future supplier quote.
Demand uses portions actually served in complete local calendar days, including
unpaid portions (physical demand, not revenue). No stock or orders are changed.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from fractions import Fraction
from itertools import groupby
from zoneinfo import ZoneInfo
from flask import Blueprint, current_app, jsonify, render_template, request, Response
from sqlalchemy import and_, case, func, or_
from models import db, MenuItem, OrderItem, OrderItemModifier
from recipe_models import RecipeVersion
from stock_models import StockWarehouse, StockProduct, StockBalance
from cost_models import StockCostLayer
from purchase_models import PurchaseLine, PurchaseOrder
from stock import MANAGEMENT, MAX_BASE, StockError, error, optional_id, display, safe_text
from staff import staff_required
from batch_policy import business_date
from costs import money_text
import csv
import io

bp = Blueprint('planning', __name__)
HISTORY_LIMIT = 200000
PAGE_SIZE = 60

def number_arg(name, default, minimum, maximum):
    raw = request.args.get(name, str(default))
    if not raw.isascii() or not raw.isdigit() or len(raw)>6 or not minimum<=int(raw)<=maximum:
        raise StockError('Некорректный диапазон расчёта')
    return int(raw)

def round_half_up(value):
    return int(value + Fraction(1, 2)) if value >= 0 else -round_half_up(-value)

def financial(price, cost):
    return dict(price=money_text(price),
                cost=money_text(round_half_up(cost)) if cost is not None else None,
                margin=money_text(round_half_up(price-cost)) if cost is not None else None,
                food_cost_pct=money_text(round_half_up(cost*10000/price)) if cost is not None and price>0 else None)

def inventory(today, end):
    """Single statement reconciles balance and layer totals and values."""
    usable = and_(or_(StockCostLayer.expires_on>=today,
                       and_(StockCostLayer.expires_on.is_(None), StockProduct.expiry_required.is_(False))))
    durable = or_(StockCostLayer.expires_on>=end,
                  and_(StockCostLayer.expires_on.is_(None), StockProduct.expiry_required.is_(False)))
    layer = db.session.query(
        StockCostLayer.warehouse_id.label('w'), StockCostLayer.product_id.label('p'),
        func.sum(StockCostLayer.remaining_quantity_base).label('total'),
        func.sum(case((usable, StockCostLayer.remaining_quantity_base), else_=0)).label('usable'),
        func.sum(case((durable, StockCostLayer.remaining_quantity_base), else_=0)).label('durable'),
        func.sum(case((and_(usable, StockCostLayer.remaining_cost_kopecks.is_(None)), StockCostLayer.remaining_quantity_base), else_=0)).label('unknown'),
        func.sum(case((usable, func.coalesce(StockCostLayer.remaining_cost_kopecks,0)), else_=0)).label('cost')
    ).join(StockProduct, StockProduct.id==StockCostLayer.product_id).filter(
        StockCostLayer.remaining_quantity_base>0).group_by(StockCostLayer.warehouse_id, StockCostLayer.product_id).subquery()
    keys = db.session.query(StockBalance.warehouse_id.label('w'),StockBalance.product_id.label('p')).union(
        db.session.query(layer.c.w,layer.c.p)).subquery()
    q = db.session.query(keys.c.w, keys.c.p, StockBalance.quantity_base, layer.c.total, layer.c.usable,
        layer.c.durable, layer.c.unknown, layer.c.cost).select_from(keys).outerjoin(
        StockBalance, and_(StockBalance.warehouse_id==keys.c.w,StockBalance.product_id==keys.c.p)).outerjoin(
        layer, and_(layer.c.w==keys.c.w,layer.c.p==keys.c.p))
    result={}
    for w,p,b,t,u,d,n,c in q:
        total,available,durable,unknown,cost = (int(x or 0) for x in (t,u,d,n,c))
        consistent=int(b or 0)==total
        result[w,p]=dict(consistent=consistent,usable=available if consistent else None,
            durable=durable if consistent else None,
            rate=Fraction(cost,available) if consistent and available and not unknown else None)
    return result

EMPTY=dict(consistent=True,usable=0,durable=0,rate=None)

def catalog():
    cards={r.menu_item_id:r for r in RecipeVersion.query.filter_by(status='published')}
    products={p.id:p for p in StockProduct.query}
    warehouses={w.id:w for w in StockWarehouse.query}
    return cards,products,warehouses

def active_groups(menu):
    return [(g, {o.id:o for o in g.options if o.active}) for g in menu.modifier_groups]

def card_issue(card, products, warehouses):
    if not card:return 'Нет опубликованной техкарты'
    w=warehouses.get(card.warehouse_id)
    if not w or not w.active:return 'Склад недоступен'
    if any(not products.get(l.product_id) or not products[l.product_id].active or
           products[l.product_id].base_unit!=l.base_unit for l in card.ingredients):
        return 'Недоступный ингредиент или изменилась единица'
    if not any(l.modifier_option_id is None for l in card.ingredients):
        return 'Нет основного состава'
    return None

def scope_cost(card, option_id, products, balances):
    amount=Fraction(0)
    missing=[]
    for line in card.ingredients:
        if line.modifier_option_id!=option_id:continue
        row=balances.get((card.warehouse_id,line.product_id),EMPTY)
        if row['rate'] is None:
            missing.append(line.name)
        else:
            amount+=row['rate']*line.gross_base
    return (None if missing else amount),missing

def cost_page(page, search):
    today=business_date()
    cards,products,warehouses=catalog()
    balances=inventory(today,today)
    if search:
        # Python Unicode casefold gives the same Cyrillic search behavior on
        # SQLite and PostgreSQL regardless of the database's collation.
        needle=search.casefold()
        skip=(page-1)*PAGE_SIZE
        ids=[]
        for ident,name in db.session.query(MenuItem.id,MenuItem.name).order_by(MenuItem.name,MenuItem.id).yield_per(500):
            if needle not in name.casefold():continue
            if skip:
                skip-=1
                continue
            ids.append(ident)
            if len(ids)>PAGE_SIZE:break
        matches={m.id:m for m in MenuItem.query.filter(MenuItem.id.in_(ids))}
        menus=[matches[ident] for ident in ids if ident in matches]
    else:
        menus=MenuItem.query.order_by(MenuItem.name,MenuItem.id).offset((page-1)*PAGE_SIZE).limit(PAGE_SIZE+1).all()
    rows=[]
    for menu in menus[:PAGE_SIZE]:
        card=cards.get(menu.id)
        issue=card_issue(card,products,warehouses)
        groups=active_groups(menu)
        options={o.id:o for _,opts in groups for o in opts.values()}
        covered={o.option_id for o in card.covered_options} if card else set()
        base,missing=scope_cost(card,None,products,balances) if issue is None else (None,[])
        row=dict(id=menu.id,name=menu.name,available=menu.available_for_order,
                 recipe_id=card.id if card else None,version=card.version_number if card else None,
                 warehouse=warehouses[card.warehouse_id].name if card and card.warehouse_id in warehouses else None,
                 issue=issue,missing=missing,required=any(g.min_select>0 for g,_ in groups),
                 coverage_current=set(options)==covered if card else False,
                 base=financial(menu.price*100,base),options=[])
        for group,opts in groups:
            for opt in opts.values():
                reason=issue or ('Вариант не учтён в техкарте' if opt.id not in covered else None)
                cost,miss=scope_cost(card,opt.id,products,balances) if reason is None else (None,[])
                row['options'].append(dict(name=opt.name,group=group.name,issue=reason,missing=miss,
                    **financial(opt.price_delta*100,cost)))
        rows.append(row)
    return dict(today=today.isoformat(),rows=rows,page=page,has_more=len(menus)>PAGE_SIZE)

def local_utc(day):
    zone=ZoneInfo(current_app.config['RESTAURANT_TIMEZONE'])
    return datetime.combine(day,time.min,zone).astimezone(timezone.utc).replace(tzinfo=None)

def forecast(history_days, horizon, warehouse_id):
    today=business_date()
    start=today-timedelta(days=history_days)
    end=today+timedelta(days=horizon-1)
    cards,products,warehouses=catalog()
    if warehouse_id not in warehouses or not warehouses[warehouse_id].active:
        raise StockError('Выберите действующий склад')
    menus={m.id:m for m in MenuItem.query}
    info={m.id:(cards.get(m.id),active_groups(m),card_issue(cards.get(m.id),products,warehouses)) for m in menus.values()}
    # A joined row per selected modifier, never multiply portions. Bound the
    # historical input and refuse a partial, silently truncated report.
    history=db.session.query(OrderItem.id,OrderItem.menu_item_id,OrderItem.quantity,OrderItem.served_at,OrderItemModifier.option_id).outerjoin(
        OrderItemModifier,OrderItemModifier.order_item_id==OrderItem.id).filter(
        OrderItem.status=='completed', OrderItem.served_at>=local_utc(start),OrderItem.served_at<local_utc(today)
    ).order_by(OrderItem.id,OrderItemModifier.option_id).limit(HISTORY_LIMIT+1).all()
    if len(history)>HISTORY_LIMIT:
        raise StockError('Слишком много строк истории. Сократите период.',422)
    demand=defaultdict(int)
    observed=defaultdict(int)
    excluded=defaultdict(int)
    modeled=defaultdict(int)
    days_with_servings=set()
    zone=ZoneInfo(current_app.config['RESTAURANT_TIMEZONE'])
    for _, rows in groupby(history,key=lambda r:r.id):
        rows=list(rows)
        first=rows[0];mid=first.menu_item_id
        count=first.quantity
        if not count or count<=0:
            excluded[mid,'Некорректное количество в истории']+=1
            continue
        observed[mid]+=count
        at=first.served_at
        if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
        days_with_servings.add(at.astimezone(zone).date())
        menu=menus.get(mid)
        if menu is None or not menu.available_for_order:
            excluded[mid,'Блюдо сейчас недоступно (включая стоп-лист)']+=count
            continue
        card,groups,issue=info[mid]
        selected={r.option_id for r in rows if r.option_id is not None}
        allowed={opt for _,opts in groups for opt in opts}
        if issue is None:
            if not selected<=allowed or any(not g.min_select<=len(selected&opts.keys())<=g.max_select for g,opts in groups):
                issue='Исторический набор вариантов не соответствует меню'
            elif not selected<={o.option_id for o in card.covered_options}:
                issue='Исторический вариант не учтён в актуальной техкарте'
        if issue:
            excluded[mid,issue]+=count
            continue
        modeled[mid]+=count
        if card.warehouse_id==warehouse_id:
            for line in card.ingredients:
                if line.modifier_option_id is None or line.modifier_option_id in selected:
                    demand[line.product_id]+=line.gross_base*count
    balances=inventory(today,end)
    remaining=PurchaseLine.ordered_base-PurchaseLine.received_base
    inbound={p:(int(in_time or 0),int(late or 0),int(after or 0)) for p,in_time,late,after in db.session.query(
        PurchaseLine.product_id,func.sum(case((PurchaseOrder.due_on.between(today,end),remaining),else_=0)),
        func.sum(case((PurchaseOrder.due_on<today,remaining),else_=0)),
        func.sum(case((PurchaseOrder.due_on>end,remaining),else_=0))).join(
        PurchaseOrder,PurchaseOrder.id==PurchaseLine.order_id).filter(
        PurchaseOrder.warehouse_id==warehouse_id,PurchaseOrder.status.in_(('approved','partial'))).group_by(PurchaseLine.product_id)}
    rows=[]
    for pid,total in sorted(demand.items(),key=lambda entry:(products[entry[0]].name,entry[0])):
        product=products[pid];unit=product.base_unit
        stock=balances.get((warehouse_id,pid),EMPTY)
        # Round once per product, in smallest whole stock unit (g/ml/pcs).
        expected=(total*horizon+history_days-1)//history_days
        coming,late,after=inbound.get(pid,(0,0,0))
        durable=stock['durable']
        suggested=max(0,expected+product.minimum_base-durable-coming) if durable is not None else None
        rows.append(dict(product_id=pid,name=product.name,sku=product.sku,unit=unit,
            demand=display(unit,expected),minimum=display(unit,product.minimum_base),
            usable=display(unit,stock['usable']),durable=display(unit,durable),
            inbound=display(unit,coming),overdue=display(unit,late),after_horizon=display(unit,after),
            suggestion=display(unit,suggested),consistent=stock['consistent'],draftable=suggested is not None and 0<suggested<=MAX_BASE))
    exclusions=[dict(name=menus[mid].name if mid in menus else 'Удалённое блюдо',reason=reason,portions=n) for (mid,reason),n in sorted(excluded.items())]
    unseen=[m.name for m in menus.values() if m.available_for_order and not observed[m.id]]
    return dict(warehouse=warehouses[warehouse_id].name,warehouse_id=warehouse_id,start=start.isoformat(),
        history_end=(today-timedelta(days=1)).isoformat(),horizon_start=today.isoformat(),horizon_end=end.isoformat(),
        history_days=history_days,days_with_servings=len(days_with_servings),horizon=horizon,observed_portions=sum(observed.values()),modeled_portions=sum(modeled.values()),
        warehouse_portions=sum(n for mid,n in modeled.items() if cards[mid].warehouse_id==warehouse_id),
        exclusions=exclusions,unseen=sorted(unseen),rows=rows)

def parameters():
    history=number_arg('history',28,7,90)
    horizon=number_arg('horizon',7,1,30)
    wh=optional_id('warehouse_id')
    return history,horizon,wh

@bp.get('/planning')
@staff_required(*MANAGEMENT)
def page():
    try:
        tab=request.args.get('tab','cost')
        if tab not in ('cost','forecast'):raise StockError('Некорректный раздел')
        history,horizon,wh=parameters()
        warehouses=StockWarehouse.query.filter_by(active=True).order_by(StockWarehouse.name_key).all()
        search=request.args.get('q','').strip()
        if len(search)>100:raise StockError('Слишком длинная строка поиска')
        page_no=number_arg('page',1,1,10000)
        data=cost_page(page_no,search) if tab=='cost' else forecast(history,horizon,wh) if wh else None
        return render_template('planning.html',tab=tab,data=data,warehouses=warehouses,wh=wh,
            history=history,horizon=horizon,search=search,page_no=page_no)
    except StockError as exc:return error(str(exc),exc.status)

@bp.get('/api/planning/costs')
@staff_required(*MANAGEMENT)
def costs_api():
    try:
        search=request.args.get('q','').strip()
        if len(search)>100:raise StockError('Слишком длинная строка поиска')
        return jsonify(cost_page(number_arg('page',1,1,10000),search))
    except StockError as exc:return error(str(exc),exc.status)

@bp.get('/api/planning/forecast')
@staff_required(*MANAGEMENT)
def forecast_api():
    try:return jsonify(forecast(*parameters()))
    except StockError as exc:return error(str(exc),exc.status)

@bp.get('/api/planning/forecast.csv')
@staff_required(*MANAGEMENT)
def forecast_csv():
    try:data=forecast(*parameters())
    except StockError as exc:return error(str(exc),exc.status)
    buf=io.StringIO()
    writer=csv.writer(buf)
    writer.writerow(['Расчётный сценарий, не заказ',safe_text(data['warehouse']),data['start'],data['history_end'],data['horizon_start'],data['horizon_end']])
    writer.writerow(['Выдано порций (все склады)',data['observed_portions'],'Учтено',data['modeled_portions'],'Дней с выдачами',data['days_with_servings'],'Из',data['history_days']])
    for row in data['exclusions']:writer.writerow(['Исключено',safe_text(row['name']),safe_text(row['reason']),row['portions']])
    for name in data['unseen']:writer.writerow(['Нет истории',safe_text(name)])
    writer.writerow(['Артикул','Товар','Ед.','Прогноз','Минимум','Пригодно сегодня','Годно до конца','Поставка в срок','Опоздала','После горизонта','Рекомендация'])
    for row in data['rows']:
        writer.writerow([safe_text(row[k]) for k in ('sku','name','unit','demand','minimum','usable','durable','inbound','overdue','after_horizon','suggestion')])
    return Response(buf.getvalue().encode('utf-8-sig'),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=forecast.csv'})

def init_planning(app):
    app.register_blueprint(bp)
