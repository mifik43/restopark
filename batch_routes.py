"""Physical lot shelf-life and traceability. Read-only; use stock documents for writes."""
from datetime import timedelta
from flask import Blueprint,current_app,jsonify,request
from sqlalchemy import case,func
from sqlalchemy.orm import aliased
from models import db, utc_iso
from stock import STOCK_ROLES, StockError, error, optional_id, display
from stock_models import StockWarehouse, StockProduct, StockMovement, StockDocument
from cost_models import StockCostLayer, StockCostAllocation
from batch_policy import business_date, expiry_state, usable
from staff import staff_required
from pos import valid_id

bp=Blueprint('batches',__name__)
LIMIT=100
STATES=('expired','soon','fresh','unknown')


def horizon():
    value=request.args.get('days','7')
    if value not in ('3','7','14','30'):raise StockError('Выберите горизонт 3, 7, 14 или 30 дней')
    return int(value)


def lot_query():
    receipt=aliased(StockMovement);doc=aliased(StockDocument)
    return db.session.query(StockCostLayer,StockWarehouse,StockProduct,doc).join(
        StockWarehouse,StockWarehouse.id==StockCostLayer.warehouse_id).join(
        StockProduct,StockProduct.id==StockCostLayer.product_id).outerjoin(
        receipt,receipt.id==func.coalesce(StockCostLayer.receipt_movement_id,StockCostLayer.production_movement_id)).outerjoin(doc,doc.id==receipt.document_id)


def lot_dict(layer,warehouse,product,receipt,today,days):
    return dict(id=layer.id, revision=layer.revision, warehouse_id=warehouse.id,warehouse_name=warehouse.name,
        product_id=product.id,sku=product.sku,name=product.name,base_unit=product.base_unit,
        batch_code=layer.batch_code,manufactured_on=layer.manufactured_on.isoformat() if layer.manufactured_on else None,
        expires_on=layer.expires_on.isoformat() if layer.expires_on else None,
        days_remaining=(layer.expires_on-today).days if layer.expires_on else None,
        expiry_required=product.expiry_required,state=expiry_state(layer,today,days),
        usable=bool(layer.remaining_quantity_base and usable(layer,today,product.expiry_required)),
        original_quantity=display(product.base_unit,layer.original_quantity_base),
        remaining_quantity=display(product.base_unit,layer.remaining_quantity_base),
        origin=layer.origin,arrived_at=utc_iso(layer.created_at),source_layer_id=layer.source_layer_id,
        receipt_movement_id=layer.receipt_movement_id,receipt_document_id=receipt.id if receipt and layer.receipt_movement_id else None,
        production_movement_id=layer.production_movement_id,production_document_id=receipt.id if receipt and layer.production_movement_id else None,
        production_number=receipt.number if receipt and layer.production_movement_id else None,
        receipt_number=receipt.number if receipt and layer.receipt_movement_id else None,supplier_name=receipt.supplier_name if receipt and layer.receipt_movement_id else None)


@bp.get('/api/stock/batches')
@staff_required(*STOCK_ROLES)
def batches():
    try:
        wh=optional_id('warehouse_id');product=optional_id('product_id');before=optional_id('before_id')
        days=horizon();today=business_date();end=today+timedelta(days=days)
        status=request.args.get('state','all')
        if status not in ('all','unknown_required',*STATES):raise StockError('Некорректный фильтр срока')
        query=lot_query().filter(StockCostLayer.remaining_quantity_base>0)
        if wh is not None:query=query.filter(StockCostLayer.warehouse_id==wh)
        if product is not None:query=query.filter(StockCostLayer.product_id==product)
        predicates={
            'expired':StockCostLayer.expires_on<today,
            'soon':StockCostLayer.expires_on.between(today,end),
            'fresh':StockCostLayer.expires_on>end,
            'unknown':StockCostLayer.expires_on.is_(None)
        }
        groups=query.with_entities(*(func.count(case((predicate,1))).label(key)
                                    for key,predicate in predicates.items()),
            func.count(case(((StockProduct.expiry_required.is_(True)&StockCostLayer.expires_on.is_(None)),1)))).one()
        counts=dict(zip(predicates,groups[:-1],strict=True))
        required_without_expiry=groups[-1]
        summary_only=request.args.get('summary','0')
        if summary_only not in ('0','1'):raise StockError('Некорректный режим сводки')
        if summary_only=='1':
            return jsonify(today=today.isoformat(),days=days,timezone=current_app.config['RESTAURANT_TIMEZONE'],
                counts=counts,required_without_expiry=required_without_expiry,batches=[],next_before_id=None)
        if status=='unknown_required':query=query.filter(StockProduct.expiry_required.is_(True),StockCostLayer.expires_on.is_(None))
        elif status!='all':query=query.filter(predicates[status])
        if before is not None:query=query.filter(StockCostLayer.id<before)
        rows=query.order_by(StockCostLayer.id.desc()).limit(LIMIT+1).all()
        return jsonify(today=today.isoformat(),days=days,timezone=current_app.config['RESTAURANT_TIMEZONE'],
            counts=counts,required_without_expiry=required_without_expiry,batches=[lot_dict(*row,today,days) for row in rows[:LIMIT]],
            next_before_id=rows[LIMIT-1][0].id if len(rows)>LIMIT else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/stock/batches/<int:ident>/trace')
@staff_required(*STOCK_ROLES)
def trace(ident):
    if not valid_id(ident):return error("Партия не найдена",404)
    row=lot_query().filter(StockCostLayer.id==ident).first()
    if not row:return error('Партия не найдена',404)
    layer,warehouse,product,receipt=row
    today=business_date();days=7
    # Trace the explicit original receipt identity and each movement allocation;
    # no fabricated origin for layers created before this migration.
    related_query=lot_query().filter(StockCostLayer.production_movement_id==layer.production_movement_id) if layer.production_movement_id else lot_query().filter(StockCostLayer.receipt_movement_id==layer.receipt_movement_id) if layer.receipt_movement_id else lot_query().filter(
        (StockCostLayer.source_layer_id==layer.id)|(StockCostLayer.id==layer.source_layer_id)|(StockCostLayer.id==layer.id))
    related=related_query.order_by(StockCostLayer.id).limit(LIMIT+1).all()
    try:before=optional_id('before_id')
    except StockError as exc:return error(str(exc),exc.status)
    history=db.session.query(StockCostAllocation,StockMovement).join(
        StockMovement,StockMovement.id==StockCostAllocation.movement_id).filter(StockCostAllocation.layer_id==layer.id)
    if before is not None:history=history.filter(StockCostAllocation.id<before)
    allocations=history.order_by(StockCostAllocation.id.desc()).limit(LIMIT+1).all()
    arrival=db.session.get(StockMovement,layer.source_movement_id) if layer.source_movement_id else None
    return jsonify(batch=lot_dict(*row,today,days),arrival=dict(document_id=arrival.document_id,number=arrival.document_number) if arrival else None,
        related=[lot_dict(*other,today,days) for other in related[:LIMIT]],related_truncated=len(related)>LIMIT,
        allocations=[dict(id=a.id,movement_id=m.id,document_number=m.document_number,document_id=m.document_id,
                          document_type=m.document_type,origin=m.origin,quantity=display(product.base_unit,a.quantity_base),
                          created_at=utc_iso(m.created_at)) for a,m in allocations[:LIMIT]],
        next_before_id=allocations[LIMIT-1][0].id if len(allocations)>LIMIT else None)


def init_batches(app):app.register_blueprint(bp)
