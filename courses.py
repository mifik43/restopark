"""Manual sequential course fire for POS. Financial splits share one sequence.
Course release is scheduling, not kitchen preparation, stock or payment.
"""
from collections import defaultdict
from flask import Blueprint, jsonify
from sqlalchemy.exc import IntegrityError

from models import db, Order, OrderItem, OrderEvent
from pos import POS_ROLES, lock_open_visit, valid_id, now_utc, error, json_body
from staff import current_staff, staff_required

bp=Blueprint('courses',__name__)


def sequence(lines):
    pending=[line for line in lines if line.course_held and line.status!='cancelled']
    if not pending:return None,[],False
    number=min(line.course_number for line in pending)
    selected=[line for line in pending if line.course_number==number]
    ready=all(line.status in ('completed','cancelled') for line in lines if line.course_number<number)
    return number,selected,ready


def course_controls(orders):
    groups=defaultdict(list)
    for order in orders:
        if order.course_group_key:
            groups[order.course_group_key].append(order.id)
    result={}
    if not groups:return result
    by_order=defaultdict(list)
    for line in OrderItem.query.filter(OrderItem.order_id.in_([oid for ids in groups.values() for oid in ids])).all():
        by_order[line.order_id].append(line)
    for ids in groups.values():
        number,items,ready=sequence([line for oid in ids for line in by_order[oid]])
        if items:
            # One button across all split checks; it stays on a check containing
            # an actual held line instead of whichever check was created first.
            anchor=min(line.order_id for line in items)
            result[anchor]={'next_course':number,'next_course_portions':sum(line.quantity for line in items),
                            'can_release_course':ready,'course_split_group':len(ids)>1}
    return result


@bp.post('/api/pos/visits/<int:visit_id>/orders/<int:order_id>/courses/<int:course>/release')
@staff_required(*POS_ROLES)
def release(visit_id,order_id,course):
    if not valid_id(visit_id) or not valid_id(order_id) or not 2<=course<=6:
        return error('Счёт, заказ или курс не найден.',404)
    try:json_body()
    except ValueError as exc:return error(str(exc))
    # The visit lock also serializes financial split, transfer, checkout and
    # closure. KDS only locks individual orders, never a visit in reverse.
    if not lock_open_visit(visit_id):return error('Счёт закрыт или не найден.',409)
    original=Order.query.filter_by(id=order_id,visit_id=visit_id).one_or_none()
    if not original or not original.course_group_key:return error('Группа курсов не найдена.',404)
    ids=[row.id for row in Order.query.with_entities(Order.id).filter_by(
        visit_id=visit_id,course_group_key=original.course_group_key).order_by(Order.id)]
    # Serialize on the same order rows as all KDS status mutations. Held lines
    # cannot race into preparation before this transaction commits.
    for oid in ids:
        if Order.query.filter_by(id=oid,visit_id=visit_id).update(
                {Order.fulfillment_revision:Order.fulfillment_revision+1},synchronize_session=False)!=1:
            return error('Состав группы курсов изменился.',409)
    lines=OrderItem.query.filter(OrderItem.order_id.in_(ids)).order_by(OrderItem.id).all()
    number,selected,ready=sequence(lines)
    requested=[line for line in lines if line.course_number==course]
    if requested and not any(line.course_held for line in requested) and any(line.course_released_at for line in requested):
        # Retry after ambiguous network response never releases another course.
        db.session.rollback();return jsonify(course=course,replayed=True)
    if number!=course:return error('Сначала разрешите ближайший ожидающий курс.',409)
    if not ready:return error('Сначала завершите выдачу всех предыдущих курсов.',409)
    at=now_utc();count=defaultdict(int)
    for line in selected:
        if line.status!='confirmed':return error('Состояние позиции изменилось.',409)
        line.course_held=False;line.course_released_at=at;count[line.order_id]+=line.quantity
    for oid,portions in count.items():
        db.session.add(OrderEvent(order_id=oid,actor_id=current_staff().id,event_type='course_released',detail=f'course={course};portions={portions}',created_at=at))
    try:db.session.commit()
    except IntegrityError:return error('Не удалось разрешить курс. Обновите счёт и повторите.',409)
    return jsonify(course=course,portions=sum(count.values()))


def init_courses(app):
    app.register_blueprint(bp)
