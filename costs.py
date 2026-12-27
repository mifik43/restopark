"""Manager-only stock valuation and contribution margin (revenue minus food cost).
Paid revenue is allocated in exact kopecks after discounts; unpriced consumption
is never interpreted as free ingredients or a complete margin.
"""
import csv
import hashlib
import io
import json
import uuid
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from flask import Blueprint, jsonify, render_template, request, send_file
from sqlalchemy import case, func, and_
from sqlalchemy.exc import IntegrityError

from models import db, Order, OrderItem, utc_iso
from payments import recorded_orders_for_period, period_refunds, period_channel_totals, accounting_period
from pos import valid_id, now_utc
from staff import current_staff, staff_required
from stock import StockError, MAX_INT, printable, decimal_string, receipt_cost, quantity, display, optional_id, lock, balance_state, safe_text
from stock_models import StockBalance, StockWarehouse, StockProduct
from cost_models import StockCostLayer, StockCostValuation
from cost_engine import check_layers, CostError

bp=Blueprint('costs',__name__)
MANAGEMENT=('admin','manager')


def error(message,status=400):db.session.rollback();return jsonify(error=message),status


def money_text(kopecks):
    if kopecks is None:return ''
    whole,coins=divmod(abs(kopecks),100)
    return ('-' if kopecks<0 else '')+str(whole)+'.'+f'{coins:02d}'


@bp.get('/costs')
@staff_required(*MANAGEMENT)
def costs_page():return render_template('costs.html')


def valuation_rows(warehouse_id=None):
    # Use one SQL statement for the quantity projection and the layer sums.
    # Include any orphaned positive layer in a discrepancy instead of silently
    # dropping it from the report. Never repair stock on a read path.
    totals=db.session.query(StockCostLayer.warehouse_id.label('warehouse_id'),StockCostLayer.product_id.label('product_id'),
        func.sum(StockCostLayer.remaining_quantity_base).label('layer_quantity'),
        func.sum(case((StockCostLayer.remaining_cost_kopecks.is_not(None),StockCostLayer.remaining_quantity_base),else_=0)).label('known_quantity'),
        func.sum(case((StockCostLayer.remaining_cost_kopecks.is_(None),StockCostLayer.remaining_quantity_base),else_=0)).label('unknown_quantity'),
        func.sum(func.coalesce(StockCostLayer.remaining_cost_kopecks,0)).label('known_cost')).filter(StockCostLayer.remaining_quantity_base>0).group_by(StockCostLayer.warehouse_id,StockCostLayer.product_id).subquery()
    keys=db.session.query(StockBalance.warehouse_id.label('warehouse_id'),StockBalance.product_id.label('product_id')).union(
        db.session.query(totals.c.warehouse_id,totals.c.product_id)).subquery()
    query=db.session.query(StockWarehouse,StockProduct,StockBalance.quantity_base,totals.c.layer_quantity,totals.c.known_quantity,totals.c.unknown_quantity,totals.c.known_cost).select_from(keys).join(
        StockWarehouse,StockWarehouse.id==keys.c.warehouse_id).join(StockProduct,StockProduct.id==keys.c.product_id).outerjoin(StockBalance,and_(StockBalance.warehouse_id==keys.c.warehouse_id,StockBalance.product_id==keys.c.product_id)).outerjoin(
        totals,and_(totals.c.warehouse_id==keys.c.warehouse_id,totals.c.product_id==keys.c.product_id))
    if warehouse_id is not None:
        if db.session.get(StockWarehouse,warehouse_id) is None:raise StockError('Склад не найден',404)
        query=query.filter(keys.c.warehouse_id==warehouse_id)
    rows=[];known_total=0;unknown_positions=0;inconsistent_positions=0
    for warehouse,product,q,layer_qty,known_qty,unknown_qty,known_cost in query.order_by(StockWarehouse.name_key,StockProduct.name,StockProduct.sku):
        q=int(q or 0);layer_qty=int(layer_qty or 0);known_qty=int(known_qty or 0);unknown_qty=int(unknown_qty or 0);known_cost=int(known_cost or 0)
        consistent=q==layer_qty
        if not consistent:inconsistent_positions+=1
        else:known_total+=known_cost
        if unknown_qty:unknown_positions+=1
        rows.append(dict(warehouse_id=warehouse.id,warehouse_name=warehouse.name,product_id=product.id,sku=product.sku,name=product.name,base_unit=product.base_unit,
            quantity=display(product.base_unit,q),known_quantity=display(product.base_unit,known_qty),unpriced_quantity=display(product.base_unit,unknown_qty),
            known_cost_kopecks=known_cost,total_cost_kopecks=known_cost if consistent and not unknown_qty else None,consistent=consistent))
    return dict(balances=rows,summary=dict(known_cost_kopecks=known_total,total_cost_kopecks=known_total if not unknown_positions and not inconsistent_positions else None,
        unpriced_positions=unknown_positions,inconsistent_positions=inconsistent_positions))


@bp.get('/api/costs/balances')
@staff_required(*MANAGEMENT)
def balances():
    try:return jsonify(valuation_rows(optional_id('warehouse_id')))
    except StockError as exc:return error(str(exc),exc.status)


def layer_dict(layer,warehouse,product):
    return dict(id=layer.id,warehouse_id=warehouse.id,warehouse_name=warehouse.name,product_id=product.id,sku=product.sku,name=product.name,base_unit=product.base_unit,
        origin=layer.origin,original_quantity=display(product.base_unit,layer.original_quantity_base),remaining_quantity=display(product.base_unit,layer.remaining_quantity_base),
        original_cost_kopecks=layer.original_cost_kopecks,remaining_cost_kopecks=layer.remaining_cost_kopecks,revision=layer.revision,created_at=utc_iso(layer.created_at),
        source_movement_id=layer.source_movement_id,source_layer_id=layer.source_layer_id,receipt_movement_id=layer.receipt_movement_id,production_movement_id=layer.production_movement_id,
        batch_code=layer.batch_code,expires_on=layer.expires_on.isoformat() if layer.expires_on else None)


@bp.get('/api/costs/layers')
@staff_required(*MANAGEMENT)
def layers():
    try:
        warehouse_id=optional_id('warehouse_id');product_id=optional_id('product_id');before=optional_id('before_id')
        query=db.session.query(StockCostLayer,StockWarehouse,StockProduct).join(StockWarehouse,StockWarehouse.id==StockCostLayer.warehouse_id).join(StockProduct,StockProduct.id==StockCostLayer.product_id).filter(StockCostLayer.remaining_quantity_base>0)
        if warehouse_id is not None:query=query.filter(StockCostLayer.warehouse_id==warehouse_id)
        if product_id is not None:query=query.filter(StockCostLayer.product_id==product_id)
        if before is not None:query=query.filter(StockCostLayer.id<before)
        rows=query.order_by(StockCostLayer.id.desc()).limit(101).all()
        return jsonify(layers=[layer_dict(*row) for row in rows[:100]],next_before_id=rows[99][0].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


def valuation_dict(event):
    return dict(id=event.id,layer_id=event.layer_id,warehouse_name=event.warehouse_name,sku=event.sku,name=event.name,base_unit=event.base_unit,
        quantity=display(event.base_unit,event.quantity_base),cost_kopecks=event.cost_kopecks,actor=event.actor_name,reason=event.reason,created_at=utc_iso(event.created_at))


@bp.get('/api/costs/valuations')
@staff_required(*MANAGEMENT)
def valuations():
    try:
        before=optional_id('before_id');query=StockCostValuation.query
        if before is not None:query=query.filter(StockCostValuation.id<before)
        rows=query.order_by(StockCostValuation.id.desc()).limit(101).all()
        return jsonify(valuations=[valuation_dict(row) for row in rows[:100]],next_before_id=rows[99].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


def parse_valuation(ident):
    if not valid_id(ident):raise StockError('Слой не найден',404)
    data=request.get_json(silent=True) if request.is_json else None
    if not isinstance(data,dict):raise StockError('Ожидается JSON-объект')
    try:
        parsed=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if parsed.version!=4:raise ValueError()
        key=str(parsed)
    except (ValueError,AttributeError):raise StockError('Требуется ключ операции UUID v4')
    revision=data.get('revision')
    if type(revision) is not int or not 0<=revision<=MAX_INT:raise StockError('Требуется актуальная версия стоимостного слоя')
    _,canonical=decimal_string(data.get('remaining_quantity'));cost=receipt_cost(data.get('cost'))
    if cost is None:raise StockError('Укажите подтверждённую стоимость оставшегося количества, включая явный ноль при необходимости')
    reason=printable(data.get('reason'),200);payload=dict(layer_id=ident,revision=revision,remaining_quantity=canonical,cost=cost,reason=reason)
    digest=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,payload


def prior(key,digest,actor_id):
    row=StockCostValuation.query.filter_by(request_key=key).one_or_none()
    if row is None:return None
    if row.actor_id!=actor_id or row.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    ident=row.layer_id;db.session.rollback();return jsonify(layer_id=ident,replayed=True)


@bp.post('/api/costs/layers/<int:ident>/value')
@staff_required(*MANAGEMENT)
def value_remaining(ident):
    who=current_staff();actor_id=who.id;key=digest=None
    try:
        key,digest,data=parse_valuation(ident);old=prior(key,digest,actor_id)
        if old is not None:return old
        initial=db.session.get(StockCostLayer,ident)
        if initial is None:raise StockError('Стоимостной слой не найден',404)
        warehouse=lock(StockWarehouse,initial.warehouse_id);product=lock(StockProduct,initial.product_id)
        old=prior(key,digest,actor_id)
        if old is not None:return old
        if not warehouse or not product or not warehouse.active or not product.active:raise StockError('Склад или продукт отключён; требуется сверка',409)
        layer=db.session.get(StockCostLayer,ident,populate_existing=True)
        if not layer or layer.remaining_quantity_base<=0 or layer.remaining_cost_kopecks is not None:raise StockError('Можно оценить только оставшийся неоценённый запас',409)
        expected,_=quantity(product.base_unit,product.base_unit,data['remaining_quantity'])
        if layer.revision!=data['revision'] or layer.revision==MAX_INT or layer.remaining_quantity_base!=expected:
            raise StockError('Количество или версия слоя изменились. Обновите остаток и подтвердите стоимость именно оставшегося количества.',409)
        _,physical,_=balance_state(warehouse.id,product.id)
        try:check_layers(warehouse.id,product.id,physical)
        except CostError as exc:raise StockError(str(exc),409) from exc
        # Cost-only operation. No physical movement, no payment, no alteration
        # of the invoice's original cost or previous allocations.
        layer.remaining_cost_kopecks=data['cost'];layer.revision+=1
        db.session.add(StockCostValuation(request_key=key,request_digest=digest,layer_id=layer.id,warehouse_name=warehouse.name,sku=product.sku,name=product.name,
            base_unit=product.base_unit,quantity_base=expected,cost_kopecks=data['cost'],actor_id=actor_id,actor_name=who.username,reason=data['reason']))
        db.session.commit();return jsonify(layer_id=ident,replayed=False)
    except StockError as exc:
        db.session.rollback()
        if key is not None:
            old=prior(key,digest,actor_id)
            if old is not None:return old
        return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback();old=prior(key,digest,actor_id)
        if old is not None:return old
        return error('Стоимостной слой изменился. Обновите данные.',409)


def period():
    raw=request.args.get('days','30')
    if not raw.isascii() or not raw.isdigit() or len(raw)>3 or not 1<=int(raw)<=365:raise StockError('Период от 1 до 365 дней')
    return int(raw)


def pct(cost,revenue):
    return float((Decimal(cost)*100/Decimal(revenue)).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)) if revenue>0 else None


def allocate_net(order,items):
    """Largest remainder: distribute actual net revenue after order discount
    across surviving lines exactly; deterministic by line ID on equal remainder.
    Old inconsistent or header-only orders stay explicitly unallocated.
    """
    if not items or type(order.total_price) is not int or order.total_price<0 or type(order.discount_amount) is not int or order.discount_amount<0:return None
    if any(type(i.price) is not int or i.price<0 or type(i.quantity) is not int or i.quantity<=0 for i in items):return None
    gross={i.id:i.price*i.quantity*100 for i in items};total=sum(gross.values());net=order.total_price*100
    if total-order.discount_amount*100!=net:return None
    if total==0:return {i.id:0 for i in items} if net==0 else None
    result={};remainders=[]
    for i in items:
        value,remainder=divmod(net*gross[i.id],total);result[i.id]=value;remainders.append((remainder,i.id))
    left=net-sum(result.values())
    for _,ident in sorted(remainders,key=lambda p:(-p[0],p[1]))[:left]:result[ident]+=1
    return result


def empty_stats():return dict(revenue_kopecks=0,sold_portions=0,costed_portions=0,unknown_portions=0,costed_revenue_kopecks=0,costed_food_cost_kopecks=0,unknown_revenue_kopecks=0)


def add_stats(stats,item,revenue):
    stats['revenue_kopecks']+=revenue;stats['sold_portions']+=item.quantity
    if item.recipe_state=='consumed' and item.actual_food_cost_kopecks is not None:
        stats['costed_portions']+=item.quantity;stats['costed_revenue_kopecks']+=revenue;stats['costed_food_cost_kopecks']+=item.actual_food_cost_kopecks
    else:stats['unknown_portions']+=item.quantity;stats['unknown_revenue_kopecks']+=revenue


def finalize(stats):
    stats['costed_margin_kopecks']=stats['costed_revenue_kopecks']-stats['costed_food_cost_kopecks']
    stats['costed_food_cost_pct']=pct(stats['costed_food_cost_kopecks'],stats['costed_revenue_kopecks']) if stats['costed_portions'] else None
    full=stats['unknown_portions']==0 and stats['sold_portions']>0
    stats['food_cost_kopecks']=stats['costed_food_cost_kopecks'] if full else None
    stats['margin_kopecks']=stats['revenue_kopecks']-stats['costed_food_cost_kopecks'] if full else None
    stats['food_cost_pct']=pct(stats['costed_food_cost_kopecks'],stats['revenue_kopecks']) if full else None
    return stats


def profit_report(days):
    since,until,start,end=accounting_period(days)
    orders,reconciliation,projections=recorded_orders_for_period(since,until)
    stats=empty_stats();by_dish={};total_revenue=0;excluded=0
    for order in orders:
        total_revenue+=order.total_price*100
        active=[i for i in order.items if i.status!='cancelled'];allocated=allocate_net(order,active)
        if allocated is None:excluded+=1;continue
        for item in active:
            row=by_dish.setdefault(item.menu_item_id,dict(menu_item_id=item.menu_item_id,name=item.display_name,**empty_stats()))
            row['name']=item.display_name # latest paid snapshot on the stable dish ID
            add_stats(row,item,allocated[item.id]);add_stats(stats,item,allocated[item.id])
    # Cancelled prepared portions incur food cost, but never invented sales.
    waste_cost=waste_known=waste_unknown=0
    for item in OrderItem.query.filter(OrderItem.status=='cancelled',OrderItem.recipe_state=='consumed',OrderItem.cancelled_at>=since,OrderItem.cancelled_at<=until):
        if item.actual_food_cost_kopecks is None:waste_unknown+=item.quantity
        else:waste_known+=item.quantity;waste_cost+=item.actual_food_cost_kopecks
    summary=finalize(stats);summary.update(total_revenue_kopecks=total_revenue,allocated_revenue_kopecks=stats['revenue_kopecks'],
        unallocated_revenue_kopecks=total_revenue-stats['revenue_kopecks'],paid_orders_count=len(orders),excluded_order_count=excluded,
        wasted_known_cost_kopecks=waste_cost,wasted_known_portions=waste_known,wasted_unknown_portions=waste_unknown)
    # Refunds have monetary amounts but no approved line-level attribution.
    # Do not silently apportion them to a dish or reverse the food-cost ledger.
    refunds=period_refunds(since,until);channels=period_channel_totals(orders,refunds,projections)
    summary.update({k+'_kopecks':value*100 for k,value in channels.items()})
    summary.update(reconciliation_count=len(reconciliation),reconciliation_total_kopecks=sum(o.total_price*100 for o in reconciliation))
    if excluded: # do not label an allocated subset as the complete restaurant margin
        summary.update(food_cost_kopecks=None,margin_kopecks=None,food_cost_pct=None)
    return dict(days=days,start=start,end=end,summary=summary,dishes=[finalize(row) for row in sorted(by_dish.values(),key=lambda x:(-x['revenue_kopecks'],x['menu_item_id']))])


@bp.get('/api/costs/report')
@staff_required(*MANAGEMENT)
def report():
    try:return jsonify(profit_report(period()))
    except StockError as exc:return error(str(exc),exc.status)


def csv_file(buffer,name):return send_file(io.BytesIO(buffer.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name=name)


@bp.get('/api/costs/balances/export.csv')
@staff_required(*MANAGEMENT)
def export_balances():
    try:data=valuation_rows(optional_id('warehouse_id'))
    except StockError as exc:return error(str(exc),exc.status)
    buf=io.StringIO();writer=csv.writer(buf);writer.writerow(['Склад','Артикул','Товар','Базовая ед.','Количество','Оценено','Без стоимости','Известная стоимость, ₽','Полная стоимость, ₽','Слои согласованы'])
    for row in data['balances']:
        writer.writerow([safe_text(row['warehouse_name']),safe_text(row['sku']),safe_text(row['name']),row['base_unit'],row['quantity'],row['known_quantity'],row['unpriced_quantity'],money_text(row['known_cost_kopecks']),money_text(row['total_cost_kopecks']),'Да' if row['consistent'] else 'Нет'])
    return csv_file(buf,'stock_costs.csv')


@bp.get('/api/costs/report/export.csv')
@staff_required(*MANAGEMENT)
def export_report():
    try:data=profit_report(period())
    except StockError as exc:return error(str(exc),exc.status)
    buf=io.StringIO();writer=csv.writer(buf);s=data['summary']
    writer.writerow(['Рентабельность по учтённой оплате до возвратов; выручка минус сырьё, не чистая прибыль',data['start'],data['end']])
    writer.writerow(['Заказы с противоречивой записью оплаты, не включены в выручку',s['reconciliation_count'],money_text(s['reconciliation_total_kopecks'])])
    writer.writerow(['Выручка всего, ₽','Распределено по блюдам, ₽','Не распределено, ₽','Выручка с известной себестоимостью, ₽','Себестоимость известной части, ₽','Маржа известной части, ₽','Выручка без полной себестоимости, ₽'])
    writer.writerow([money_text(s[k]) for k in ('total_revenue_kopecks','allocated_revenue_kopecks','unallocated_revenue_kopecks','costed_revenue_kopecks','costed_food_cost_kopecks','costed_margin_kopecks','unknown_revenue_kopecks')])
    writer.writerow(['Наличные продажи, ₽','Карточные продажи, ₽','Возвраты наличными, ₽','Возвраты на карту, ₽','Нетто денежные поступления за период, ₽ (без распределения возвратов по блюдам)'])
    writer.writerow([money_text(s[k]) for k in ('cash_sales_kopecks','card_sales_kopecks','cash_refunds_kopecks','card_refunds_kopecks','net_revenue_kopecks')])
    writer.writerow(['Отменённые приготовленные порции: известный расход, ₽','Порции с неизвестной стоимостью']);writer.writerow([money_text(s['wasted_known_cost_kopecks']),s['wasted_unknown_portions']])
    writer.writerow(['Блюдо','Порции','Выручка, ₽','Порции с известной стоимостью','Выручка известной части, ₽','Себестоимость известной части, ₽','Маржа известной части, ₽','Food cost известной части, %','Порции без полной стоимости','Полная себестоимость, ₽','Полная маржа, ₽','Полный food cost, %'])
    for d in data['dishes']:
        writer.writerow([safe_text(d['name']),d['sold_portions'],money_text(d['revenue_kopecks']),d['costed_portions'],money_text(d['costed_revenue_kopecks']),money_text(d['costed_food_cost_kopecks']),money_text(d['costed_margin_kopecks']),d['costed_food_cost_pct'],d['unknown_portions'],money_text(d['food_cost_kopecks']),money_text(d['margin_kopecks']),d['food_cost_pct']])
    return csv_file(buf,f'food_cost_{data["days"]}d.csv')


def init_costs(app):app.register_blueprint(bp)
