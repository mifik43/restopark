"""Supplier purchasing: approval, partial acceptance and one atomic stock receipt.

Orders are internal plans, not financial obligations sent to suppliers. Only
an actual receipt changes physical stock. Warehouse and product locks are the
same as in the standing warehouse services.
"""
import csv
import hashlib
import io
import json
import uuid
from collections import defaultdict
from sqlalchemy import case,func
from sqlalchemy.exc import IntegrityError
from flask import Blueprint,jsonify,render_template,request,send_file
from models import db,utc_iso
from staff import staff_required,current_staff
from pos import valid_id,now_utc
from stock import (StockError,error,body,integer,printable,decimal_string,quantity,display,receipt_cost,lot_date,
    lock,lock_refs,require_revision,parse_document,create_draft,post_document,document_dict,product_dict,master_dict,
    optional_id,balance_rows,safe_text,MAX_BASE,MANAGEMENT,STOCK_ROLES)
from stock_models import StockWarehouse,StockProduct,StockSupplier,StockDocumentLine,StockOperation
from cost_models import MAX_SAFE
from batch_policy import business_date
from purchase_models import PurchaseOrder,PurchaseLine,PurchaseReceipt,PurchaseOperation

bp=Blueprint('purchases',__name__)
OPEN=('approved','partial')
STATES=('draft',*OPEN,'received','closed','cancelled')


def line_dict(l):
    return dict(product_id=l.product_id,sku=l.sku,name=l.name,unit=l.base_unit,ordered=display(l.base_unit,l.ordered_base),
        received=display(l.base_unit,l.received_base),remaining=display(l.base_unit,l.ordered_base-l.received_base),
        planned_cost_kopecks=l.planned_cost_kopecks)


def order_dict(o,full=False):
    planned=sum(l.planned_cost_kopecks or 0 for l in o.lines) if all(l.planned_cost_kopecks is not None for l in o.lines) else None
    data=dict(id=o.id,number=o.number,supplier_id=o.supplier_id,supplier_name=o.supplier_name,warehouse_id=o.warehouse_id,
        warehouse_name=o.warehouse_name,due_on=o.due_on.isoformat(),status=o.status,revision=o.revision,
        overdue=o.status in OPEN and o.due_on<business_date(),reason=o.reason,created_at=utc_iso(o.created_at),created_by=o.created_by_name,
        approved_at=utc_iso(o.approved_at),approved_by=o.approved_by_name,closed_at=utc_iso(o.closed_at),
        closed_by=o.closed_by_name,closed_reason=o.closed_reason,planned_cost_kopecks=planned,line_count=len(o.lines))
    if full:data['lines']=[line_dict(l) for l in o.lines]
    return data


def receipt_totals(order_id):
    count,known,unknown=db.session.query(func.count(StockDocumentLine.id),
        func.coalesce(func.sum(StockDocumentLine.receipt_cost_kopecks),0),
        func.count(case((StockDocumentLine.receipt_cost_kopecks.is_(None),1)))).join(
        PurchaseReceipt,PurchaseReceipt.document_id==StockDocumentLine.document_id).filter(PurchaseReceipt.order_id==order_id).one()
    return int(known),int(unknown),int(count)


@bp.get('/purchases')
@staff_required(*STOCK_ROLES)
def page():return render_template('purchases.html')


@bp.get('/api/purchases/catalog')
@staff_required(*STOCK_ROLES)
def catalog():
    return jsonify(products=[product_dict(p) for p in StockProduct.query.order_by(StockProduct.name,StockProduct.id)],
        warehouses=[master_dict(w) for w in StockWarehouse.query.order_by(StockWarehouse.name_key)],
        suppliers=[master_dict(s) for s in StockSupplier.query.order_by(StockSupplier.name_key)],today=business_date().isoformat())


@bp.get('/api/purchases/needs')
@staff_required(*STOCK_ROLES)
def needs():
    try:
        wh=optional_id('warehouse_id');warehouse=db.session.get(StockWarehouse,wh) if wh else None
        if not warehouse or not warehouse.active:raise StockError('Выберите действующий склад')
        today=business_date()
        remaining=PurchaseLine.ordered_base-PurchaseLine.received_base
        expected={pid:(int(total),int(late)) for pid,total,late in db.session.query(
            PurchaseLine.product_id,func.sum(remaining),func.sum(case((PurchaseOrder.due_on<today,remaining),else_=0)))
            .join(PurchaseOrder,PurchaseOrder.id==PurchaseLine.order_id)
            .filter(PurchaseOrder.warehouse_id==wh,PurchaseOrder.status.in_(OPEN)).group_by(PurchaseLine.product_id)}
        rows=[]
        for row in balance_rows(wh):
            # Reuse the warehouse's physical-batch reconciliation, not raw
            # aggregate quantity. A discrepancy suppresses a calculated need.
            unit=row['base_unit'];minimum,_=quantity(unit,unit,row['minimum_quantity'],True)
            usable=None if row['usable_quantity'] is None else quantity(unit,unit,row['usable_quantity'],True)[0]
            coming,late=expected.get(row['product_id'],(0,0))
            deficit=None if usable is None else max(0,minimum-usable)
            suggestion=None if deficit is None else max(0,deficit-coming)
            rows.append(dict(row,expected_quantity=display(unit,coming),overdue_quantity=display(unit,late),
                deficit_quantity=display(unit,deficit),suggested_quantity=display(unit,suggestion)))
        return jsonify(today=today.isoformat(),warehouse_id=wh,rows=rows)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/purchases/orders')
@staff_required(*STOCK_ROLES)
def orders():
    try:
        before=optional_id('before_id');wh=optional_id('warehouse_id');state=request.args.get('status','all')
        if state not in ('all','open',*STATES):raise StockError('Некорректный статус заказа')
        q=PurchaseOrder.query
        if before:q=q.filter(PurchaseOrder.id<before)
        if wh:q=q.filter(PurchaseOrder.warehouse_id==wh)
        if state=='open':q=q.filter(PurchaseOrder.status.in_(OPEN))
        elif state!='all':q=q.filter_by(status=state)
        rows=q.order_by(PurchaseOrder.id.desc()).limit(101).all()
        return jsonify(orders=[order_dict(o) for o in rows[:100]],next_before_id=rows[99].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/purchases/orders/<int:ident>')
@staff_required(*STOCK_ROLES)
def detail(ident):
    o=db.session.get(PurchaseOrder,ident) if valid_id(ident) else None
    if not o:return error('Заказ не найден',404)
    try:before=optional_id('before_receipt_id');before_op=optional_id('before_operation_id')
    except StockError as exc:return error(str(exc),exc.status)
    q=PurchaseReceipt.query.filter_by(order_id=ident)
    if before:q=q.filter(PurchaseReceipt.id<before)
    receipts=q.order_by(PurchaseReceipt.id.desc()).limit(101).all()
    known,unknown,count=receipt_totals(ident)
    oq=PurchaseOperation.query.filter_by(order_id=ident)
    if before_op:oq=oq.filter(PurchaseOperation.id<before_op)
    ops=oq.order_by(PurchaseOperation.id.desc()).limit(101).all()
    data=order_dict(o,True)
    variance=known-data['planned_cost_kopecks'] if o.status=='received' and count and not unknown and data['planned_cost_kopecks'] is not None else None
    return jsonify(order=data,cost_variance_kopecks=variance,receipts=[dict(id=r.id,document=document_dict(r.document,True)) for r in receipts[:100]],
        next_receipt_id=receipts[99].id if len(receipts)>100 else None,
        receipt_line_count=count,known_actual_cost_kopecks=known,actual_cost_kopecks=known if count and not unknown else None,
        operations=[dict(id=op.id,type=op.operation_type,actor=op.actor_name,reason=op.reason,created_at=utc_iso(op.created_at),detail=op.detail) for op in ops[:100]],
        operations_truncated=len(ops)>100,next_operation_id=ops[99].id if len(ops)>100 else None)


@bp.get('/api/purchases/orders/<int:ident>/export.csv')
@staff_required(*STOCK_ROLES)
def export(ident):
    o=db.session.get(PurchaseOrder,ident) if valid_id(ident) else None
    if not o:return error('Заказ не найден',404)
    buf=io.StringIO();w=csv.writer(buf)
    w.writerow(['Заказ','Поставщик','Склад','Ожидаемая дата','Артикул','Товар','Ед.','Заказано','Получено','Осталось','Плановая сумма, руб.'])
    for l in o.lines:
        cost=l.planned_cost_kopecks
        w.writerow([o.number,safe_text(o.supplier_name),safe_text(o.warehouse_name),o.due_on.isoformat(),safe_text(l.sku),
            safe_text(l.name),l.base_unit,display(l.base_unit,l.ordered_base),display(l.base_unit,l.received_base),
            display(l.base_unit,l.ordered_base-l.received_base),'' if cost is None else f'{cost//100}.{cost%100:02d}'])
    return send_file(io.BytesIO(buf.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name=o.number+'.csv')


def order_payload(data):
    wh,sup=data.get('warehouse_id'),data.get('supplier_id')
    if not valid_id(wh) or not valid_id(sup):raise StockError('Выберите склад и поставщика')
    due=lot_date(data.get('due_on'))
    if due is None:raise StockError('Укажите ожидаемую дату поставки')
    raw=data.get('lines')
    if not isinstance(raw,list) or not 1<=len(raw)<=100:raise StockError('Укажите от 1 до 100 товаров')
    lines=[];seen=set()
    for l in raw:
        if not isinstance(l,dict) or not valid_id(l.get('product_id')) or l['product_id'] in seen:
            raise StockError('Каждый товар должен быть указан ровно один раз')
        pid=l['product_id'];seen.add(pid);_,qty=decimal_string(l.get('quantity'))
        lines.append(dict(product_id=pid,quantity=qty,planned_cost_kopecks=receipt_cost(l.get('planned_cost'))))
    return dict(warehouse_id=wh,supplier_id=sup,due_on=due.isoformat(),lines=sorted(lines,key=lambda l:l['product_id']))


def parse(kind,ident):
    if ident is not None and not valid_id(ident):raise StockError('Заказ не найден',404)
    if request.content_length is not None and request.content_length>65536:raise StockError('Запрос слишком большой',413)
    data=body()
    try:
        parsed=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if parsed.version!=4:raise ValueError()
        key=str(parsed)
    except (ValueError,AttributeError):raise StockError('Требуется ключ операции UUID v4')
    p=dict(reason=printable(data.get('reason'),200))
    if kind!='create':
        if not integer(data.get('revision')):raise StockError('Требуется актуальная версия заказа')
        p['revision']=data['revision']
    if kind in ('create','edit'):p.update(order_payload(data))
    elif kind=='receive':
        # The supplier and warehouse always come from the locked order. Use
        # placeholders only to parse the standalone receipt-line payload.
        ref=printable(data.get('reference'),120)
        normalized=parse_document(dict(type='receipt',to_warehouse_id=1,supplier_id=1,reference=ref,lines=data.get('lines')))
        p.update(reference=ref,lines=normalized['lines'])
    digest=hashlib.sha256(json.dumps(dict(type=kind,id=ident,payload=p),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,p


def prior(key,digest,actor):
    op=PurchaseOperation.query.filter_by(request_key=key).one_or_none()
    if not op:return None
    if op.actor_id!=actor or op.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    result=dict(op.result);db.session.rollback();return jsonify(**result,replayed=True)


def values(p):
    wh,sup=p['warehouse_id'],p['supplier_id']
    due=lot_date(p['due_on'])
    if due<business_date():raise StockError('Ожидаемая дата не может быть в прошлом')
    warehouses,products,supplier=lock_refs(None,wh,sup,[l['product_id'] for l in p['lines']])
    lines=[]
    for l in p['lines']:
        prod=products[l['product_id']];ticks,_=quantity(prod.base_unit,prod.base_unit,l['quantity'])
        lines.append(PurchaseLine(product_id=prod.id,sku=prod.sku,name=prod.name,base_unit=prod.base_unit,
            ordered_base=ticks,planned_cost_kopecks=l['planned_cost_kopecks']))
    return dict(warehouse_id=wh,warehouse_name=warehouses[wh].name,supplier_id=sup,supplier_name=supplier.name,
        due_on=due,reason=p['reason']),lines


def close_order(o,who,reason,status):
    o.status=status;o.closed_at=now_utc();o.closed_by_id=who.id;o.closed_by_name=who.username;o.closed_reason=reason


def receive(o,p,who,key,digest):
    if o.status not in OPEN:raise StockError('Приёмка разрешена только по действующему утверждённому заказу',409)
    inv_key=p['reference'].casefold()
    if PurchaseReceipt.query.filter_by(order_id=o.id,invoice_key=inv_key).first():
        raise StockError('Эта накладная уже проведена по заказу',409)
    by_product={l.product_id:l for l in o.lines}
    asked=defaultdict(int)
    for l in p['lines']:
        norm=by_product.get(l['product_id'])
        if norm is None:raise StockError('Товар отсутствует в заказе')
        ticks,_=quantity(norm.base_unit,l['unit'],l['quantity']);asked[norm.product_id]+=ticks
        if asked[norm.product_id]>norm.ordered_base-norm.received_base:
            raise StockError(f'Превышен остаток к приёмке: {norm.name}. Оформите дополнительный заказ.',409)
    past_known,_,_=receipt_totals(o.id)
    if past_known+sum(l['receipt_cost_kopecks'] or 0 for l in p['lines'])>MAX_SAFE:raise StockError('Суммарная стоимость превышает допустимый предел',409)
    # This is an actual supplier receipt. Planned prices are NEVER copied into
    # actual receipt amounts, and the stock service validates batches/dates,
    # locks refs, updates balances and valuation inside this one transaction.
    payload=dict(type='receipt',from_warehouse_id=None,to_warehouse_id=o.warehouse_id,supplier_id=o.supplier_id,
        reference=p['reference'],reason=p['reason'],lines=p['lines'])
    doc,_=create_draft(payload,who)
    # The catalog locks have been taken by create_draft. Immutable units were
    # checked by the stock service already; no additional stock updates here.
    info=post_document(doc,who)
    receipt=PurchaseReceipt(order_id=o.id,document_id=doc.id,invoice_key=inv_key)
    db.session.add(receipt);db.session.flush()
    for pid,ticks in asked.items():by_product[pid].received_base+=ticks
    if all(l.received_base==l.ordered_base for l in o.lines):
        close_order(o,who,p['reason'],'received')
    else:o.status='partial'
    db.session.add(StockOperation(request_key=key,request_digest=digest,document_id=doc.id,actor_id=who.id,actor_name=who.username,
        operation_type='post',reason=p['reason'],detail=dict(info,purchase_order_id=o.id),result=dict(document_id=doc.id)))
    return receipt,doc


def operate(kind,ident=None):
    who=current_staff();actor=who.id;key=digest=None
    try:
        key,digest,p=parse(kind,ident)
        found=prior(key,digest,actor)
        if found is not None:return found
        receipt=doc=None;before=None
        if kind=='create':
            attrs,lines=values(p)
            o=PurchaseOrder(number='PO-'+uuid.uuid4().hex[:15].upper(),created_by_id=who.id,created_by_name=who.username,**attrs)
            o.lines=lines;db.session.add(o);db.session.flush()
        else:
            o=lock(PurchaseOrder,ident)
            found=prior(key,digest,actor)
            if found is not None:return found
            if o is None:raise StockError('Заказ не найден',404)
            require_revision(o,p);before=order_dict(o,True)
            if kind=='edit':
                if o.status!='draft':raise StockError('Изменять можно только черновик',409)
                attrs,lines=values(p);o.lines.clear();db.session.flush()
                for k,v in attrs.items():setattr(o,k,v)
                o.lines=lines
            elif kind=='approve':
                if o.status!='draft':raise StockError('Утвердить можно только черновик',409)
                if o.due_on<business_date():raise StockError('Обновите ожидаемую дату доставки',409)
                lock_refs(None,o.warehouse_id,o.supplier_id,[l.product_id for l in o.lines])
                o.status='approved';o.approved_at=now_utc();o.approved_by_id=who.id;o.approved_by_name=who.username
            elif kind=='receive':receipt,doc=receive(o,p,who,key,digest)
            elif kind=='close':
                if o.status!='partial':raise StockError('Закрыть недопоставку можно только после частичной приёмки',409)
                close_order(o,who,p['reason'],'closed')
            elif kind=='cancel':
                if o.status not in ('draft','approved'):raise StockError('Отмена возможна только до приёмки',409)
                close_order(o,who,p['reason'],'cancelled')
            o.revision+=1
        db.session.flush()
        result=dict(order_id=o.id)
        if receipt:result.update(receipt_id=receipt.id,document_id=doc.id)
        audit=dict(before=before,after=order_dict(o,True))
        if doc:audit['document_id']=doc.id
        db.session.add(PurchaseOperation(request_key=key,request_digest=digest,order_id=o.id,actor_id=actor,actor_name=who.username,
            operation_type=kind,reason=p['reason'],detail=audit,result=result))
        db.session.commit();return jsonify(**result,replayed=False)
    except (StockError,IntegrityError) as exc:
        db.session.rollback()
        if key is not None:
            found=prior(key,digest,actor)
            if found is not None:return found
        return error(str(exc),exc.status) if isinstance(exc,StockError) else error('Состояние изменилось. Обновите данные и повторите.',409)


@bp.post('/api/purchases/orders')
@staff_required(*MANAGEMENT)
def create_order():return operate('create')


@bp.post('/api/purchases/orders/<int:ident>/edit')
@staff_required(*MANAGEMENT)
def edit_order(ident):return operate('edit',ident)


@bp.post('/api/purchases/orders/<int:ident>/approve')
@staff_required(*MANAGEMENT)
def approve_order(ident):return operate('approve',ident)


@bp.post('/api/purchases/orders/<int:ident>/receive')
@staff_required(*STOCK_ROLES)
def receive_order(ident):return operate('receive',ident)


@bp.post('/api/purchases/orders/<int:ident>/close')
@staff_required(*MANAGEMENT)
def close_remaining(ident):return operate('close',ident)


@bp.post('/api/purchases/orders/<int:ident>/cancel')
@staff_required(*MANAGEMENT)
def cancel_order(ident):return operate('cancel',ident)


def init_purchases(app):app.register_blueprint(bp)
