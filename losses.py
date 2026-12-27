"""Management-only loss and yield analytics, never changes stock or invoices.

Manual write-offs and count shortages are distinct from supplier returns,
recipe consumption, completed sales and production inputs. Canceled prepared
portions use their immutable per-line cost (including after a bill split).
Yield deviation is physical output, not an inferred monetary loss.
"""
import csv
import io
from datetime import timedelta
from flask import Blueprint, jsonify, render_template, request, Response
from sqlalchemy import case, func, or_
from models import db, Order, OrderItem, MenuItem, utc_iso
from stock_models import StockWarehouse, StockProduct, StockDocument, StockMovement
from recipe_models import RecipeVersion
from production_models import ProductionCard, ProductionRun
from settlement_models import SupplierReturn
from stock import MANAGEMENT, StockError, error, optional_id, display, safe_text
from staff import staff_required
from batch_policy import business_date
from planning import local_utc, number_arg
from costs import money_text

bp=Blueprint('losses',__name__)
PAGE=100
KINDS={'writeoff':'Ручные списания','shortage':'Недостачи инвентаризации',
       'prepared':'Отменённые после начала приготовления','yield':'Выход производства'}


def filters():
    days=number_arg('days',30,1,365)
    kind=request.args.get('kind','writeoff')
    if kind not in KINDS:raise StockError('Некорректный вид отчёта')
    warehouse_id=optional_id('warehouse_id')
    if warehouse_id is not None and db.session.get(StockWarehouse,warehouse_id) is None:
        raise StockError('Склад не найден',404)
    return days,kind,warehouse_id,optional_id('before_id')


def dates(days):
    today=business_date()
    start=today-timedelta(days=days-1)
    return start,today,local_utc(start),local_utc(today+timedelta(days=1))


def stock_base(since,until,warehouse_id,kind):
    # A supplier return is a physical writeoff with an explicit linked return
    # record, not a commercial loss. Link by FK, never infer from free text.
    movement=StockMovement
    q=db.session.query(movement).join(StockDocument,StockDocument.id==movement.document_id).filter(
        movement.origin=='manual',movement.delta_base<0,
        movement.document_type==('writeoff' if kind=='writeoff' else 'inventory'),
        StockDocument.status=='posted',movement.created_at>=since,movement.created_at<until)
    if kind=='writeoff':
        q=q.filter(~db.session.query(SupplierReturn.id).filter(SupplierReturn.document_id==movement.document_id).exists())
    if warehouse_id:q=q.filter(movement.warehouse_id==warehouse_id)
    return q


def stock_summary(q):
    m=StockMovement
    unpriced=case((m.cost_kopecks.is_(None),func.coalesce(m.unpriced_quantity_base,-m.delta_base)),else_=0)
    count,known,unknown=q.with_entities(func.count(m.id),
        func.coalesce(func.sum(func.coalesce(m.known_cost_kopecks,m.cost_kopecks,0)),0),
        func.count(case((m.cost_kopecks.is_(None),1)))).one()
    rows=[]
    for pid,name,unit,qty,missing,money,n_unknown in q.join(StockProduct,StockProduct.id==m.product_id).with_entities(
        m.product_id,StockProduct.name,m.base_unit,func.sum(-m.delta_base),func.sum(unpriced),
        func.sum(func.coalesce(m.known_cost_kopecks,m.cost_kopecks,0)),
        func.count(case((m.cost_kopecks.is_(None),1)))).group_by(m.product_id,StockProduct.name,m.base_unit):
        rows.append(dict(product_id=pid,name=name,unit=unit,quantity=display(unit,int(qty)),
            unknown_quantity=display(unit,int(missing)),known_cost=money_text(int(money)),total_cost=money_text(int(money)) if not n_unknown else None))
    rows.sort(key=lambda row:(row['name'].casefold(),row['product_id']))
    return dict(count=int(count),known_cost=money_text(int(known)),total_cost=money_text(int(known)) if count and not unknown else None,
        unknown_positions=int(unknown),groups=rows)


def prepared_base(since,until,warehouse_id):
    i=OrderItem
    q=db.session.query(i).outerjoin(RecipeVersion,RecipeVersion.id==i.recipe_version_id).join(Order,Order.id==i.order_id).filter(
        i.status=='cancelled',or_(i.recipe_state=='consumed',i.started_at.is_not(None),i.ready_at.is_not(None)),
        i.cancelled_at>=since,i.cancelled_at<until,i.quantity>0)
    if warehouse_id:q=q.filter(RecipeVersion.warehouse_id==warehouse_id)
    return q


def prepared_summary(q):
    i=OrderItem
    cost=func.coalesce(i.known_food_cost_kopecks,i.actual_food_cost_kopecks,0)
    count,portions,known,missing=q.with_entities(func.count(i.id),func.coalesce(func.sum(i.quantity),0),
        func.coalesce(func.sum(cost),0),func.coalesce(func.sum(case((i.actual_food_cost_kopecks.is_(None),i.quantity),else_=0)),0)).one()
    rows=[]
    for mid,name,qty,money,unknown in q.join(MenuItem,MenuItem.id==i.menu_item_id).with_entities(i.menu_item_id,MenuItem.name,func.sum(i.quantity),func.sum(cost),
        func.sum(case((i.actual_food_cost_kopecks.is_(None),i.quantity),else_=0))).group_by(i.menu_item_id,MenuItem.name):
        rows.append(dict(menu_item_id=mid,name=name,portions=int(qty),
            unknown_portions=int(unknown),known_cost=money_text(int(money)),
            total_cost=money_text(int(money)) if not unknown else None))
    rows.sort(key=lambda row:(row['name'].casefold(),row['menu_item_id']))
    return dict(count=int(count),portions=int(portions),known_cost=money_text(int(known)),
        unknown_portions=int(missing),total_cost=money_text(int(known)) if count and not missing else None,groups=rows)


def production_base(since,until,warehouse_id):
    q=db.session.query(ProductionRun).join(StockDocument,StockDocument.id==ProductionRun.document_id).join(
        ProductionCard,ProductionCard.id==ProductionRun.card_id).filter(StockDocument.status=='posted',
        StockDocument.posted_at>=since,StockDocument.posted_at<until)
    if warehouse_id:q=q.filter(StockDocument.to_warehouse_id==warehouse_id)
    return q


def production_summary(q):
    r=ProductionRun;c=ProductionCard
    short=r.planned_output_base-r.actual_output_base
    count,low,high=q.with_entities(func.count(r.id),func.count(case((short>0,1))),func.count(case((short<0,1)))).one()
    rows=[]
    for pid,name,unit,n,plan,actual,deficit,surplus in q.join(StockProduct,StockProduct.id==c.output_product_id).with_entities(c.output_product_id,StockProduct.name,c.output_unit,func.count(r.id),
        func.sum(r.planned_output_base),func.sum(r.actual_output_base),func.sum(case((short>0,short),else_=0)),
        func.sum(case((short<0,-short),else_=0))).group_by(c.output_product_id,StockProduct.name,c.output_unit):
        rows.append(dict(product_id=pid,name=name,unit=unit,count=int(n),planned=display(unit,int(plan)),
            actual=display(unit,int(actual)),short=display(unit,int(deficit)),extra=display(unit,int(surplus))))
    rows.sort(key=lambda row:(row['name'].casefold(),row['product_id']))
    return dict(count=int(count),below_plan=int(low),above_plan=int(high),groups=rows)


def details(query,kind,before):
    result=[]
    if kind in ('writeoff','shortage'):
        m=StockMovement
        if before:query=query.filter(m.id<before)
        rows=query.with_entities(m.id,m.document_id,m.document_number,m.name,m.sku,m.base_unit,m.warehouse_name,
            m.delta_base,m.known_cost_kopecks,m.cost_kopecks,m.created_at,StockDocument.reason,StockDocument.posted_by_name).order_by(m.id.desc()).limit(PAGE+1).all()
        for row in rows[:PAGE]:
            known=row.known_cost_kopecks if row.known_cost_kopecks is not None else row.cost_kopecks
            result.append(dict(id=row.id,document_id=row.document_id,number=row.document_number,name=row.name,sku=row.sku,
                warehouse=row.warehouse_name,quantity=display(row.base_unit,-row.delta_base),unit=row.base_unit,
                known_cost=money_text(known) if known is not None else None,total_cost=money_text(row.cost_kopecks) if row.cost_kopecks is not None else None,
                created_at=utc_iso(row.created_at),reason=row.reason,actor=row.posted_by_name))
    elif kind=='prepared':
        i=OrderItem
        if before:query=query.filter(i.id<before)
        rows=query.with_entities(i.id,i.consumption_document_id,i.menu_item_id,i.item_name,i.quantity,i.known_food_cost_kopecks,
            i.actual_food_cost_kopecks,i.cancelled_at,i.cancel_reason,Order.order_number,RecipeVersion.warehouse_name).order_by(i.id.desc()).limit(PAGE+1).all()
        for row in rows[:PAGE]:
            known=row.known_food_cost_kopecks
            result.append(dict(id=row.id,document_id=row.consumption_document_id,number=row.order_number,
                name=row.item_name or 'Блюдо #'+str(row.menu_item_id),quantity=str(row.quantity),unit='portion',warehouse=row.warehouse_name,
                known_cost=money_text(known) if known is not None else None,
                total_cost=money_text(row.actual_food_cost_kopecks) if row.actual_food_cost_kopecks is not None else None,
                created_at=utc_iso(row.cancelled_at),reason=row.cancel_reason))
    else:
        r=ProductionRun;c=ProductionCard
        if before:query=query.filter(r.id<before)
        rows=query.with_entities(r.id,r.document_id,StockDocument.number,c.output_name,c.output_unit,
            StockDocument.to_warehouse_name,r.planned_output_base,r.actual_output_base,StockDocument.posted_at,
            StockDocument.reason,StockDocument.posted_by_name).order_by(r.id.desc()).limit(PAGE+1).all()
        for row in rows[:PAGE]:
            result.append(dict(id=row.id,document_id=row.document_id,number=row.number,name=row.output_name,unit=row.output_unit,
                warehouse=row.to_warehouse_name,planned=display(row.output_unit,row.planned_output_base),quantity=display(row.output_unit,row.actual_output_base),
                deviation=display(row.output_unit,row.actual_output_base-row.planned_output_base),created_at=utc_iso(row.posted_at),reason=row.reason,actor=row.posted_by_name))
    return result,result[-1]['id'] if len(rows)>PAGE else None


def report(days,kind,warehouse_id,before):
    start,today,since,until=dates(days)
    queries={'writeoff':stock_base(since,until,warehouse_id,'writeoff'),
             'shortage':stock_base(since,until,warehouse_id,'shortage'),
             'prepared':prepared_base(since,until,warehouse_id),
             'yield':production_base(since,until,warehouse_id)}
    summaries={'writeoff':stock_summary(queries['writeoff']),'shortage':stock_summary(queries['shortage']),
               'prepared':prepared_summary(queries['prepared']),'yield':production_summary(queries['yield'])}
    rows,next_before=details(queries[kind],kind,before)
    return dict(start=start.isoformat(),end=today.isoformat(),days=days,kind=kind,warehouse_id=warehouse_id,
        summaries=summaries,details=rows,next_before_id=next_before)


@bp.get('/losses')
@staff_required(*MANAGEMENT)
def page():
    try:
        args=filters();data=report(*args)
        warehouses=StockWarehouse.query.order_by(StockWarehouse.name_key).all()
        return render_template('losses.html',data=data,kinds=KINDS,warehouses=warehouses)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/losses/report')
@staff_required(*MANAGEMENT)
def api():
    try:return jsonify(report(*filters()))
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/losses/export.csv')
@staff_required(*MANAGEMENT)
def export():
    try:data=report(*filters())
    except StockError as exc:return error(str(exc),exc.status)
    buf=io.StringIO();writer=csv.writer(buf)
    kind=data['kind']
    writer.writerow([KINDS[kind],data['start'],data['end'],'Склад',data['warehouse_id'] or 'Все'])
    if kind=='yield':
        keys=('name','unit','count','planned','actual','short','extra')
    elif kind=='prepared':
        keys=('name','portions','unknown_portions','known_cost','total_cost')
    else:
        keys=('name','unit','quantity','unknown_quantity','known_cost','total_cost')
    labels=dict(name='Наименование',unit='Единица',count='Операции',planned='План',actual='Факт',
        short='Недовыход',extra='Сверх плана',portions='Порции',unknown_portions='Порции без полной цены',
        quantity='Количество',unknown_quantity='Количество без цены',known_cost='Известная стоимость, ₽',total_cost='Полная стоимость, ₽')
    writer.writerow([labels[k] for k in keys])
    for row in data['summaries'][kind]['groups']:
        writer.writerow([safe_text(row[k]) for k in keys])
    return Response(buf.getvalue().encode('utf-8-sig'),mimetype='text/csv',
        headers={'Content-Disposition':'attachment; filename=losses-summary.csv'})


def init_losses(app):
    app.register_blueprint(bp)
