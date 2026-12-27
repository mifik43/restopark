"""Warehouse documents and exact quantity accounting. No automatic recipe
consumption or fabricated opening balances; posted documents are immutable.
All postings lock warehouse rows in ID order, then product rows in ID order,
then the supplier (if any). Each movement and balance update commits together.
"""
import csv
import hashlib
import io
import json
import re
import uuid
from decimal import Decimal
from datetime import date

from flask import Blueprint, jsonify, render_template, request, send_file
from sqlalchemy import case,func
from sqlalchemy.exc import IntegrityError

from models import db, utc_iso
from pos import valid_id, text_value, now_utc
from staff import current_staff, staff_required
from cost_engine import CostError, apply_valuation, movement_cost_fields
from cost_models import StockCostLayer, StockCostAllocation
from batch_policy import business_date
from stock_models import (StockProduct, StockWarehouse, StockSupplier, StockBalance,
    StockDocument, StockDocumentLine, StockMovement, StockOperation)

bp=Blueprint('stock',__name__)
MANAGEMENT=('admin','manager')
STOCK_ROLES=(*MANAGEMENT,'warehouse')
MAX_INT=2147483647
MAX_BASE=1000000000000
UNIT_FACTORS={'kg':{'kg':1000,'g':1},'l':{'l':1000,'ml':1},'pcs':{'pcs':1}}
UNIT_LABELS={'kg':'кг','g':'г','l':'л','ml':'мл','pcs':'шт.'}
TYPES=('receipt','transfer','writeoff','inventory')


class StockError(ValueError):
    def __init__(self,message,status=400):super().__init__(message);self.status=status


def error(message,status=400):
    db.session.rollback();return jsonify(error=message),status


def body():
    data=request.get_json(silent=True) if request.is_json else None
    if not isinstance(data,dict):raise StockError('Ожидается JSON-объект')
    return data


def integer(value,low=0,high=MAX_INT):return type(value) is int and low<=value<=high


def printable(value,limit,required=True):
    if not isinstance(value,str):raise StockError('Заполните текстовое поле')
    value=value.strip()
    if len(value)>limit or (required and not value) or (value and not value.isprintable()):
        raise StockError(f'Текст должен содержать не более {limit} печатных символов')
    return value


def decimal_string(value,places=3):
    # JSON integer/text only, not binary floating point. No scientific notation,
    # implicit rounding, NaN or infinities. Normalized text is stable on replay.
    if type(value) is int:value=str(value)
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,13}(?:\.\d{1,'+str(places)+r'})?',value,flags=re.ASCII):
        raise StockError(f'Введите неотрицательное число с максимум {places} знаками после точки')
    number=Decimal(value);canonical=format(number,'f')
    if '.' in canonical:canonical=canonical.rstrip('0').rstrip('.')
    return number,canonical


def quantity(base,unit,value,allow_zero=False):
    if base not in UNIT_FACTORS or not isinstance(unit,str) or unit not in UNIT_FACTORS[base]:
        raise StockError('Единица измерения не относится к базовой единице товара')
    number,canonical=decimal_string(value)
    ticks=number*UNIT_FACTORS[base][unit]
    if ticks!=ticks.to_integral_value() or not (0 if allow_zero else 1)<=ticks<=MAX_BASE:
        raise StockError('Некорректное количество: г, мл и шт. указываются целыми; кг/л до 0.001')
    return int(ticks),canonical


def display(base,ticks):
    if ticks is None:return None
    factor=UNIT_FACTORS[base][base]
    sign='-' if ticks<0 else '';whole,remainder=divmod(abs(ticks),factor)
    return sign+str(whole)+(('.'+f'{remainder:03d}'.rstrip('0')) if remainder else '')


def receipt_cost(value):
    if value is None or value=='':return None
    number,_=decimal_string(value,2);kopecks=number*100
    if not 0<=kopecks<=MAX_BASE:raise StockError('Стоимость строки превышает допустимую сумму')
    return int(kopecks)


def product_dict(p):
    return dict(id=p.id,sku=p.sku,name=p.name,base_unit=p.base_unit,active=p.active,revision=p.revision,
        expiry_required=p.expiry_required,minimum_quantity=display(p.base_unit,p.minimum_base),units=[dict(code=code,label=UNIT_LABELS[code]) for code in UNIT_FACTORS[p.base_unit]])


def master_dict(p):return dict(id=p.id,name=p.name,active=p.active,revision=p.revision)


def lock(model,ident):
    if not valid_id(ident):return None
    if model.query.filter_by(id=ident).update({model.revision:model.revision},synchronize_session=False)!=1:return None
    return db.session.get(model,ident,populate_existing=True)


def require_revision(row,data):
    if not integer(data.get('revision')):raise StockError('Требуется актуальная версия')
    if data['revision']!=row.revision or row.revision==MAX_INT:raise StockError('Запись уже изменена. Обновите данные.',409)


@bp.get('/stock')
@staff_required(*STOCK_ROLES)
def stock_page():return render_template('stock.html')


@bp.get('/api/stock/catalog')
@staff_required(*STOCK_ROLES)
def catalog():
    return jsonify(products=[product_dict(p) for p in StockProduct.query.order_by(StockProduct.name,StockProduct.sku)],
        warehouses=[master_dict(w) for w in StockWarehouse.query.order_by(StockWarehouse.name_key)],
        suppliers=[master_dict(s) for s in StockSupplier.query.order_by(StockSupplier.name_key)])


def product_values(data):
    sku,key=text_value(data,'sku',40);name=printable(data.get('name'),120);base=data.get('base_unit')
    if not isinstance(base,str) or base not in UNIT_FACTORS:raise StockError('Выберите базовую единицу кг, л или шт.')
    minimum,_=quantity(base,base,data.get('minimum_quantity','0'),True)
    values=dict(sku=sku,sku_key=key,name=name,base_unit=base,minimum_base=minimum)
    if 'expiry_required' in data:
        if type(data['expiry_required']) is not bool:raise StockError('Укажите обязательность срока годности')
        values['expiry_required']=data['expiry_required']
    return values


@bp.post('/api/stock/products')
@staff_required(*MANAGEMENT)
def product_create():
    try:
        p=StockProduct(**product_values(body()),active=True);db.session.add(p);db.session.commit()
        return jsonify(product=product_dict(p)),201
    except StockError as exc:return error(str(exc),exc.status)
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Товар с таким артикулом уже существует',409)


@bp.post('/api/stock/products/<int:ident>')
@staff_required(*MANAGEMENT)
def product_edit(ident):
    try:
        data=body();values=product_values(data);active=data.get('active')
        if type(active) is not bool:raise StockError('Укажите активность товара')
        p=lock(StockProduct,ident)
        if not p:raise StockError('Товар не найден',404)
        require_revision(p,data)
        if p.base_unit!=values['base_unit']:raise StockError('Базовая единица неизменна. Для другой единицы создайте новый товар.',409)
        if not active and StockBalance.query.filter(StockBalance.product_id==p.id,StockBalance.quantity_base>0).first():
            raise StockError('Сначала переместите или спишите остатки товара',409)
        if not active:
            from purchase_models import PurchaseOrder,PurchaseLine
            if PurchaseLine.query.join(PurchaseOrder).filter(PurchaseLine.product_id==p.id,PurchaseLine.received_base<PurchaseLine.ordered_base,
                    PurchaseOrder.status.in_(('approved','partial'))).first():
                raise StockError('Товар ожидается в действующем заказе поставщику. Сначала завершите или отмените заказ.',409)
        for k,v in values.items():setattr(p,k,v)
        p.active=active;p.revision+=1;db.session.commit();return jsonify(product=product_dict(p))
    except StockError as exc:return error(str(exc),exc.status)
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Товар с таким артикулом уже существует',409)


MASTER={'warehouses':(StockWarehouse,80,'warehouse'),'suppliers':(StockSupplier,120,'supplier')}


def master_create(kind):
    model,limit,label=MASTER[kind]
    try:
        name,key=text_value(body(),'name',limit);obj=model(name=name,name_key=key,active=True)
        db.session.add(obj);db.session.commit();return jsonify(**{label:master_dict(obj)}),201
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Запись с таким названием уже существует',409)


def master_edit(kind,ident):
    model,limit,label=MASTER[kind]
    try:
        data=body();name,key=text_value(data,'name',limit);active=data.get('active')
        if type(active) is not bool:raise StockError('Укажите активность')
        obj=lock(model,ident)
        if obj is None:raise StockError('Запись не найдена',404)
        require_revision(obj,data)
        if kind=='warehouses' and not active and StockBalance.query.filter(StockBalance.warehouse_id==ident,StockBalance.quantity_base>0).first():
            raise StockError('На складе есть остатки; сначала переместите или спишите их',409)
        if not active:
            from purchase_models import PurchaseOrder
            ref=PurchaseOrder.warehouse_id if kind=='warehouses' else PurchaseOrder.supplier_id
            if PurchaseOrder.query.filter(ref==ident,PurchaseOrder.status.in_(('approved','partial'))).first():
                raise StockError('Есть действующие заказы поставщику. Сначала завершите или отмените их.',409)
        obj.name=name;obj.name_key=key;obj.active=active;obj.revision+=1;db.session.commit()
        return jsonify(**{label:master_dict(obj)})
    except StockError as exc:return error(str(exc),exc.status)
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Запись с таким названием уже существует',409)


@bp.post('/api/stock/warehouses')
@staff_required(*MANAGEMENT)
def warehouse_create():return master_create('warehouses')


@bp.post('/api/stock/warehouses/<int:ident>')
@staff_required(*MANAGEMENT)
def warehouse_edit(ident):return master_edit('warehouses',ident)


@bp.post('/api/stock/suppliers')
@staff_required(*MANAGEMENT)
def supplier_create():return master_create('suppliers')


@bp.post('/api/stock/suppliers/<int:ident>')
@staff_required(*MANAGEMENT)
def supplier_edit(ident):return master_edit('suppliers',ident)


def optional_id(name):
    raw=request.args.get(name)
    if raw is None or raw=='':return None
    if not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw)):raise StockError('Некорректный фильтр')
    return int(raw)


def balance_rows(warehouse_id=None):
    query=StockWarehouse.query
    if warehouse_id is not None:
        query=query.filter_by(id=warehouse_id)
        if not query.first():raise StockError('Склад не найден',404)
    else:query=query.filter_by(active=True)
    warehouses=query.order_by(StockWarehouse.name_key).all()
    products=StockProduct.query.filter_by(active=True).order_by(StockProduct.name,StockProduct.sku).all()
    if not warehouses or not products:return []
    existing={(b.warehouse_id,b.product_id):b for b in StockBalance.query.filter(StockBalance.warehouse_id.in_([w.id for w in warehouses])).all()}
    today=business_date()
    # Quantities are exact integer ticks and a discrepancy is not advertised
    # as a usable zero. The older aggregate balance is retained separately.
    layer_stats={(w,p):(int(total),int(expired),int(unknown)) for w,p,total,expired,unknown in
        db.session.query(StockCostLayer.warehouse_id,StockCostLayer.product_id,
            func.sum(StockCostLayer.remaining_quantity_base),
            func.sum(case((StockCostLayer.expires_on<today,StockCostLayer.remaining_quantity_base),else_=0)),
            func.sum(case((StockCostLayer.expires_on.is_(None),StockCostLayer.remaining_quantity_base),else_=0)))
        .filter(StockCostLayer.warehouse_id.in_([w.id for w in warehouses]),StockCostLayer.remaining_quantity_base>0)
        .group_by(StockCostLayer.warehouse_id,StockCostLayer.product_id)}
    result=[]
    for w in warehouses:
        for p in products:
            b=existing.get((w.id,p.id));q=b.quantity_base if b else 0
            total,expired,unknown=layer_stats.get((w.id,p.id),(0,0,0))
            usable_qty=q-expired-(unknown if p.expiry_required else 0) if total==q else None
            result.append(dict(warehouse_id=w.id,warehouse_name=w.name,product_id=p.id,sku=p.sku,name=p.name,
                base_unit=p.base_unit,quantity=display(p.base_unit,q),revision=b.revision if b else 0,
                minimum_quantity=display(p.base_unit,p.minimum_base),low_stock=bool(w.active and (q<p.minimum_base or usable_qty is not None and usable_qty<p.minimum_base)),
                usable_quantity=display(p.base_unit,usable_qty),expired_quantity=display(p.base_unit,expired),
                unknown_expiry_quantity=display(p.base_unit,unknown),expiry_required=p.expiry_required,batches_consistent=total==q))
    return result


@bp.get('/api/stock/balances')
@staff_required(*STOCK_ROLES)
def balances():
    try:return jsonify(balances=balance_rows(optional_id('warehouse_id')))
    except StockError as exc:return error(str(exc),exc.status)


def safe_text(value):
    return "'"+value if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')) else value


@bp.get('/api/stock/balances/export.csv')
@staff_required(*STOCK_ROLES)
def balance_export():
    try:rows=balance_rows(optional_id('warehouse_id'))
    except StockError as exc:return error(str(exc),exc.status)
    buf=io.StringIO();writer=csv.writer(buf);writer.writerow(['Склад','Артикул','Номенклатура','Ед.','Остаток','Минимум','Ниже минимума','Пригодно','Просрочено','Без срока','Партии совпадают'])
    for row in rows:
        writer.writerow([safe_text(row['warehouse_name']),safe_text(row['sku']),safe_text(row['name']),UNIT_LABELS[row['base_unit']],row['quantity'],row['minimum_quantity'],'Да' if row['low_stock'] else 'Нет',row['usable_quantity'],row['expired_quantity'],row['unknown_expiry_quantity'],'Да' if row['batches_consistent'] else 'Нет'])
    return send_file(io.BytesIO(buf.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name='stock_balances.csv')


def line_dict(line):
    return dict(id=line.id,product_id=line.product_id,sku=line.sku,name=line.name,base_unit=line.base_unit,unit=line.input_unit,
        quantity=line.input_quantity,quantity_base=display(line.base_unit,line.quantity_base),expected_quantity=display(line.base_unit,line.expected_base),
        expected_revision=line.expected_revision,delta_quantity=display(line.base_unit,line.delta_base),receipt_cost_kopecks=line.receipt_cost_kopecks,
        batch_code=line.batch_code,manufactured_on=line.manufactured_on.isoformat() if line.manufactured_on else None,
        expires_on=line.expires_on.isoformat() if line.expires_on else None,target_layer_id=line.target_layer_id,target_layer_revision=line.target_layer_revision)


def document_dict(doc,include_lines=False):
    total=None
    if doc.doc_type=='receipt' and doc.lines and all(line.receipt_cost_kopecks is not None for line in doc.lines):total=sum(line.receipt_cost_kopecks for line in doc.lines)
    data=dict(id=doc.id,number=doc.number,type=doc.doc_type,origin=doc.origin,status=doc.status,revision=doc.revision,
        from_warehouse_id=doc.from_warehouse_id,from_warehouse_name=doc.from_warehouse_name,
        to_warehouse_id=doc.to_warehouse_id,to_warehouse_name=doc.to_warehouse_name,supplier_id=doc.supplier_id,supplier_name=doc.supplier_name,
        reference=doc.reference,reason=doc.reason,created_at=utc_iso(doc.created_at),created_by=doc.created_by_name,
        posted_at=utc_iso(doc.posted_at),posted_by=doc.posted_by_name,voided_at=utc_iso(doc.voided_at),voided_by=doc.voided_by_name,
        line_count=len(doc.lines),receipt_cost_kopecks=total)
    if include_lines:data['lines']=[line_dict(line) for line in doc.lines]
    return data


@bp.get('/api/stock/documents')
@staff_required(*STOCK_ROLES)
def documents():
    try:
        before=optional_id('before_id');query=StockDocument.query
        if before is not None:query=query.filter(StockDocument.id<before)
        docs=query.order_by(StockDocument.id.desc()).limit(101).all()
        from settlement_models import SupplierReturn
        returned={r.document_id:r.id for r in SupplierReturn.query.filter(SupplierReturn.document_id.in_([d.id for d in docs[:100]])).all()}
        return jsonify(documents=[dict(document_dict(doc),supplier_return_id=returned.get(doc.id)) for doc in docs[:100]],next_before_id=docs[99].id if len(docs)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/stock/documents/<int:ident>')
@staff_required(*STOCK_ROLES)
def document_detail(ident):
    doc=db.session.get(StockDocument,ident) if valid_id(ident) else None
    if not doc:return error('Документ не найден',404)
    allocations=db.session.query(StockCostAllocation,StockCostLayer,StockMovement).join(
        StockCostLayer,StockCostLayer.id==StockCostAllocation.layer_id).join(StockMovement,StockMovement.id==StockCostAllocation.movement_id).filter(
        StockMovement.document_id==ident).order_by(StockMovement.id,StockCostAllocation.id).limit(501).all()
    arrivals=db.session.query(StockCostLayer,StockMovement).join(StockMovement,StockMovement.id==StockCostLayer.source_movement_id).filter(
        StockMovement.document_id==ident).order_by(StockMovement.id,StockCostLayer.id).limit(501).all()
    def lot_row(layer,movement,ticks,direction):
        return dict(layer_id=layer.id,product=movement.name,warehouse=movement.warehouse_name,quantity=display(movement.base_unit,ticks),
            unit=movement.base_unit,batch_code=layer.batch_code,expires_on=layer.expires_on.isoformat() if layer.expires_on else None,
            direction=direction)
    history=[lot_row(layer,movement,a.quantity_base,'out') for a,layer,movement in allocations[:500]]
    history.extend(lot_row(layer,movement,layer.original_quantity_base,'in') for layer,movement in arrivals[:500])
    from purchase_models import PurchaseReceipt
    purchase=PurchaseReceipt.query.filter_by(document_id=ident).one_or_none()
    from settlement_models import SupplierReturn
    returned=SupplierReturn.query.filter_by(document_id=ident).one_or_none()
    return_source=dict(id=returned.id,receipt_document_id=returned.receipt_document_id,supplier_name=returned.supplier_name) if returned else None
    return_count=SupplierReturn.query.filter_by(receipt_document_id=ident).count()
    return jsonify(purchase_order_id=purchase.order_id if purchase else None,batch_movements=history,batch_movements_truncated=len(allocations)>500 or len(arrivals)>500,
        supplier_return=return_source,return_count=return_count,document=dict(document_dict(doc,True),supplier_return_id=returned.id if returned else None),
        operations=[op.to_dict() for op in StockOperation.query.filter_by(document_id=ident).order_by(StockOperation.id.desc())],valuation_movements=[movement_dict(m) for m in StockMovement.query.filter_by(document_id=ident).order_by(StockMovement.id)])


def lot_date(value):
    if value is None or value=='':return None
    if not isinstance(value,str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):
        raise StockError('Дата партии должна иметь формат ГГГГ-ММ-ДД')
    try:return date.fromisoformat(value)
    except ValueError as exc:raise StockError('Некорректная дата партии') from exc


def validate_lot(product,kind,code,manufactured,expiry,today):
    if kind=='receipt':
        if product.expiry_required and (not code or expiry is None):
            raise StockError(f'Для товара «{product.name}» обязательны номер партии и срок годности')
        if (manufactured is not None and manufactured>today
                or manufactured is not None and expiry is not None and manufactured>expiry):
            raise StockError('Дата производства не может быть будущей или позже окончания срока годности')
        if (manufactured is not None or expiry is not None) and not code:
            raise StockError('Для дат укажите номер партии')


def validate_target_layer(warehouse_id,product_id,ticks,ident,revision):
    if ident is None:return
    layer=db.session.get(StockCostLayer,ident,populate_existing=True)
    if (layer is None or layer.warehouse_id!=warehouse_id or layer.product_id!=product_id
            or layer.revision!=revision or layer.remaining_quantity_base<ticks):
        raise StockError('Партия или её остаток изменились. Обновите список партий.',409)


def parse_document(data):
    kind=data.get('type')
    if kind not in TYPES:raise StockError('Выберите вид складского документа')
    source,target,supplier=(data.get(key) for key in ('from_warehouse_id','to_warehouse_id','supplier_id'))
    if any(v is not None and not valid_id(v) for v in (source,target,supplier)):
        raise StockError('Некорректный склад или поставщик')
    if not ((kind=='receipt' and source is None and target and supplier) or
            (kind=='transfer' and source and target and source!=target and supplier is None) or
            (kind=='writeoff' and source and target is None and supplier is None) or
            (kind=='inventory' and source is None and target and supplier is None)):
        raise StockError('Укажите нужные склады и поставщика для выбранного документа')
    reference=printable('' if data.get('reference') is None else data['reference'],120,False)
    lines=data.get('lines')
    if not isinstance(lines,list) or not 1<=len(lines)<=100:raise StockError('Документ должен содержать от 1 до 100 позиций')
    result=[];seen=set();product_codes={}
    for line in lines:
        if not isinstance(line,dict) or not valid_id(line.get('product_id')):
            raise StockError('Укажите товар')
        pid=line['product_id'];unit=line.get('unit')
        code=printable('' if line.get('batch_code') is None else line['batch_code'],80,False) or None
        manufactured=lot_date(line.get('manufactured_on'));expiry=lot_date(line.get('expires_on'))
        target_layer=line.get('target_layer_id');target_revision=line.get('target_layer_revision')
        if kind!='receipt' and (code or manufactured or expiry):raise StockError('Реквизиты партии указываются только при приходе')
        if target_layer is not None or target_revision is not None:
            if kind!='writeoff' or not valid_id(target_layer) or not integer(target_revision):
                raise StockError('Укажите конкретную партию и актуальную версию только при списании')
        if (manufactured or expiry) and not code:raise StockError('Для дат укажите номер партии')
        if manufactured and expiry and manufactured>expiry:raise StockError('Дата производства позже срока годности')
        # Multiple lines of the same product are allowed at receipt only for
        # explicitly different batches. Untagged duplicates remain invalid.
        key=(pid,code.casefold() if code else None)
        if key in seen or (pid in product_codes and (kind!='receipt' or not code or None in product_codes[pid])):
            raise StockError('Повтор товара допустим только в приходе с разными номерами партий')
        seen.add(key);product_codes.setdefault(pid,set()).add(key[1])
        if not isinstance(unit,str) or unit not in UNIT_LABELS:raise StockError('Выберите единицу измерения')
        _,value=decimal_string(line.get('quantity'))
        cost=receipt_cost(line.get('receipt_cost'))
        if kind!='receipt' and cost is not None:raise StockError('Стоимость строки указывается только в приходе')
        item=dict(product_id=line['product_id'],unit=unit,quantity=value,receipt_cost_kopecks=cost)
        # Do not change the digest of a pre-upgrade idempotent request that
        # did not carry any new metadata.
        if code:item['batch_code']=code
        if manufactured:item['manufactured_on']=manufactured.isoformat()
        if expiry:item['expires_on']=expiry.isoformat()
        if target_layer is not None:item.update(target_layer_id=target_layer,target_layer_revision=target_revision)
        if kind=='inventory':
            if not integer(line.get('expected_revision')):raise StockError('Обновите остаток перед инвентаризацией')
            item['expected_revision']=line['expected_revision']
        result.append(item)
    return dict(type=kind,from_warehouse_id=source,to_warehouse_id=target,supplier_id=supplier,reference=reference,lines=sorted(result,key=lambda l:(l['product_id'],l.get('batch_code','').casefold())))


def parse_operation(kind,ident):
    if ident is not None and not valid_id(ident):raise StockError('Документ не найден',404)
    data=body()
    try:
        parsed=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if parsed.version!=4:raise ValueError()
        key=str(parsed)
    except (ValueError,AttributeError):raise StockError('Требуется уникальный ключ операции UUID v4')
    payload={'reason':printable(data.get('reason'),200)}
    if kind!='create':
        if not integer(data.get('revision')):raise StockError('Требуется актуальная версия документа')
        payload['revision']=data['revision']
    if kind in ('create','edit'):payload.update(parse_document(data))
    digest=hashlib.sha256(json.dumps({'type':kind,'id':ident,'payload':payload},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,payload


def prior(key,digest,actor_id):
    op=StockOperation.query.filter_by(request_key=key).one_or_none()
    if op is None:return None
    if op.actor_id!=actor_id or op.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    result=dict(op.result);db.session.rollback();return jsonify(**result,replayed=True)


def lock_refs(source,target,supplier,product_ids):
    # All writers use this order. A warehouse lock also protects the absence of
    # a balance row and serializes inventory baselines with its first receipt.
    warehouses={i:lock(StockWarehouse,i) for i in sorted({i for i in (source,target) if i is not None})}
    if any(w is None or not w.active for w in warehouses.values()):raise StockError('Склад отключён или не найден',409)
    products={i:lock(StockProduct,i) for i in sorted(set(product_ids))}
    if any(p is None or not p.active for p in products.values()):raise StockError('Товар отключён или не найден',409)
    sup=lock(StockSupplier,supplier) if supplier is not None else None
    if supplier is not None and (not sup or not sup.active):raise StockError('Поставщик отключён или не найден',409)
    return warehouses,products,sup


def balance_state(warehouse_id,product_id):
    row=db.session.get(StockBalance,(warehouse_id,product_id),populate_existing=True)
    return row,row.quantity_base if row else 0,row.revision if row else 0


def draft_values(payload):
    kind=payload['type'];source=payload['from_warehouse_id'];target=payload['to_warehouse_id'];supplier=payload['supplier_id']
    warehouses,products,sup=lock_refs(source,target,supplier,[item['product_id'] for item in payload['lines']])
    lines=[]
    for item in payload['lines']:
        p=products[item['product_id']];ticks,canonical=quantity(p.base_unit,item['unit'],item['quantity'],kind=='inventory')
        baseline=revision=None
        if kind=='inventory':
            _,baseline,revision=balance_state(target,p.id)
            if revision!=item['expected_revision']:raise StockError(f'Остаток «{p.name}» изменился. Обновите данные и пересчитайте товар.',409)
        code=item.get('batch_code');manufactured=lot_date(item.get('manufactured_on'));expiry=lot_date(item.get('expires_on'))
        validate_lot(p,kind,code,manufactured,expiry,business_date())
        validate_target_layer(source,p.id,ticks,item.get('target_layer_id'),item.get('target_layer_revision'))
        lines.append(StockDocumentLine(product_id=p.id,sku=p.sku,name=p.name,base_unit=p.base_unit,input_unit=item['unit'],input_quantity=canonical,
            quantity_base=ticks,expected_base=baseline,expected_revision=revision,receipt_cost_kopecks=item['receipt_cost_kopecks'],
            batch_code=code,manufactured_on=manufactured,expires_on=expiry,target_layer_id=item.get('target_layer_id'),target_layer_revision=item.get('target_layer_revision')))
    values=dict(doc_type=kind,from_warehouse_id=source,from_warehouse_name=warehouses[source].name if source else None,
        to_warehouse_id=target,to_warehouse_name=warehouses[target].name if target else None,supplier_id=supplier,supplier_name=sup.name if sup else None,
        reason=payload['reason'],reference=payload['reference'])
    return values,lines


def create_draft(payload,who):
    values,lines=draft_values(payload)
    doc=StockDocument(number='SK-'+uuid.uuid4().hex[:12].upper(),created_by_id=who.id,created_by_name=who.username,**values)
    doc.lines=lines;db.session.add(doc);db.session.flush()
    return doc,{'after':document_dict(doc,True)}


def edit_draft(doc,payload):
    before=document_dict(doc,True);values,lines=draft_values(payload)
    # Only draft lines are replaceable; their previous contents survive in the
    # append-only operation audit. Delete first to satisfy the unique product key.
    doc.lines.clear();db.session.flush()
    for k,v in values.items():setattr(doc,k,v)
    doc.lines=lines;doc.revision+=1;db.session.flush()
    return {'before':before,'after':document_dict(doc,True)}


def apply_delta(doc,line,warehouse_id,warehouse_name,delta,who,when,incoming=None):
    row,before,revision=balance_state(warehouse_id,line.product_id);after=before+delta
    if not 0<=after<=MAX_BASE:raise StockError(f'Недостаточный остаток или превышен лимит: {line.name}, {warehouse_name}',409)
    if not delta:return None,[]
    if revision==MAX_INT:raise StockError('Достигнут предел версий остатка. Требуется сверка.',409)
    if row is None:
        row=StockBalance(warehouse_id=warehouse_id,product_id=line.product_id,quantity_base=after,revision=1);db.session.add(row)
    else:row.quantity_base=after;row.revision+=1
    movement=StockMovement(document_id=doc.id,line_id=line.id,document_number=doc.number,document_type=doc.doc_type,origin=doc.origin or 'manual',
        warehouse_id=warehouse_id,warehouse_name=warehouse_name,product_id=line.product_id,sku=line.sku,name=line.name,base_unit=line.base_unit,
        delta_base=delta,balance_after=after,actor_id=who.id,created_at=when)
    db.session.add(movement);db.session.flush()
    try:slices=apply_valuation(movement,before,line,incoming)
    except CostError as exc:raise StockError(str(exc),409) from exc
    return movement,slices


def post_document(doc,who):
    kind=doc.doc_type
    if kind in ('writeoff','inventory') and who.role not in MANAGEMENT:
        raise StockError('Списание и инвентаризацию проводит менеджер или администратор',403)
    if not doc.lines:raise StockError('Нет строк документа',409)
    _,products,_=lock_refs(doc.from_warehouse_id,doc.to_warehouse_id,doc.supplier_id,[line.product_id for line in doc.lines])
    when=now_utc();count=0
    for line in doc.lines:
        if line.base_unit!=products[line.product_id].base_unit:raise StockError('Единица товара изменилась. Требуется сверка.',409)
        qty=line.quantity_base
        validate_lot(products[line.product_id],kind,line.batch_code,line.manufactured_on,line.expires_on,business_date(when))
        validate_target_layer(doc.from_warehouse_id,line.product_id,qty,line.target_layer_id,line.target_layer_revision)
        if kind=='inventory':
            _,current,revision=balance_state(doc.to_warehouse_id,line.product_id)
            if revision!=line.expected_revision or current!=line.expected_base:
                raise StockError(f'Остаток «{line.name}» изменился после пересчёта. Обновите черновик и пересчитайте товар.',409)
            delta=qty-current
            apply_delta(doc,line,doc.to_warehouse_id,doc.to_warehouse_name,delta,who,when);line.delta_base=delta;count+=int(delta!=0)
        else:
            if qty<=0:raise StockError('Количество должно быть положительным')
            slices=None
            if kind in ('transfer','writeoff'):
                _,slices=apply_delta(doc,line,doc.from_warehouse_id,doc.from_warehouse_name,-qty,who,when);count+=1
            if kind in ('transfer','receipt'):
                apply_delta(doc,line,doc.to_warehouse_id,doc.to_warehouse_name,qty,who,when,incoming=slices if kind=='transfer' else None);count+=1
            line.delta_base=-qty if kind=='writeoff' else qty
    doc.status='posted';doc.posted_at=when;doc.posted_by_id=who.id;doc.posted_by_name=who.username;doc.revision+=1
    return dict(movement_count=count,after=document_dict(doc,True))


def run(kind,ident=None):
    who=current_staff();actor_id=who.id;key=digest=None
    try:
        key,digest,payload=parse_operation(kind,ident)
        existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        if kind=='create':
            # Ref locks are taken inside create_draft; duplicate concurrent
            # create keys across different refs are also prevented by UNIQUE.
            doc,detail=create_draft(payload,who)
        else:
            doc=lock(StockDocument,ident)
            existing=prior(key,digest,actor_id)
            if existing is not None:return existing
            if doc is None:raise StockError('Документ не найден',404)
            if doc.status!='draft':raise StockError('Проведённый или аннулированный документ неизменяем',409)
            require_revision(doc,payload)
            if kind=='edit':detail=edit_draft(doc,payload)
            elif kind=='post':detail=post_document(doc,who)
            else:
                doc.status='void';doc.voided_at=now_utc();doc.voided_by_id=who.id;doc.voided_by_name=who.username;doc.revision+=1
                detail={'after':document_dict(doc,True)}
        result={'document_id':doc.id};db.session.add(StockOperation(request_key=key,request_digest=digest,document_id=doc.id,actor_id=actor_id,
            actor_name=who.username,operation_type=kind,reason=payload['reason'],detail=detail,result=result))
        db.session.commit();return jsonify(**result,replayed=False)
    except StockError as exc:
        db.session.rollback()
        if key is not None:
            existing=prior(key,digest,actor_id)
            if existing is not None:return existing
        return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback();existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        return error('Документ или остаток изменился. Обновите экран; операция не проведена.',409)


@bp.post('/api/stock/documents')
@staff_required(*STOCK_ROLES)
def document_create():return run('create')


@bp.post('/api/stock/documents/<int:ident>/edit')
@staff_required(*STOCK_ROLES)
def document_edit(ident):return run('edit',ident)


@bp.post('/api/stock/documents/<int:ident>/post')
@staff_required(*STOCK_ROLES)
def document_post(ident):return run('post',ident)


@bp.post('/api/stock/documents/<int:ident>/void')
@staff_required(*STOCK_ROLES)
def document_void(ident):return run('void',ident)


def movement_dict(m):
    return dict(id=m.id,document_id=m.document_id,number=m.document_number,type=m.document_type,origin=m.origin,
        warehouse_id=m.warehouse_id,warehouse_name=m.warehouse_name,product_id=m.product_id,sku=m.sku,name=m.name,base_unit=m.base_unit,
        delta_quantity=display(m.base_unit,m.delta_base),balance_after=display(m.base_unit,m.balance_after),created_at=utc_iso(m.created_at),**movement_cost_fields(m))


@bp.get('/api/stock/movements')
@staff_required(*STOCK_ROLES)
def movements():
    try:
        before=optional_id('before_id');wh=optional_id('warehouse_id');product=optional_id('product_id');query=StockMovement.query
        if before is not None:query=query.filter(StockMovement.id<before)
        if wh is not None:query=query.filter_by(warehouse_id=wh)
        if product is not None:query=query.filter_by(product_id=product)
        rows=query.order_by(StockMovement.id.desc()).limit(101).all()
        from settlement_models import SupplierReturn
        returned={r.document_id:r.id for r in SupplierReturn.query.filter(SupplierReturn.document_id.in_([m.document_id for m in rows[:100]])).all()}
        return jsonify(movements=[dict(movement_dict(m),supplier_return_id=returned.get(m.document_id)) for m in rows[:100]],
            next_before_id=rows[99].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


def init_stock(app):app.register_blueprint(bp)
