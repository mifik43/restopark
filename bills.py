"""Staff bill operations. No actual payments, refunds or fiscal documents.
Every mutation serializes on the visit then its order; kitchen serializes on the
same order row. Financial edits are versioned, audited and idempotent.
"""
import hashlib
import json
import uuid

from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy.exc import IntegrityError

from kds import aggregate
from recipes import copy_snapshot
from models import (db, BillOperation, DiningVisit, HelpRequest, Order, OrderEvent,
                    OrderItem, OrderItemEvent, OrderItemModifier)
from pos import (POS_ROLES, active_visit, lock_open_visit, lock_room, lock_table,
                 now_utc, valid_id, visit_event)
from staff import current_staff, staff_required

bp = Blueprint('bills', __name__)
MANAGEMENT = ('admin', 'manager')
MAX_INT = 2147483647


class BillError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def error(message, status=400):
    db.session.rollback()
    return jsonify(error=message), status


def integer(value, low=0, high=MAX_INT):
    return type(value) is int and low <= value <= high


def parse_operation(kind, visit_id, order_id=None):
    if not valid_id(visit_id) or (order_id is not None and not valid_id(order_id)):
        raise BillError('Счёт или заказ не найден', 404)
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict): raise BillError('Ожидается JSON-объект')
    try:
        parsed = uuid.UUID(request.headers.get('Idempotency-Key', ''))
        if parsed.version != 4: raise ValueError()
        key = str(parsed)
    except (ValueError, AttributeError):
        raise BillError('Требуется уникальный ключ операции UUID v4')
    reason = data.get('reason')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200 or not reason.strip().isprintable():
        raise BillError('Укажите причину от 1 до 200 символов')
    result = {'reason': reason.strip()}
    if kind == 'transfer':
        for field in ('target_table_id','expected_table_id'):
            if not valid_id(data.get(field)): raise BillError('Укажите исходный и новый стол')
            result[field] = data[field]
    else:
        revision = data.get('financial_revision')
        if not integer(revision): raise BillError('Требуется актуальная версия суммы заказа')
        result['financial_revision'] = revision
    if kind == 'discount':
        mode, value = data.get('mode'), data.get('value')
        if mode not in ('fixed','percent') or not integer(value,0,100 if mode=='percent' else MAX_INT):
            raise BillError('Скидка — целое число рублей или процентов от 0 до 100')
        result.update(mode=mode,value=value)
    if kind == 'cancel':
        if not valid_id(data.get('item_id')): raise BillError('Укажите позицию')
        result['item_id'] = data['item_id']
        if 'expected_status' in data:
            if data['expected_status'] not in ('confirmed','cooking','ready'):raise BillError('Некорректный статус позиции')
            result['expected_status']=data['expected_status']
    if kind == 'split':
        lines = data.get('lines')
        if not isinstance(lines,list) or not 1 <= len(lines) <= 100:
            raise BillError('Выберите от 1 до 100 позиций для отдельного счёта')
        selected = {}
        for line in lines:
            if not isinstance(line,dict) or not valid_id(line.get('item_id')) or not integer(line.get('quantity'),1,100):
                raise BillError('Некорректная позиция или количество')
            if line['item_id'] in selected: raise BillError('Позиции не должны повторяться')
            selected[line['item_id']] = line['quantity']
        result['lines'] = [{'item_id':i,'quantity':q} for i,q in sorted(selected.items())]
    intent = {'type':kind,'visit_id':visit_id,'order_id':order_id,'payload':result}
    digest = hashlib.sha256(json.dumps(intent,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,result


def existing_operation(key,digest,actor_id):
    found = BillOperation.query.filter_by(request_key=key).one_or_none()
    if found is None: return None
    if found.actor_id != actor_id or found.request_digest != digest:
        return error('Ключ уже использован для другой операции',409)
    result = dict(found.result)
    db.session.rollback()
    return jsonify(**result,replayed=True)


def lock_order(order_id,visit_id=None):
    """Lock order using a real write, compatible with SQLite and PG."""
    if not valid_id(order_id): return None
    query=Order.query.filter_by(id=order_id)
    if visit_id is not None: query=query.filter_by(visit_id=visit_id)
    changed=query.update({Order.fulfillment_revision:Order.fulfillment_revision+1},synchronize_session=False)
    if changed!=1:return None
    return db.session.get(Order,order_id,populate_existing=True)


def financial_order(order, data):
    if not order: raise BillError('Заказ не найден в этом счёте',404)
    if order.payment_status!='unpaid': raise BillError('Оплаченные или старые отмеченные заказы не изменяются. Нужна отдельная процедура возврата.',409)
    from payments import order_payment_projections
    if order_payment_projections([order])[order.id]['payment_reconciliation']!='unpaid':
        raise BillError('Запись оплаты противоречит журналу. Изменять сумму нельзя до сверки.',409)
    if order.financial_revision != data['financial_revision']:
        raise BillError('Сумма заказа или состав уже изменились. Обновите счёт.',409)
    if order.financial_revision>=MAX_INT: raise BillError('Достигнут предел версий заказа',409)
    lines=order.items.order_by(OrderItem.id).all()
    active=[line for line in lines if line.status!='cancelled']
    if not active or any(not integer(line.quantity,1,100) or not integer(line.price) for line in active):
        raise BillError('Нет действующих позиций или требуется сверка старого заказа',409)
    gross=sum(line.quantity*line.price for line in active)
    if gross>MAX_INT or not integer(order.discount_amount) or gross-order.discount_amount!=order.total_price or order.total_price<0:
        raise BillError('Сумма заказа требует ручной сверки',409)
    if order.original_total_price is None: order.original_total_price=order.total_price
    return lines,active,gross


def update_order(order,lines,new_total):
    order.total_price=new_total
    order.financial_revision+=1
    order.status=aggregate(lines)


def transfer(visit,data):
    if visit.table_id!=data['expected_table_id']:
        raise BillError('Стол уже изменился. Обновите зал.',409)
    target_id=data['target_table_id']
    if target_id==visit.table_id:
        raise BillError('Выберите другой свободный стол',409)
    # Table opens/configuration share the table row lock. Lock both in stable
    # order so two simultaneous transfers cannot occupy the same destination.
    tables={i:lock_table(i,require_active=True) for i in sorted((visit.table_id,target_id))}
    target=tables[target_id]
    if not target or not tables[visit.table_id]: raise BillError('Стол отключён или не найден',409)
    if active_visit(target_id): raise BillError('На новом столе уже открыт счёт',409)
    from reservations import protected_now, transfer_capacity
    if protected_now(target_id): raise BillError('Новый стол защищён бронированием',409)
    if not transfer_capacity(visit.id,target): raise BillError('На новом столе недостаточно мест для гостей брони',409)
    room=lock_room(target.room_id)
    if not room: raise BillError('Зал не найден',409)
    detail=dict(from_table_id=visit.table_id,from_table=visit.table_label,from_room=visit.room_name,
                to_table_id=target.id,to_table=target.label,to_room=room.name)
    visit.table_id=target.id;visit.table_label=target.label;visit.room_name=room.name
    visit.guest_token_hash=None;visit.guest_token_expires_at=None
    HelpRequest.query.filter_by(visit_id=visit.id,resolved=False).update({'table_number':target.label},synchronize_session=False)
    visit_event(visit,'transferred')
    return detail,dict(visit_id=visit.id,table_id=target.id)


def discount(visit,order,data):
    lines,active,gross=financial_order(order,data)
    mode,value=data['mode'],data['value']
    amount=gross*value//100 if mode=='percent' else value
    if amount>gross: raise BillError('Скидка не может превышать сумму действующих позиций',409)
    detail=dict(mode=mode,value=value,old_discount=order.discount_amount,new_discount=amount,
                old_total=order.total_price,new_total=gross-amount)
    order.discount_amount=amount
    update_order(order,lines,gross-amount)
    db.session.add(OrderEvent(order_id=order.id,actor_id=current_staff().id,event_type='bill_discount',detail=str(amount)))
    return detail,dict(visit_id=visit.id,order_id=order.id)


def cancel(visit,order,data):
    lines,active,gross=financial_order(order,data)
    if order.discount_amount: raise BillError('Сначала снимите скидку, затем отмените позицию',409)
    line=next((x for x in active if x.id==data['item_id']),None)
    if line is None: raise BillError('Позиция не найдена или уже отменена',409)
    if line.status=='completed': raise BillError('Выданная позиция не может быть отменена этой операцией',409)
    if 'expected_status' in data and line.status!=data['expected_status']:
        raise BillError('Статус приготовления изменился. Обновите счёт и подтвердите отмену снова.',409)
    who=current_staff();now=now_utc();previous=line.status
    new_total=gross-line.price*line.quantity
    detail=dict(item_id=line.id,name=line.configured_name,quantity=line.quantity,previous_status=previous,
                old_total=order.total_price,new_total=new_total,station_id=line.station_id,station_name=line.station_name,
                order_number=order.order_number,table=visit.table_label,room=visit.room_name,recipe_state=line.recipe_state,consumption_document_id=line.consumption_document_id,course_number=line.course_number,course_held=bool(line.course_held))
    line.status='cancelled';line.course_held=False;line.cancelled_at=now;line.cancelled_by_id=who.id;line.cancel_reason=data['reason']
    db.session.add(OrderItemEvent(order_item_id=line.id,actor_id=who.id,status='cancelled',created_at=now))
    update_order(order,lines,new_total)
    db.session.add(OrderEvent(order_id=order.id,actor_id=who.id,event_type='bill_cancel',detail=str(line.id)))
    return detail,dict(visit_id=visit.id,order_id=order.id)


def split(visit,order,data):
    lines,active,gross=financial_order(order,data)
    if order.discount_amount: raise BillError('Сначала снимите скидку, затем разделите заказ',409)
    by_id={line.id:line for line in active}
    selections={x['item_id']:x['quantity'] for x in data['lines']}
    if any(i not in by_id or q>by_id[i].quantity for i,q in selections.items()):
        raise BillError('Позиция или количество изменились. Обновите счёт.',409)
    if sum(selections.values())>=sum(line.quantity for line in active):
        raise BillError('В исходном заказе должна остаться хотя бы одна действующая порция',409)
    moved=sum(by_id[i].price*q for i,q in selections.items())
    child=Order(order_number=current_app.extensions['resto_order_number'](),status=order.fulfillment_status,
                paid=False,total_price=moved,original_total_price=moved,financial_revision=1,
                split_from_order_id=order.id,visit_id=visit.id,source=order.source,
                created_at=order.created_at,customer_name=order.customer_name,serve_time=order.serve_time,
                is_main_order=order.is_main_order,course_group_key=order.course_group_key)
    db.session.add(child);db.session.flush()
    detail_lines=[];child_lines=[];remaining=[]
    for line in lines:
        quantity=selections.get(line.id,0)
        if not quantity:
            remaining.append(line);continue
        old_id=line.id;name=line.configured_name
        if quantity==line.quantity:
            # Preserve the physical line ID and its true event history.
            line.order_id=child.id;new_line=line
        else:
            # Partial portion: snapshot what actually happened to the shared
            # line, but do not forge new historical events for the clone.
            line.quantity-=quantity;remaining.append(line)
            new_line=OrderItem(order_id=child.id,menu_item_id=line.menu_item_id,item_name=line.item_name,
                quantity=quantity,price=line.price,base_price=line.base_price,estimated_time=line.estimated_time,
                station_id=line.station_id,station_name=line.station_name,status=line.status,
                course_number=line.course_number,course_held=line.course_held,course_released_at=line.course_released_at,
                started_at=line.started_at,ready_at=line.ready_at,served_at=line.served_at,split_from_item_id=line.id)
            new_line.modifiers=[OrderItemModifier(option_id=m.option_id,group_name=m.group_name,name=m.name,price_delta=m.price_delta) for m in line.modifiers]
            copy_snapshot(line,new_line)
            db.session.add(new_line)
        db.session.flush();child_lines.append(new_line)
        detail_lines.append(dict(item_id=old_id,new_item_id=new_line.id,quantity=quantity,name=name))
    old_total=order.total_price;update_order(order,remaining,gross-moved)
    child.status=aggregate(child_lines)
    who=current_staff()
    db.session.add_all([OrderEvent(order_id=order.id,actor_id=who.id,event_type='bill_split',detail=str(child.id)),
                        OrderEvent(order_id=child.id,actor_id=who.id,event_type='split_created',detail=str(order.id))])
    detail=dict(old_total=old_total,new_parent_total=order.total_price,new_order_total=child.total_price,
                new_order_id=child.id,lines=detail_lines)
    return detail,dict(visit_id=visit.id,order_id=order.id,new_order_id=child.id)


def run(kind,visit_id,order_id=None):
    who=current_staff()
    try:
        key,digest,data=parse_operation(kind,visit_id,order_id)
        existing=existing_operation(key,digest,who.id)
        if existing is not None:return existing
        visit=lock_open_visit(visit_id)
        if not visit:
            existing=existing_operation(key,digest,who.id)
            if existing is not None:return existing
            raise BillError('Открытый счёт не найден',409)
        # Recheck after the serialization lock: a retry may have waited for the
        # original operation. A changed payload cannot reuse the same receipt.
        existing=existing_operation(key,digest,who.id)
        if existing is not None:return existing
        if kind=='transfer':
            detail,result=transfer(visit,data)
        else:
            order=lock_order(order_id,visit_id)
            detail,result={'split':split,'cancel':cancel,'discount':discount}[kind](visit,order,data)
        db.session.add(BillOperation(request_key=key,request_digest=digest,visit_id=visit.id,order_id=order_id,
            actor_id=who.id,actor_name=who.username,operation_type=kind,reason=data['reason'],detail=detail,result=result))
        db.session.commit()
        return jsonify(**result,replayed=False)
    except BillError as exc:
        return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback()
        existing=existing_operation(key,digest,who.id)
        if existing is not None:return existing
        return error('Счёт изменился или операция не завершилась. Обновите экран перед повтором.',409)


@bp.post('/api/pos/visits/<int:visit_id>/transfer')
@staff_required(*POS_ROLES)
def transfer_route(visit_id):
    return run('transfer',visit_id)


@bp.post('/api/pos/visits/<int:visit_id>/orders/<int:order_id>/split')
@staff_required(*POS_ROLES)
def split_route(visit_id,order_id):
    return run('split',visit_id,order_id)


@bp.post('/api/pos/visits/<int:visit_id>/orders/<int:order_id>/cancel')
@staff_required(*MANAGEMENT)
def cancel_route(visit_id,order_id):
    return run('cancel',visit_id,order_id)


@bp.post('/api/pos/visits/<int:visit_id>/orders/<int:order_id>/discount')
@staff_required(*MANAGEMENT)
def discount_route(visit_id,order_id):
    return run('discount',visit_id,order_id)


@bp.get('/pos/bill-history')
@staff_required(*MANAGEMENT)
def history_page():
    return render_template('bill_history.html')


@bp.get('/api/pos/operations')
@staff_required(*MANAGEMENT)
def history():
    raw=request.args.get('before_id')
    query=BillOperation.query
    if raw is not None:
        if not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw)):
            return error('Некорректная страница журнала')
        query=query.filter(BillOperation.id<int(raw))
    operations=query.order_by(BillOperation.id.desc()).limit(101).all()
    return jsonify(operations=[op.to_dict() for op in operations[:100]],
                   next_before_id=operations[99].id if len(operations)>100 else None)


def init_bills(app,generate_order_number):
    app.extensions['resto_order_number']=generate_order_number
    app.register_blueprint(bp)
