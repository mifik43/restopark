"""Supplier intelligence: observed receipts, authored quotations, delivery facts.

A receipt is not a quotation and a quotation is not a receipt or a purchase
order. Quantities are integral stock ticks; rational comparison never relies
on rounded money displayed to a user.
"""
import csv
import hashlib
import io
import json
import uuid
from collections import defaultdict
from datetime import timedelta
from fractions import Fraction

from flask import Blueprint, jsonify, redirect, render_template, request, send_file, url_for
from sqlalchemy.exc import IntegrityError

from batch_policy import business_date
from models import db, utc_iso
from planning import local_utc
from pos import valid_id, now_utc
from purchase_models import PurchaseLine, PurchaseOrder, PurchaseReceipt
from staff import staff_required, current_staff
from stock import (MANAGEMENT, StockError, body, decimal_string, display,
                   error, integer, lock, lot_date, optional_id, printable,
                   quantity, receipt_cost, require_revision, safe_text, UNIT_FACTORS)
from stock_models import StockDocument, StockDocumentLine, StockProduct, StockSupplier
from supplier_models import SupplierOffer, SupplierOfferOperation

bp=Blueprint('suppliers',__name__)
HISTORY_LIMIT=100000
ORDER_LIMIT=5000
OFFER_LIMIT=10000
PAGE_SIZE=100
PERFORMANCE_STATES=('approved','partial','received','closed')


def round_fraction(value):
    """Round nonnegative rational amounts to nearest integer, halves upwards."""
    return (2*value.numerator+value.denominator)//(2*value.denominator)


def decimal_money(value):
    if value is None:return None
    raw=round_fraction(abs(Fraction(value)))
    return ('-' if value<0 and raw else '')+f'{raw//100}.{raw%100:02d}'


def unit_rate(base,amount,ticks):
    if amount is None or ticks<=0:return None
    return Fraction(amount*UNIT_FACTORS[base][base],ticks)


def date_window(days):
    today=business_date()
    return today-timedelta(days=days-1),today


def read_int(value,default,low,high):
    if value is None:return default
    if not isinstance(value,str) or not value.isascii() or not value.isdigit() or len(value)>10 or not low<=int(value)<=high:
        raise StockError('Некорректный диапазон или страница')
    return int(value)


def selected_catalog():
    pid=optional_id('product_id')
    sid=optional_id('supplier_id')
    p=db.session.get(StockProduct,pid) if pid is not None else None
    s=db.session.get(StockSupplier,sid) if sid is not None else None
    if pid is not None and not p:raise StockError('Товар не найден',404)
    if sid is not None and not s:raise StockError('Поставщик не найден',404)
    return p,s


def period_args():
    return read_int(request.args.get('days'),30,1,365),read_int(request.args.get('page'),1,1,100000)


def receipt_history(product,supplier,days):
    start,end=date_window(days)
    result=dict(start=start.isoformat(),end=end.isoformat(),unit=product.base_unit if product else None,
                suppliers=[],rows=[],unreconciled_lines=0)
    if not product:return result
    # Include standalone posted receipts as well as approved-order receipts.
    # No draft, planned cost, layer estimate or return is historical invoice price.
    q=db.session.query(StockDocument.id,StockDocument.number,StockDocument.reference,StockDocument.posted_at,
        StockDocument.supplier_id,StockDocument.supplier_name,StockDocument.to_warehouse_name,
        StockDocumentLine.quantity_base,StockDocumentLine.receipt_cost_kopecks,StockDocumentLine.base_unit,
        PurchaseReceipt.order_id).join(StockDocumentLine,StockDocumentLine.document_id==StockDocument.id
        ).outerjoin(PurchaseReceipt,PurchaseReceipt.document_id==StockDocument.id).filter(
        StockDocumentLine.product_id==product.id,StockDocument.doc_type=='receipt',StockDocument.status=='posted',
        StockDocument.posted_at>=local_utc(start),StockDocument.posted_at<local_utc(end+timedelta(days=1)),
        StockDocument.supplier_id.is_not(None))
    if supplier:q=q.filter(StockDocument.supplier_id==supplier.id)
    data=q.order_by(StockDocument.posted_at.desc(),StockDocument.id.desc(),StockDocumentLine.id).limit(HISTORY_LIMIT+1).all()
    if len(data)>HISTORY_LIMIT:raise StockError('Слишком много строк накладных. Сократите период или выберите поставщика.',422)
    groups={}
    bad=set()
    for r in data:
        if r.base_unit!=product.base_unit or r.quantity_base<=0 or (r.receipt_cost_kopecks is not None and r.receipt_cost_kopecks<0):
            bad.add(r.id);result['unreconciled_lines']+=1
            continue
        row=groups.setdefault(r.id,dict(document_id=r.id,number=r.number,reference=r.reference or '',
            posted_at=utc_iso(r.posted_at),day=business_date(r.posted_at).isoformat(),supplier_id=r.supplier_id,
            supplier_name=r.supplier_name,warehouse=r.to_warehouse_name,order_id=r.order_id,
            quantity=0,known_qty=0,known_cost=0,unknown_lines=0,line_count=0))
        row['quantity']+=int(r.quantity_base);row['line_count']+=1
        if r.receipt_cost_kopecks is None:row['unknown_lines']+=1
        else:row['known_qty']+=int(r.quantity_base);row['known_cost']+=int(r.receipt_cost_kopecks)
    summaries={}
    for doc_id,row in groups.items():
        # A document with inconsistent units is not partially advertised as valid.
        if doc_id in bad:continue
        row['rate']=unit_rate(product.base_unit,row['known_cost'],row['known_qty'])
        row['complete']=row['unknown_lines']==0
        summary=summaries.setdefault(row['supplier_id'],dict(supplier_id=row['supplier_id'],supplier_name=row['supplier_name'],
            qty=0,known_qty=0,known_cost=0,unknown_lines=0,documents=0,latest=[]))
        summary['qty']+=row['quantity'];summary['known_qty']+=row['known_qty'];summary['known_cost']+=row['known_cost']
        summary['unknown_lines']+=row['unknown_lines'];summary['documents']+=1
        if len(summary['latest'])<2:summary['latest'].append(row)
        result['rows'].append({k:v for k,v in row.items() if k not in ('quantity','known_qty','known_cost','rate') }|{
            'quantity':display(product.base_unit,row['quantity']),
            'known_quantity':display(product.base_unit,row['known_qty']),
            'unknown_quantity':display(product.base_unit,row['quantity']-row['known_qty']),
            'known_amount':decimal_money(row['known_cost']) if row['known_qty'] else None,
            'total_amount':decimal_money(row['known_cost']) if row['complete'] else None,
            'unit_price':decimal_money(row['rate']) if row['complete'] else None,
            'known_unit_price':decimal_money(row['rate'])})
    current={s.id:s.name for s in StockSupplier.query.filter(StockSupplier.id.in_(list(summaries))).all()} if summaries else {}
    for summary in summaries.values():
        latest=summary['latest'];a=latest[0];b=latest[1] if len(latest)>1 else None
        # The comparison is between the two latest receipts, not latest two
        # priced receipts. Missing prices remain unknown, no cherry-picking.
        complete=summary['unknown_lines']==0 and not bad
        delta=pct=None
        if b and a['complete'] and b['complete'] and not bad:
            delta=a['rate']-b['rate']
            if b['rate']>0:pct=decimal_money(delta*10000/b['rate'])
        rate=unit_rate(product.base_unit,summary['known_cost'],summary['known_qty'])
        result['suppliers'].append(dict(supplier_id=summary['supplier_id'],
            supplier_name=current.get(summary['supplier_id'],summary['supplier_name']),documents=summary['documents'],
            quantity=display(product.base_unit,summary['qty']),known_quantity=display(product.base_unit,summary['known_qty']),
            unknown_quantity=display(product.base_unit,summary['qty']-summary['known_qty']),
            known_amount=decimal_money(summary['known_cost']) if summary['known_qty'] else None,
            unit_price=decimal_money(rate) if complete else None,known_unit_price=decimal_money(rate),
            latest_price=decimal_money(a['rate']) if a['complete'] and not bad else None,
            previous_price=decimal_money(b['rate']) if b and b['complete'] and not bad else None,
            latest_day=a['day'],previous_day=b['day'] if b else None,
            delta=decimal_money(delta),change_percent=pct,price_increased=delta>0 if delta is not None else None))
    result['suppliers'].sort(key=lambda s:s['supplier_name'].casefold())
    return result


def offer_status(o,today,product,supplier):
    if o.withdrawn_at:return 'withdrawn'
    if not product or not product.active or product.base_unit!=o.base_unit or not supplier or not supplier.active:return 'inactive'
    if o.valid_from>today:return 'future'
    if o.valid_until<today:return 'expired'
    return 'active'


def offer_dict(o,status,matching=None,best=False):
    return dict(id=o.id,supplier_id=o.supplier_id,supplier_name=o.supplier_name,product_id=o.product_id,
        product_name=o.product_name,sku=o.sku,unit=o.base_unit,quantity=display(o.base_unit,o.quantity_base),
        total=decimal_money(o.total_kopecks),unit_price=decimal_money(unit_rate(o.base_unit,o.total_kopecks,o.quantity_base)),
        valid_from=o.valid_from.isoformat(),valid_until=o.valid_until.isoformat(),lead_days=o.lead_days,reference=o.reference,
        terms=o.terms,status=status,best=best,exact_quantity=matching,revision=o.revision,
        created_at=utc_iso(o.created_at),created_by=o.created_by_name,withdrawn_at=utc_iso(o.withdrawn_at),
        withdrawn_by=o.withdrawn_by_name,withdrawn_reason=o.withdrawn_reason)


def offer_comparison(product,supplier,target):
    today=business_date();result=dict(today=today.isoformat(),rows=[],target=target,unit=product.base_unit if product else None)
    if not product:return result
    ticks=None
    if target not in (None,''):
        ticks,_=quantity(product.base_unit,product.base_unit,target)
        result['target']=display(product.base_unit,ticks)
    q=SupplierOffer.query.filter_by(product_id=product.id)
    if supplier:q=q.filter_by(supplier_id=supplier.id)
    rows=q.order_by(SupplierOffer.id.desc()).limit(OFFER_LIMIT+1).all()
    if len(rows)>OFFER_LIMIT:raise StockError('Слишком много предложений. Уточните поставщика.',422)
    masters={s.id:s for s in StockSupplier.query.filter(StockSupplier.id.in_({o.supplier_id for o in rows})).all()} if rows else {}
    candidates=[(o,offer_status(o,today,product,masters.get(o.supplier_id))) for o in rows]
    exact=[o.total_kopecks for o,status in candidates if status=='active' and ticks is not None and o.quantity_base==ticks]
    best=min(exact) if exact else None
    # Valid exact-volume offers come first; otherwise rank by normalized rate
    # only, without implying the price applies to another quantity.
    candidates.sort(key=lambda pair:(0 if pair[1]=='active' and pair[0].quantity_base==ticks else
        1 if pair[1]=='active' else 2,unit_rate(pair[0].base_unit,pair[0].total_kopecks,pair[0].quantity_base) if pair[1]=='active' else Fraction(0),
        -pair[0].id))
    for o,status in candidates:
        matching=o.quantity_base==ticks if ticks is not None and o.base_unit==product.base_unit else None
        result['rows'].append(offer_dict(o,status,matching,status=='active' and matching is True and o.total_kopecks==best))
    result['exact_offer_count']=len(exact)
    return result


def delivery_performance(supplier,days):
    start,end=date_window(days);today=end
    q=db.session.query(PurchaseOrder.id,PurchaseOrder.supplier_id,PurchaseOrder.supplier_name,PurchaseOrder.warehouse_id,
        PurchaseOrder.number,PurchaseOrder.status,PurchaseOrder.due_on).filter(PurchaseOrder.status.in_(PERFORMANCE_STATES),
        PurchaseOrder.due_on>=start,PurchaseOrder.due_on<=end)
    if supplier:q=q.filter(PurchaseOrder.supplier_id==supplier.id)
    orders=q.order_by(PurchaseOrder.id.desc()).limit(ORDER_LIMIT+1).all()
    if len(orders)>ORDER_LIMIT:raise StockError('Слишком много заказов. Сократите период или выберите поставщика.',422)
    result=dict(start=start.isoformat(),end=end.isoformat(),suppliers=[],orders=[])
    if not orders:return result
    order_by_id={o.id:o for o in orders};ids=list(order_by_id)
    # Chunk to fit SQLite's lower bound-variable limits. Each actual receipt
    # line is checked against its order's supplier, warehouse and product.
    lines=defaultdict(dict)
    received=defaultdict(int);timely=defaultdict(int);invalid=set();count=0
    for pos in range(0,len(ids),300):
        subset=ids[pos:pos+300]
        for l in db.session.query(PurchaseLine.order_id,PurchaseLine.product_id,PurchaseLine.base_unit,
            PurchaseLine.ordered_base,PurchaseLine.received_base,PurchaseLine.name).filter(PurchaseLine.order_id.in_(subset)):
            lines[l.order_id][l.product_id]=l
        receipts=db.session.query(PurchaseReceipt.order_id,StockDocument.posted_at,StockDocument.status,
            StockDocument.doc_type,StockDocument.supplier_id,StockDocument.to_warehouse_id,StockDocumentLine.product_id,
            StockDocumentLine.base_unit,StockDocumentLine.quantity_base).join(StockDocument,StockDocument.id==PurchaseReceipt.document_id
            ).outerjoin(StockDocumentLine,StockDocumentLine.document_id==StockDocument.id).filter(
            PurchaseReceipt.order_id.in_(subset)).limit(HISTORY_LIMIT+1-count).all()
        count+=len(receipts)
        if count>HISTORY_LIMIT:raise StockError('Слишком много строк поставок. Сократите период.',422)
        for r in receipts:
            o=order_by_id[r.order_id];l=lines[r.order_id].get(r.product_id)
            if (r.doc_type!='receipt' or r.status!='posted' or r.posted_at is None or not l or
                r.supplier_id!=o.supplier_id or r.to_warehouse_id!=o.warehouse_id or
                r.base_unit!=l.base_unit or not r.quantity_base or r.quantity_base<=0):
                invalid.add(o.id);continue
            key=o.id,r.product_id
            received[key]+=int(r.quantity_base)
            if business_date(r.posted_at)<=o.due_on:timely[key]+=int(r.quantity_base)
    summaries={}
    for o in orders:
        s=summaries.setdefault(o.supplier_id,dict(supplier_id=o.supplier_id,supplier_name=o.supplier_name,
            orders=0,on_time=0,late_received=0,closed_short=0,overdue_open=0,pending=0,unknown=0))
        s['orders']+=1
        order_lines=lines[o.id]
        inconsistent=o.id in invalid or not order_lines or any(received[o.id,l.product_id]!=l.received_base or
            not 0<=l.received_base<=l.ordered_base for l in order_lines.values())
        full=bool(order_lines) and all(received[o.id,l.product_id]==l.ordered_base for l in order_lines.values())
        if inconsistent or (o.status=='received')!=full or (o.status=='closed' and full):
            bucket='unknown'
        elif full:
            bucket='on_time' if all(timely[o.id,l.product_id]==l.ordered_base for l in order_lines.values()) else 'late_received'
        elif o.status=='closed':bucket='closed_short'
        elif o.due_on<today:bucket='overdue_open'
        else:bucket='pending'
        s[bucket]+=1
        result['orders'].append(dict(order_id=o.id,number=o.number,supplier_name=o.supplier_name,
            due_on=o.due_on.isoformat(),status=bucket,short_lines=None if bucket=='unknown' else
            [dict(product_id=l.product_id,name=l.name,unit=l.base_unit,ordered=display(l.base_unit,l.ordered_base),
                received=display(l.base_unit,received[o.id,l.product_id])) for l in order_lines.values()
                if received[o.id,l.product_id]<l.ordered_base]))
    masters={s.id:s.name for s in StockSupplier.query.filter(StockSupplier.id.in_(list(summaries))).all()}
    for s in summaries.values():
        s['supplier_name']=masters.get(s['supplier_id'],s['supplier_name'])
        scored=s['on_time']+s['late_received']+s['closed_short']+s['overdue_open']
        s['evaluated']=scored
        # This is successful completion by the planned date among evaluated
        # orders, not a supplier service guarantee or causality claim.
        s['on_time_percent']=decimal_money(Fraction(s['on_time']*10000,scored)) if scored else None
        result['suppliers'].append(s)
    result['suppliers'].sort(key=lambda s:(s['on_time_percent'] is None,
        -Fraction(s['on_time'],s['evaluated']) if s['evaluated'] else 0,s['supplier_name'].casefold()))
    return result


def strict_form_int(value):
    return int(value) if isinstance(value,str) and value.isascii() and value.isdigit() and len(value)<=10 else None


def operation_key(raw):
    try:
        key=uuid.UUID(raw)
        if key.version!=4:raise ValueError()
        return str(key)
    except (ValueError,TypeError,AttributeError):raise StockError('Требуется ключ операции UUID v4')


def parse_offer(data):
    pid,sid=data.get('product_id'),data.get('supplier_id')
    if not valid_id(pid) or not valid_id(sid):raise StockError('Выберите поставщика и товар')
    unit=data.get('input_unit')
    if not isinstance(unit,str) or unit not in ('kg','g','l','ml','pcs'):raise StockError('Выберите единицу измерения')
    _,canonical=decimal_string(data.get('quantity'))
    total=receipt_cost(data.get('total'))
    if total is None:raise StockError('Введите указанную поставщиком сумму за весь объём')
    first=lot_date(data.get('valid_from'));last=lot_date(data.get('valid_until'))
    if first is None or last is None or first>last:raise StockError('Проверьте даты действия предложения')
    lead=data.get('lead_days')
    if lead is not None and not integer(lead,0,365):raise StockError('Срок поставки — целое число от 0 до 365 дней')
    return dict(product_id=pid,supplier_id=sid,input_unit=unit,quantity=canonical,total_kopecks=total,
        valid_from=first.isoformat(),valid_until=last.isoformat(),lead_days=lead,
        reference=printable(data.get('reference'),120),terms=printable(data.get('terms',''),200,False))


def prior_operation(key,digest,actor_id):
    op=SupplierOfferOperation.query.filter_by(request_key=key).one_or_none()
    if op is None:return None
    if op.actor_id!=actor_id or op.request_digest!=digest:raise StockError('Ключ уже использован для другой операции',409)
    offer=db.session.get(SupplierOffer,op.offer_id)
    if not offer:raise StockError('Запись операции не найдена',409)
    return dict(offer_id=offer.id,product_id=offer.product_id,replayed=True)


def perform(kind,ident,data,raw_key):
    key=operation_key(raw_key)
    if kind=='create':parsed=parse_offer(data)
    else:
        if not valid_id(ident):raise StockError('Предложение не найдено',404)
        if not integer(data.get('revision')):raise StockError('Требуется актуальная версия')
        parsed=dict(revision=data['revision'],reason=printable(data.get('reason'),200))
    digest=hashlib.sha256(json.dumps(dict(kind=kind,id=ident,payload=parsed),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    actor=current_staff();actor_id=actor.id
    try:
        old=prior_operation(key,digest,actor_id)
        if old is not None:return old
        # The stock service also takes product before supplier; keep ordering
        # consistent so concurrent catalog edits cannot make a new invalid offer.
        if kind=='create':
            product=lock(StockProduct,parsed['product_id']);supplier=lock(StockSupplier,parsed['supplier_id'])
            old=prior_operation(key,digest,actor_id)
            if old:return old
            if not product or not product.active or not supplier or not supplier.active:
                raise StockError('Товар или поставщик недоступен',409)
            ticks,_=quantity(product.base_unit,parsed['input_unit'],parsed['quantity'])
            offer=SupplierOffer(supplier_id=supplier.id,supplier_name=supplier.name,product_id=product.id,product_name=product.name,
                sku=product.sku,base_unit=product.base_unit,quantity_base=ticks,total_kopecks=parsed['total_kopecks'],
                valid_from=lot_date(parsed['valid_from']),valid_until=lot_date(parsed['valid_until']),
                lead_days=parsed['lead_days'],reference=parsed['reference'],terms=parsed['terms'],created_by_id=actor.id,created_by_name=actor.username)
            db.session.add(offer)
        else:
            offer=lock(SupplierOffer,ident)
            old=prior_operation(key,digest,actor_id)
            if old:return old
            if not offer:raise StockError('Предложение не найдено',404)
            require_revision(offer,parsed)
            if offer.withdrawn_at is not None:raise StockError('Предложение уже отозвано',409)
            offer.revision=1;offer.withdrawn_at=now_utc();offer.withdrawn_by_id=actor.id;offer.withdrawn_by_name=actor.username
            offer.withdrawn_reason=parsed['reason']
        db.session.flush()
        result=dict(offer_id=offer.id,product_id=offer.product_id,replayed=False)
        db.session.add(SupplierOfferOperation(request_key=key,request_digest=digest,offer_id=offer.id,
            actor_id=actor_id,actor_name=actor.username,operation_type=kind))
        db.session.commit()
        return result
    except IntegrityError:
        db.session.rollback()
        old=prior_operation(key,digest,actor_id)
        if old:return old
        raise StockError('Не удалось сохранить предложение: данные изменились.',409)


def bounded_body():
    if request.content_length is not None and request.content_length>16384:raise StockError('Запрос слишком большой',413)
    return body()


@bp.post('/api/suppliers/offers')
@staff_required(*MANAGEMENT)
def create_api():
    try:return jsonify(perform('create',None,bounded_body(),request.headers.get('Idempotency-Key')))
    except StockError as exc:return error(str(exc),exc.status)


@bp.post('/api/suppliers/offers/<int:ident>/withdraw')
@staff_required(*MANAGEMENT)
def withdraw_api(ident):
    try:return jsonify(perform('withdraw',ident,bounded_body(),request.headers.get('Idempotency-Key')))
    except StockError as exc:return error(str(exc),exc.status)


def paginated(data,key,page):
    count=len(data[key]);data=dict(data)
    data['has_more']=count>page*PAGE_SIZE;data['count']=count;data['page']=page
    data[key]=data[key][(page-1)*PAGE_SIZE:page*PAGE_SIZE]
    return data


@bp.get('/api/suppliers/history')
@staff_required(*MANAGEMENT)
def history_api():
    try:
        product,supplier=selected_catalog();days,page=period_args()
        if not product:raise StockError('Выберите товар')
        return jsonify(paginated(receipt_history(product,supplier,days),'rows',page))
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/suppliers/offers')
@staff_required(*MANAGEMENT)
def offers_api():
    try:
        product,supplier=selected_catalog();page=read_int(request.args.get('page'),1,1,100000)
        if not product:raise StockError('Выберите товар')
        return jsonify(paginated(offer_comparison(product,supplier,request.args.get('quantity')),'rows',page))
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/suppliers/performance')
@staff_required(*MANAGEMENT)
def performance_api():
    try:
        _,supplier=selected_catalog();days,page=period_args()
        return jsonify(paginated(delivery_performance(supplier,days),'orders',page))
    except StockError as exc:return error(str(exc),exc.status)


def page_data(tab,product,supplier,days,page,requested_quantity,error_text=None,form_values=None):
    if tab not in ('history','offers','performance'):raise StockError('Неизвестный раздел')
    products=StockProduct.query.order_by(StockProduct.name,StockProduct.id).all()
    suppliers=StockSupplier.query.order_by(StockSupplier.name_key,StockSupplier.id).all()
    if tab=='history':data=paginated(receipt_history(product,supplier,days),'rows',page)
    elif tab=='offers':data=paginated(offer_comparison(product,supplier,requested_quantity),'rows',page)
    else:data=paginated(delivery_performance(supplier,days),'orders',page)
    return render_template('suppliers.html',tab=tab,data=data,products=products,suppliers=suppliers,
        product=product,supplier=supplier,days=days,page_no=page,today=business_date().isoformat(),
        requested_quantity=requested_quantity or '',operation_key=str(uuid.uuid4()),new_key=lambda:str(uuid.uuid4()),
        error_text=error_text,form_values=form_values or {})


@bp.get('/suppliers')
@staff_required(*MANAGEMENT)
def page():
    try:
        tab=request.args.get('tab','history')
        product,supplier=selected_catalog();days,page_no=period_args()
        return page_data(tab,product,supplier,days,page_no,request.args.get('quantity',''))
    except StockError as exc:return error(str(exc),exc.status)


def form_error(exc,data):
    db.session.rollback()
    product=db.session.get(StockProduct,data.get('product_id')) if valid_id(data.get('product_id')) else None
    return page_data('offers',product,None,30,1,'',str(exc),data),exc.status


@bp.post('/suppliers/offers')
@staff_required(*MANAGEMENT)
def create_form():
    try:
        if request.content_length is not None and request.content_length>16384:raise StockError('Запрос слишком большой',413)
        payload=dict(request.form)
        payload['product_id']=strict_form_int(payload.get('product_id'))
        payload['supplier_id']=strict_form_int(payload.get('supplier_id'))
        lead=payload.get('lead_days','')
        payload['lead_days']=None if lead=='' else strict_form_int(lead)
        if lead!='' and payload['lead_days'] is None:raise StockError('Некорректный срок поставки')
        result=perform('create',None,payload,payload.get('request_key'))
        return redirect(url_for('suppliers.page',tab='offers',product_id=result['product_id']),303)
    except StockError as exc:
        return form_error(exc,locals().get('payload',{}))


@bp.post('/suppliers/offers/<int:ident>/withdraw')
@staff_required(*MANAGEMENT)
def withdraw_form(ident):
    try:
        if request.content_length is not None and request.content_length>16384:raise StockError('Запрос слишком большой',413)
        payload=dict(request.form)
        payload['revision']=strict_form_int(payload.get('revision'))
        result=perform('withdraw',ident,payload,payload.get('request_key'))
        return redirect(url_for('suppliers.page',tab='offers',product_id=result['product_id']),303)
    except StockError as exc:return form_error(exc,{})


@bp.get('/api/suppliers/history/export.csv')
@staff_required(*MANAGEMENT)
def history_export():
    try:
        product,supplier=selected_catalog();days,_=period_args()
        if not product:raise StockError('Выберите товар')
        data=receipt_history(product,supplier,days)
        buf=io.StringIO();w=csv.writer(buf)
        w.writerow(['Товар','Артикул','Ед.','Дата начала','Дата конца','Несогласованные строки'])
        w.writerow([safe_text(product.name),safe_text(product.sku),product.base_unit,data['start'],data['end'],data['unreconciled_lines']])
        w.writerow(['Накладная','Дата','Поставщик','Склад','Внешний документ','Объём','Оценено','Без цены',
            'Полная сумма (руб.)','Известная сумма (руб.)','Полная цена единицы (руб.)','Цена оценённой части (руб.)'])
        for r in data['rows']:
            w.writerow([safe_text(r['number']),r['day'],safe_text(r['supplier_name']),safe_text(r['warehouse']),safe_text(r['reference']),
                r['quantity'],r['known_quantity'],r['unknown_quantity'],r['total_amount'],r['known_amount'],r['unit_price'],r['known_unit_price']])
        return send_file(io.BytesIO(buf.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name='supplier-price-history.csv')
    except StockError as exc:return error(str(exc),exc.status)


def init_suppliers(app):
    app.register_blueprint(bp)
