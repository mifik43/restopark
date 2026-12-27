"""Explicit supplier return postings plus manual, document-backed settlements.

A return adjusts stock via the standard targeted writeoff ledger, using its
original receipt identity. It creates no fictitious payable or financial credit.
Financial entries are separate assertions by an authorised manager, with no
external transfer or automatic payment.
"""
import csv
import hashlib
import io
import json
import unicodedata
import uuid
from flask import Blueprint,jsonify,render_template,request,send_file
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from models import db,utc_iso
from stock_models import StockWarehouse,StockProduct,StockSupplier,StockDocument,StockMovement,StockOperation
from cost_models import StockCostLayer
from settlement_models import SupplierReturn,SupplierEntry,SupplierLedgerOperation
from staff import staff_required,current_staff
from pos import valid_id
from stock import (MANAGEMENT,STOCK_ROLES, StockError,error,body,printable,optional_id,integer,
                    decimal_string,quantity,display,receipt_cost,lot_date,business_date,lock,lock_refs,
                    create_draft,post_document,safe_text)

bp=Blueprint('supplier_settlements',__name__)
LIMIT=100


@bp.after_request
def no_cache(response):
    response.headers['Cache-Control']='no-store'
    response.headers['X-Robots-Tag']='noindex, nofollow'
    return response


def reference_key(value):
    key=unicodedata.normalize('NFKC',value).casefold()
    if len(key)>360:raise StockError('Слишком длинное значение основания')
    return key


def key_and_digest(kind,payload):
    try:
        key=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if key.version!=4:raise ValueError()
    except (ValueError,TypeError):raise StockError('Требуется уникальный ключ операции UUID v4')
    return str(key),hashlib.sha256(json.dumps({'type':kind,'payload':payload},sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def prior(key,digest,who_id):
    op=SupplierLedgerOperation.query.filter_by(request_key=key).one_or_none()
    if op is None:return None
    if op.actor_id!=who_id or op.request_digest!=digest:raise StockError('Ключ уже использован для другой операции',409)
    result={'return_id':op.return_id} if op.return_id else {'entry_id':op.entry_id}
    db.session.rollback()
    return jsonify(**result,replayed=True)


def apply(kind,parse,mutate):
    who=current_staff();actor_id=who.id;key=digest=None
    try:
        payload=parse(body())
        key,digest=key_and_digest(kind,payload)
        existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        result=mutate(payload,key,digest,who)
        if not isinstance(result,dict):return result
        db.session.add(SupplierLedgerOperation(request_key=key,request_digest=digest,actor_id=actor_id,**result))
        db.session.commit()
        return jsonify(**result,replayed=False)
    except (StockError,IntegrityError) as exc:
        db.session.rollback()
        if key is not None:
            try:
                existing=prior(key,digest,actor_id)
                if existing is not None:return existing
            except StockError as prior_exc:
                return error(str(prior_exc),prior_exc.status)
        if isinstance(exc,StockError):return error(str(exc),exc.status)
        return error('Операция уже проведена или данные изменились. Обновите журнал.',409)


def fields(data):
    reference=printable(data.get('reference'),120)
    return dict(reference=reference,reference_key=reference_key(reference),reason=printable(data.get('reason'),200))


def return_layers_query():
    receipt_move=aliased(StockMovement)
    doc=aliased(StockDocument)
    return db.session.query(StockCostLayer,StockWarehouse,StockProduct,doc).join(
        StockWarehouse,StockWarehouse.id==StockCostLayer.warehouse_id).join(
        StockProduct,StockProduct.id==StockCostLayer.product_id).join(
        receipt_move,receipt_move.id==StockCostLayer.receipt_movement_id).join(doc,doc.id==receipt_move.document_id).filter(
            StockCostLayer.origin.in_(('receipt','transfer')),StockCostLayer.remaining_quantity_base>0,
            StockWarehouse.active.is_(True),StockProduct.active.is_(True),
            doc.doc_type=='receipt',doc.status=='posted',doc.supplier_id.is_not(None),
            receipt_move.product_id==StockCostLayer.product_id,receipt_move.delta_base>0,
            receipt_move.warehouse_id==doc.to_warehouse_id)


def layer_dict(layer,w,p,doc):
    return dict(id=layer.id,revision=layer.revision,warehouse_id=w.id,warehouse_name=w.name,
        product_id=p.id,name=p.name,sku=p.sku,unit=p.base_unit,remaining=display(p.base_unit,layer.remaining_quantity_base),
        batch_code=layer.batch_code,expires_on=layer.expires_on.isoformat() if layer.expires_on else None,
        supplier_id=doc.supplier_id,supplier_name=doc.supplier_name,receipt_document_id=doc.id,receipt_number=doc.number,
        receipt_reference=doc.reference)


def return_dict(r,doc,receipt,line,manager=False):
    result=dict(id=r.id,document_id=r.document_id,number=doc.number,receipt_document_id=r.receipt_document_id,
        receipt_number=receipt.number,receipt_reference=receipt.reference,layer_id=r.layer_id,supplier_id=r.supplier_id,
        supplier_name=r.supplier_name,warehouse_name=doc.from_warehouse_name,name=line.name,sku=line.sku,
        unit=line.base_unit,quantity=display(line.base_unit,r.quantity_base),reference=r.reference,reason=r.reason,
        actor=r.actor_name,created_at=utc_iso(r.created_at))
    if manager:result['cost_kopecks']=r.cost_kopecks
    return result


@bp.get('/supplier-returns')
@staff_required(*STOCK_ROLES)
def returns_page():return render_template('supplier_returns.html')


@bp.get('/api/supplier-returns/layers')
@staff_required(*STOCK_ROLES)
def return_layers():
    try:
        q=return_layers_query()
        for attr,name in ((StockCostLayer.warehouse_id,'warehouse_id'),(StockCostLayer.product_id,'product_id'),(StockCostLayer.id,'layer_id')):
            value=optional_id(name)
            if value is not None:q=q.filter(attr==value)
        supplier=optional_id('supplier_id')
        if supplier is not None:
            # The receipt is already joined, but its alias is local to the
            # query; select permitted origin movements explicitly.
            q=q.filter(StockCostLayer.receipt_movement_id.in_(db.session.query(StockMovement.id).join(
                StockDocument,StockDocument.id==StockMovement.document_id).filter(StockDocument.supplier_id==supplier)))
        before=optional_id('before_id')
        if before is not None:q=q.filter(StockCostLayer.id<before)
        rows=q.order_by(StockCostLayer.id.desc()).limit(LIMIT+1).all()
        return jsonify(layers=[layer_dict(*row) for row in rows[:LIMIT]],next_before_id=rows[LIMIT-1][0].id if len(rows)>LIMIT else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/supplier-returns')
@staff_required(*STOCK_ROLES)
def returns():
    try:
        receipt=aliased(StockDocument);doc=aliased(StockDocument)
        from stock_models import StockDocumentLine
        q=db.session.query(SupplierReturn,doc,receipt,StockDocumentLine).join(doc,doc.id==SupplierReturn.document_id).join(
            receipt,receipt.id==SupplierReturn.receipt_document_id).join(StockDocumentLine,StockDocumentLine.document_id==doc.id)
        filters=((SupplierReturn.supplier_id,'supplier_id'),(SupplierReturn.id,'return_id'),(SupplierReturn.receipt_document_id,'receipt_document_id'))
        for attr,name in filters:
            v=optional_id(name)
            if v is not None:q=q.filter(attr==v)
        before=optional_id('before_id')
        if before is not None:q=q.filter(SupplierReturn.id<before)
        rows=q.order_by(SupplierReturn.id.desc()).limit(LIMIT+1).all()
        return jsonify(returns=[return_dict(*row,current_staff().role in MANAGEMENT) for row in rows[:LIMIT]],
            next_before_id=rows[LIMIT-1][0].id if len(rows)>LIMIT else None)
    except StockError as exc:return error(str(exc),exc.status)


def parse_return(data):
    if not valid_id(data.get('layer_id')) or not integer(data.get('layer_revision')):
        raise StockError('Выберите исходную партию и актуальную версию')
    _,canonical=decimal_string(data.get('quantity'))
    return dict(**fields(data),layer_id=data['layer_id'],layer_revision=data['layer_revision'],quantity=canonical)


def post_return(payload,key,digest,who):
    ident=payload['layer_id']
    row=return_layers_query().filter(StockCostLayer.id==ident).first()
    if not row:raise StockError('Нет остатка с подтверждённым приходом от поставщика',409)
    layer,w,p,receipt=row
    wh_id,pid,supplier_id,receipt_id=w.id,p.id,receipt.supplier_id,receipt.id
    # Match the warehouse/product/supplier ordering of the stock posting engine.
    # An inactive supplier may still accept a return of its old stock.
    lock_refs(wh_id,None,None,[pid])
    supplier=lock(StockSupplier,supplier_id)
    if not supplier:raise StockError('Исходный поставщик не найден',409)
    existing=prior(key,digest,who.id)
    if existing is not None:return existing
    layer=db.session.get(StockCostLayer,ident,populate_existing=True)
    if (layer.warehouse_id!=wh_id or layer.product_id!=pid or layer.revision!=payload['layer_revision']
            or layer.receipt_movement_id is None):raise StockError('Партия изменилась. Обновите журнал.',409)
    ticks,canonical=quantity(p.base_unit,p.base_unit,payload['quantity'])
    if ticks>layer.remaining_quantity_base:raise StockError('Количество возврата превышает остаток партии',409)
    if SupplierReturn.query.filter_by(supplier_id=supplier_id,layer_id=ident,reference_key=payload['reference_key']).first():
        raise StockError('Возврат с таким основанием по этой партии уже проведён',409)
    # This intentionally uses a single-line targeted writeoff, including expired
    # lots. A returned lot cannot be sold, and no new historical lot is created.
    stock_payload=dict(type='writeoff',from_warehouse_id=wh_id,to_warehouse_id=None,supplier_id=None,
        reason=payload['reason'],reference=payload['reference'],lines=[dict(product_id=pid,unit=p.base_unit,quantity=canonical,
            receipt_cost_kopecks=None,target_layer_id=ident,target_layer_revision=layer.revision)])
    doc,_=create_draft(stock_payload,who)
    doc.number='RT-'+uuid.uuid4().hex[:12].upper()
    detail=post_document(doc,who)
    movement=StockMovement.query.filter_by(document_id=doc.id).one()
    ret=SupplierReturn(document_id=doc.id,receipt_document_id=receipt_id,receipt_movement_id=layer.receipt_movement_id,
        layer_id=ident,supplier_id=supplier_id,supplier_name=receipt.supplier_name or supplier.name,reference=payload['reference'],
        reference_key=payload['reference_key'],reason=payload['reason'],quantity_base=ticks,cost_kopecks=movement.cost_kopecks,
        actor_id=who.id,actor_name=who.username)
    db.session.add(ret);db.session.flush()
    detail['supplier_return']=dict(id=ret.id,supplier_id=supplier_id,receipt_document_id=receipt_id,layer_id=ident)
    db.session.add(StockOperation(request_key=key,request_digest=digest,document_id=doc.id,actor_id=who.id,
        actor_name=who.username,operation_type='post',reason=payload['reason'],detail=detail,result={'document_id':doc.id}))
    return {'return_id':ret.id}


@bp.post('/api/supplier-returns')
@staff_required(*MANAGEMENT)
def create_return():return apply('return',parse_return,post_return)


@bp.get('/supplier-settlements')
@staff_required(*MANAGEMENT)
def ledger_page():return render_template('supplier_settlements.html')


def entry_dict(e,reversed_by=None):
    return dict(id=e.id,supplier_id=e.supplier_id,supplier_name=e.supplier_name,kind=e.kind,delta_kopecks=e.delta_kopecks,
        document_date=e.document_date.isoformat(),reference=e.reference,reason=e.reason,receipt_document_id=e.receipt_document_id,
        return_id=e.return_id,reverses_id=e.reverses_id,reversed_by=reversed_by,actor=e.actor_name,created_at=utc_iso(e.created_at))


@bp.get('/api/supplier-settlements/suppliers')
@staff_required(*MANAGEMENT)
def supplier_balances():
    # An absent journal is explicitly 'not established', never inferred zero.
    totals=db.session.query(SupplierEntry.supplier_id,func.count(SupplierEntry.id),func.sum(SupplierEntry.delta_kopecks)).group_by(SupplierEntry.supplier_id).all()
    lookup={i:(n,int(v)) for i,n,v in totals}
    return jsonify(today=business_date().isoformat(),suppliers=[dict(id=s.id,name=s.name,active=s.active,entry_count=lookup.get(s.id,(0,None))[0],
        net_kopecks=str(lookup[s.id][1]) if s.id in lookup else None) for s in StockSupplier.query.order_by(StockSupplier.name_key)])


def entries_query(supplier_id):
    reversal=aliased(SupplierEntry)
    return db.session.query(SupplierEntry,reversal.id).outerjoin(reversal,reversal.reverses_id==SupplierEntry.id).filter(SupplierEntry.supplier_id==supplier_id)


@bp.get('/api/supplier-settlements/entries')
@staff_required(*MANAGEMENT)
def entries():
    try:
        supplier=optional_id('supplier_id');before=optional_id('before_id')
        if not supplier or db.session.get(StockSupplier,supplier) is None:raise StockError('Выберите поставщика')
        q=entries_query(supplier)
        if before is not None:q=q.filter(SupplierEntry.id<before)
        rows=q.order_by(SupplierEntry.id.desc()).limit(LIMIT+1).all()
        return jsonify(entries=[entry_dict(*row) for row in rows[:LIMIT]],next_before_id=rows[LIMIT-1][0].id if len(rows)>LIMIT else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/supplier-settlements/references')
@staff_required(*MANAGEMENT)
def references():
    try:
        supplier=optional_id('supplier_id')
        if not supplier:raise StockError('Выберите поставщика')
        receipts=StockDocument.query.filter_by(supplier_id=supplier,doc_type='receipt',status='posted').order_by(StockDocument.id.desc()).limit(LIMIT).all()
        returned=SupplierReturn.query.filter_by(supplier_id=supplier).order_by(SupplierReturn.id.desc()).limit(LIMIT).all()
        return jsonify(receipts=[dict(id=d.id,number=d.number,reference=d.reference) for d in receipts],
            returns=[dict(id=r.id,document_id=r.document_id,reference=r.reference) for r in returned])
    except StockError as exc:return error(str(exc),exc.status)


def entry_base(data):
    day=lot_date(data.get('document_date'))
    if day is None or day>business_date():raise StockError('Дата подтверждающего документа обязательна и не может быть будущей')
    return dict(**fields(data),document_date=day.isoformat())


def parse_entry(data):
    sid=data.get('supplier_id');kind=data.get('kind')
    if not valid_id(sid) or kind not in ('invoice','opening','payment','credit'):raise StockError('Укажите поставщика и тип записи')
    cost=receipt_cost(data.get('amount'))
    if cost is None or cost<=0:raise StockError('Запишите положительную подтверждённую сумму')
    if kind=='opening':
        direction=data.get('opening_direction')
        if direction not in ('payable','advance'):raise StockError('Выберите сторону начального остатка')
        sign=1 if direction=='payable' else -1
    else:sign=1 if kind=='invoice' else -1
    receipt=data.get('receipt_document_id');returned=data.get('return_id')
    if receipt is not None and (not valid_id(receipt) or kind!='invoice'):raise StockError('Приход можно связать только с обязательством по счёту')
    if returned is not None and (not valid_id(returned) or kind!='credit'):raise StockError('Возврат связывается только с подтверждённым уменьшением долга')
    if data.get('confirmed') is not True:raise StockError('Подтвердите наличие документа и фактическую сумму')
    return dict(**entry_base(data),supplier_id=sid,kind=kind,delta_kopecks=sign*cost,receipt_document_id=receipt,return_id=returned)


def active_entries(sid,**filters):
    # All writers hold the supplier row; a corrected receipt or return may be
    # linked again after an explicit reversal. No silent deletion of history.
    reversal=aliased(SupplierEntry)
    return SupplierEntry.query.outerjoin(reversal,reversal.reverses_id==SupplierEntry.id).filter(
        SupplierEntry.supplier_id==sid,reversal.id.is_(None),*(getattr(SupplierEntry,k)==v for k,v in filters.items()))


def lock_supplier(sid):
    supplier=lock(StockSupplier,sid)
    if supplier is None:raise StockError('Поставщик не найден',404)
    return supplier


def save_entry(payload,who,supplier):
    entry=SupplierEntry(**payload,supplier_name=supplier.name,actor_id=who.id,actor_name=who.username)
    entry.document_date=lot_date(payload['document_date'])
    db.session.add(entry);db.session.flush()
    return {'entry_id':entry.id}


def post_entry(payload,key,digest,who):
    sid=payload['supplier_id'];supplier=lock_supplier(sid)
    existing=prior(key,digest,who.id)
    if existing is not None:return existing
    receipt_id=payload['receipt_document_id'];return_id=payload['return_id']
    if receipt_id is not None:
        receipt=db.session.get(StockDocument,receipt_id)
        if not receipt or receipt.doc_type!='receipt' or receipt.status!='posted' or receipt.supplier_id!=sid:
            raise StockError('Приход не принадлежит выбранному поставщику',409)
        if active_entries(sid,receipt_document_id=receipt_id).first():
            raise StockError('По этому приходу уже есть действующее обязательство',409)
    if return_id is not None:
        returned=db.session.get(SupplierReturn,return_id)
        if not returned or returned.supplier_id!=sid:raise StockError('Возврат не принадлежит выбранному поставщику',409)
        if active_entries(sid,return_id=return_id).first():raise StockError('По возврату уже отражено действующее уменьшение долга',409)
    opening=active_entries(sid,kind='opening').first()
    doc_day=lot_date(payload['document_date'])
    if payload['kind']=='opening':
        if opening:raise StockError('Начальный остаток уже отражён. Для исправления оформите сторно.',409)
        earlier=active_entries(sid).filter(SupplierEntry.kind!='reversal',SupplierEntry.document_date<doc_day).first()
        if earlier:raise StockError('Начальный остаток должен быть на начало даты первой учтённой операции или раньше.',409)
    elif opening and doc_day<opening.document_date:
        raise StockError('Дата документа раньше начала учёта. Проверьте начальный остаток, чтобы не задвоить обязательства.',409)
    return save_entry(payload,who,supplier)


@bp.post('/api/supplier-settlements/entries')
@staff_required(*MANAGEMENT)
def create_entry():return apply('entry',parse_entry,post_entry)


def parse_reversal(data):
    ident=data.get('entry_id')
    if not valid_id(ident):raise StockError('Запись не найдена',404)
    if data.get('confirmed') is not True:raise StockError('Подтвердите исправление записи')
    return dict(**entry_base(data),entry_id=ident)


def post_reversal(payload,key,digest,who):
    initial=db.session.get(SupplierEntry,payload['entry_id'])
    if not initial:raise StockError('Запись не найдена',404)
    supplier=lock_supplier(initial.supplier_id)
    existing=prior(key,digest,who.id)
    if existing is not None:return existing
    if lot_date(payload['document_date'])<initial.document_date:raise StockError('Дата сторно не может быть раньше даты исходного документа',409)
    if initial.kind=='reversal' or SupplierEntry.query.filter_by(reverses_id=initial.id).first():
        raise StockError('Запись уже сторнирована или является сторно',409)
    row={k:v for k,v in payload.items() if k!='entry_id'}
    row.update(supplier_id=supplier.id,kind='reversal',delta_kopecks=-initial.delta_kopecks,reverses_id=initial.id)
    return save_entry(row,who,supplier)


@bp.post('/api/supplier-settlements/reversals')
@staff_required(*MANAGEMENT)
def reverse_entry():return apply('reversal',parse_reversal,post_reversal)


@bp.get('/api/supplier-settlements/export.csv')
@staff_required(*MANAGEMENT)
def export_entries():
    try:
        sid=optional_id('supplier_id')
        if not sid or not db.session.get(StockSupplier,sid):raise StockError('Выберите поставщика')
        rows=entries_query(sid).order_by(SupplierEntry.id).limit(10001).all()
        if len(rows)>10000:raise StockError('Журнал превышает 10000 записей; воспользуйтесь страницами журнала.',409)
        out=io.StringIO();writer=csv.writer(out)
        writer.writerow(['ID','Поставщик','Тип','Дата документа','Основание','Изменение долга, руб.','Приход','Возврат','Сторно записи','Сторнировано записью','Причина','Сотрудник','Создано UTC'])
        names={'invoice':'Обязательство','opening':'Начальный остаток','payment':'Оплата','credit':'Уменьшение обязательства','reversal':'Сторно'}
        for e,reversed_by in rows:
            amount=('-' if e.delta_kopecks<0 else '')+str(abs(e.delta_kopecks)//100)+'.'+str(abs(e.delta_kopecks)%100).zfill(2)
            writer.writerow([e.id,safe_text(e.supplier_name),names[e.kind],e.document_date.isoformat(),safe_text(e.reference),amount,
                e.receipt_document_id or '',e.return_id or '',e.reverses_id or '',reversed_by or '',safe_text(e.reason),safe_text(e.actor_name),utc_iso(e.created_at)])
        return send_file(io.BytesIO(out.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name='supplier_settlements.csv')
    except StockError as exc:return error(str(exc),exc.status)


def init_supplier_settlements(app):app.register_blueprint(bp)
