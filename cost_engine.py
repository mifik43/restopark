"""Physical batch valuation in the same transaction and locks as movements.
Dated usable stock uses FEFO; undated stock retains FIFO.
Unknown prices remain NULL. Allocation conserves exact integer kopecks; the
last slice of a layer receives its residual, never a fabricated rounding loss.
"""
from models import db
from stock_models import StockProduct
from batch_policy import business_date, usable, fefo_key
from cost_models import StockCostLayer, StockCostAllocation, MAX_SAFE

MAX_REVISION=2147483647


class CostError(ValueError):pass


def layers_for(warehouse_id,product_id):
    return StockCostLayer.query.filter(StockCostLayer.warehouse_id==warehouse_id,StockCostLayer.product_id==product_id,
        StockCostLayer.remaining_quantity_base>0).order_by(StockCostLayer.id).all()


def check_layers(warehouse_id,product_id,before):
    layers=layers_for(warehouse_id,product_id)
    if sum(layer.remaining_quantity_base for layer in layers)!=before:
        raise CostError('Стоимостные слои не совпадают с учётным остатком. Требуется сверка склада; движение не проведено.')
    return layers


def available_for_use(warehouse_id,product_id,before,at,expiry_required=False):
    return sum(layer.remaining_quantity_base for layer in check_layers(warehouse_id,product_id,before)
               if usable(layer,business_date(at),expiry_required))


def apply_valuation(movement,before,line,incoming=None):
    """Caller has locked the warehouse/product. Returns consumed slices for
    a transfer's destination; all changes roll back with the stock movement.
    `before` is the physical quantity before this movement.
    """
    layers=check_layers(movement.warehouse_id,movement.product_id,before)
    delta=movement.delta_base;affected=[]
    if delta<0:
        remaining=-delta
        target_id=line.target_layer_id
        if target_id is not None:
            if movement.document_type!='writeoff' or movement.origin!='manual':
                raise CostError('Выбор конкретной партии разрешён только при ручном списании.')
            target=next((layer for layer in layers if layer.id==target_id),None)
            if (target is None or target.revision!=line.target_layer_revision
                    or target.remaining_quantity_base<remaining):
                raise CostError('Партия, версия или остаток изменились. Обновите список партий и черновик.')
            layers=[target]
        elif movement.origin in ('recipe','production') or movement.document_type=='transfer':
            product=db.session.get(StockProduct,movement.product_id)
            today=business_date(movement.created_at)
            layers=sorted((layer for layer in layers if usable(layer,today,product.expiry_required)),key=fefo_key)
            if sum(layer.remaining_quantity_base for layer in layers)<remaining:
                raise CostError(f'Недостаточно пригодного остатка: {movement.name}. Просрочка и партии без обязательного срока исключены.')
        elif any(layer.batch_code is not None for layer in layers):
            # An aggregate shortage cannot establish which physical lot vanished.
            # Use explicit batch write-off to preserve traceability.
            raise CostError('Есть учтённые партии. Для списания или недостачи выберите конкретную партию.')
        for layer in layers:
            if not remaining:break
            if layer.revision==MAX_REVISION:raise CostError('Достигнут предел версий стоимостного слоя; требуется сверка.')
            take=min(remaining,layer.remaining_quantity_base)
            cost=None if layer.remaining_cost_kopecks is None else layer.remaining_cost_kopecks*take//layer.remaining_quantity_base
            layer.remaining_quantity_base-=take
            if cost is not None:layer.remaining_cost_kopecks-=cost
            layer.revision+=1;remaining-=take
            db.session.add(StockCostAllocation(movement_id=movement.id,layer_id=layer.id,quantity_base=take,cost_kopecks=cost,created_at=movement.created_at))
            affected.append(dict(quantity=take,cost=cost,source_layer_id=layer.id,receipt_movement_id=layer.receipt_movement_id,production_movement_id=layer.production_movement_id,
                                 batch_code=layer.batch_code,manufactured_on=layer.manufactured_on,expires_on=layer.expires_on))
        if remaining:raise CostError('Недостаточно стоимостных слоёв для списания. Требуется сверка.')
    else:
        if movement.document_type=='transfer':
            if incoming is None or sum(piece['quantity'] for piece in incoming)!=delta:raise CostError('Перемещение не содержит точного состава стоимостных слоёв.')
            affected=incoming;origin='transfer'
        elif movement.document_type=='receipt':
            affected=[dict(quantity=delta,cost=line.receipt_cost_kopecks,source_layer_id=None,receipt_movement_id=movement.id,
                batch_code=line.batch_code,manufactured_on=line.manufactured_on,expires_on=line.expires_on)];origin='receipt'
        elif movement.document_type=='production' and movement.origin=='production':
            if not isinstance(incoming,list) or len(incoming)!=1 or incoming[0].get('quantity')!=delta:
                raise CostError('Производство не содержит подтверждённую оценку выхода.')
            affected=[dict(quantity=delta,cost=incoming[0]['cost'],source_layer_id=None,production_movement_id=movement.id,
                batch_code=line.batch_code,manufactured_on=line.manufactured_on,expires_on=line.expires_on)];origin='production'
        elif movement.document_type=='inventory':
            affected=[dict(quantity=delta,cost=None,source_layer_id=None)];origin='inventory'
        else:raise CostError('Неизвестный источник положительного движения.')
        for piece in affected:
            db.session.add(StockCostLayer(warehouse_id=movement.warehouse_id,product_id=movement.product_id,origin=origin,
                source_movement_id=movement.id,source_layer_id=piece['source_layer_id'],receipt_movement_id=piece.get('receipt_movement_id'),production_movement_id=piece.get('production_movement_id'),
                batch_code=piece.get('batch_code'),manufactured_on=piece.get('manufactured_on'),expires_on=piece.get('expires_on'),
                original_quantity_base=piece['quantity'],remaining_quantity_base=piece['quantity'],
                original_cost_kopecks=piece['cost'],remaining_cost_kopecks=piece['cost'],created_at=movement.created_at))
    known=sum(piece['cost'] for piece in affected if piece['cost'] is not None)
    unknown=sum(piece['quantity'] for piece in affected if piece['cost'] is None)
    if not 0<=known<=MAX_SAFE:raise CostError('Стоимость движения превышает допустимый предел.')
    movement.known_cost_kopecks=known;movement.unpriced_quantity_base=unknown;movement.cost_kopecks=known if unknown==0 else None
    return affected


def movement_cost_fields(movement):
    from stock import display
    unpriced=movement.unpriced_quantity_base
    if unpriced is None or movement.known_cost_kopecks is None:state='legacy'
    elif unpriced==0:state='known'
    elif unpriced==abs(movement.delta_base):state='unknown'
    else:state='partial'
    return dict(cost_kopecks=movement.cost_kopecks,known_cost_kopecks=movement.known_cost_kopecks,
                unpriced_quantity=display(movement.base_unit,unpriced),valuation_state=state)


def split_food_cost(source,target):
    """Source quantity has already been reduced by target.quantity. Keep the
    exact residual on the original part; an unknown total stays unknown on both.
    No new warehouse allocation is created by a financial split.
    """
    if source.known_food_cost_kopecks is None:return
    total=source.quantity+target.quantity
    child=source.known_food_cost_kopecks*target.quantity//total
    source.known_food_cost_kopecks-=child;target.known_food_cost_kopecks=child
    if source.actual_food_cost_kopecks is not None:
        target.actual_food_cost_kopecks=child;source.actual_food_cost_kopecks=source.known_food_cost_kopecks
