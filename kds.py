"""Kitchen and catalog operations. Checkout and menu mutations lock the dish row;
fulfillment mutations lock the order before inspecting any individual line.
"""
from datetime import datetime, timedelta, timezone
import unicodedata

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy.exc import IntegrityError

from models import (db, KitchenStation, MenuItem, ModifierGroup, ModifierOption,
                    Order, OrderItem, OrderEvent, OrderItemEvent, CatalogEvent, BillOperation)
from staff import current_staff, staff_required
from recipes import consume_before_start
from stock import StockError

bp = Blueprint('kds', __name__)
MANAGEMENT = ('admin', 'manager')
KITCHEN = (*MANAGEMENT, 'kitchen')
MAX_ID = 2147483647
NEXT = {'confirmed': 'cooking', 'cooking': 'ready', 'ready': 'completed'}


def error(message, status=400):
    db.session.rollback()
    return jsonify(error=message), status


def body():
    return request.get_json(silent=True) if request.is_json else None


def valid_id(value):
    return type(value) is int and 1 <= value <= MAX_ID


def label(value):
    if not isinstance(value, str):
        raise ValueError('Укажите название')
    value = value.strip()
    if not 1 <= len(value) <= 80 or len(value.casefold()) > 160 or any(unicodedata.category(c).startswith('C') for c in value):
        raise ValueError('Название должно содержать от 1 до 80 символов без управляющих знаков')
    return value


def lock_menu(item_id):
    if not valid_id(item_id):
        return None
    # A write lock also works for SQLite development. In PostgreSQL checkout
    # holds FOR UPDATE on the same row until the order snapshots are committed.
    count = MenuItem.query.filter_by(id=item_id).update(
        {MenuItem.catalog_revision: MenuItem.catalog_revision + 1}, synchronize_session=False)
    if count != 1:
        return None
    return db.session.get(MenuItem, item_id, populate_existing=True)


def stale_revision(data, item):
    # The catalog revision delivered on read precedes this transaction's lock.
    return 'catalog_revision' in data and (type(data['catalog_revision']) is not int or
        data['catalog_revision'] != item.catalog_revision - 1)


def audit(item, event_type, detail):
    db.session.add(CatalogEvent(menu_item_id=item.id, actor_id=current_staff().id,
                                 event_type=event_type, detail=detail))


def commit_item(item):
    db.session.commit()
    return jsonify(item=item.to_dict())


@bp.get('/kds/settings')
@staff_required(*KITCHEN)
def settings():
    return render_template('kds_settings.html')


def stations():
    return [s.to_dict() for s in KitchenStation.query.order_by(KitchenStation.name, KitchenStation.id)]


@bp.get('/api/kds/stations')
@staff_required(*KITCHEN)
def station_list():
    return jsonify(stations=stations())


@bp.get('/api/kds/catalog')
@staff_required(*KITCHEN)
def catalog():
    return jsonify(stations=stations(), items=[item.to_dict() for item in
        MenuItem.query.order_by(MenuItem.name, MenuItem.id)])


@bp.post('/api/kds/stations')
@staff_required(*MANAGEMENT)
def create_station():
    data = body()
    try:
        if not isinstance(data, dict): raise ValueError('Ожидается JSON-объект')
        name = label(data.get('name'))
    except ValueError as exc:
        return error(str(exc))
    station = KitchenStation(name=name, name_key=name.casefold(), active=True)
    try:
        db.session.add(station); db.session.commit()
    except IntegrityError:
        return error('Цех с таким названием уже существует', 409)
    return jsonify(station=station.to_dict())


@bp.post('/api/kds/stations/<int:station_id>')
@staff_required(*MANAGEMENT)
def edit_station(station_id):
    data = body()
    try:
        if not isinstance(data, dict): raise ValueError('Ожидается JSON-объект')
        name = label(data.get('name'))
        active = data.get('active', True)
        if type(active) is not bool: raise ValueError('Некорректный статус цеха')
    except ValueError as exc:
        return error(str(exc))
    if not valid_id(station_id): return error('Цех не найден', 404)
    # Lock station before testing assignments; assignment uses this same lock.
    count = KitchenStation.query.filter_by(id=station_id).update(
        {KitchenStation.active: KitchenStation.active}, synchronize_session=False)
    if count != 1: return error('Цех не найден', 404)
    station = db.session.get(KitchenStation, station_id, populate_existing=True)
    if not active and MenuItem.query.filter_by(station_id=station_id).first():
        return error('Сначала переназначьте все блюда этого цеха', 409)
    station.name, station.name_key, station.active = name, name.casefold(), active
    try: db.session.commit()
    except IntegrityError: return error('Цех с таким названием уже существует', 409)
    return jsonify(station=station.to_dict())


@bp.post('/api/kds/menu/<int:item_id>/station')
@staff_required(*MANAGEMENT)
def assign_station(item_id):
    data = body()
    if not isinstance(data, dict) or 'station_id' not in data: return error('Укажите цех')
    station_id = data['station_id']
    if station_id is not None and not valid_id(station_id): return error('Некорректный цех')
    # Station first, then dish. Deactivation and assignment cannot race.
    if station_id is not None:
        count = KitchenStation.query.filter_by(id=station_id, active=True).update(
            {KitchenStation.active: KitchenStation.active}, synchronize_session=False)
        if count != 1: return error('Цех отключён или не найден', 409)
    item = lock_menu(item_id)
    if not item: return error('Блюдо не найдено', 404)
    if stale_revision(data, item): return error('Каталог изменился. Обновите экран.', 409)
    if item.station_id != station_id:
        item.station_id = station_id
        audit(item, 'station', str(station_id) if station_id is not None else 'unassigned')
    return commit_item(item)


@bp.post('/api/kds/menu/<int:item_id>/availability')
@staff_required(*KITCHEN)
def availability(item_id):
    data = body()
    if not isinstance(data, dict) or type(data.get('is_available')) is not bool:
        return error('Некорректная доступность блюда')
    item = lock_menu(item_id)
    if not item: return error('Блюдо не найдено', 404)
    if stale_revision(data, item): return error('Каталог изменился. Обновите экран.', 409)
    # The kitchen may stop and resume published products, never unarchive one.
    if not item.is_available: return error('Блюдо снято с публикации администратором', 409)
    stopped = not data['is_available']
    if item.stop_listed != stopped:
        item.stop_listed = stopped
        audit(item, 'availability', 'stopped' if stopped else 'resumed')
    return commit_item(item)


def validate_groups(groups):
    if not isinstance(groups, list) or len(groups) > 12:
        raise ValueError('Допустимо не более 12 групп модификаторов')
    result, names, max_total = [], set(), 0
    for group in groups:
        if not isinstance(group, dict): raise ValueError('Некорректная группа')
        name = label(group.get('name'))
        if name.casefold() in names: raise ValueError('Названия групп не должны повторяться')
        names.add(name.casefold())
        lower, upper = group.get('min_select'), group.get('max_select')
        options = group.get('options')
        if not isinstance(options, list) or not 1 <= len(options) <= 24:
            raise ValueError('В группе должно быть от 1 до 24 вариантов')
        if type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper <= len(options) or upper < 1:
            raise ValueError('Некорректное минимальное и максимальное количество вариантов')
        result_options, seen = [], set()
        for opt in options:
            if not isinstance(opt, dict): raise ValueError('Некорректный вариант')
            opt_name = label(opt.get('name'))
            if opt_name.casefold() in seen: raise ValueError('Названия вариантов в группе не должны повторяться')
            seen.add(opt_name.casefold())
            price, active = opt.get('price_delta'), opt.get('active', True)
            if type(price) is not int or not 0 <= price <= 1000000 or type(active) is not bool:
                raise ValueError('Доплата должна быть целым числом от 0 до 1 000 000 ₽')
            result_options.append(dict(name=opt_name, price_delta=price, active=active))
        if sum(o['active'] for o in result_options) < lower:
            raise ValueError('Недостаточно активных вариантов для обязательной группы')
        max_total += upper
        result.append((name, lower, upper, result_options))
    if max_total > 60: raise ValueError('Слишком много одновременно выбираемых вариантов')
    return result


@bp.post('/api/kds/menu/<int:item_id>/modifiers')
@staff_required(*MANAGEMENT)
def replace_modifiers(item_id):
    data = body()
    try:
        if not isinstance(data, dict): raise ValueError('Ожидается JSON-объект')
        groups = validate_groups(data.get('groups'))
    except ValueError as exc: return error(str(exc))
    item = lock_menu(item_id)
    if not item: return error('Блюдо не найдено', 404)
    if stale_revision(data, item): return error('Каталог изменился. Обновите экран.', 409)
    # Never reuse option IDs: old carts must either replay their original order
    # or explicitly choose current modifiers, not silently select a new option.
    ModifierGroup.query.filter_by(menu_item_id=item.id, active=True).update(
        {ModifierGroup.active: False}, synchronize_session=False)
    for name, lower, upper, options in groups:
        group = ModifierGroup(menu_item_id=item.id, name=name, min_select=lower, max_select=upper, active=True)
        db.session.add(group); db.session.flush()
        db.session.add_all([ModifierOption(group_id=group.id, **opt) for opt in options])
    audit(item, 'modifiers', f'{len(groups)} groups')
    return commit_item(item)


def resolve_modifiers(item, requested_ids):
    """Return trusted selected option snapshots for one variant of a dish."""
    remaining = set(requested_ids)
    snapshots = []
    for group in item.modifier_groups:
        selected = [opt for opt in group.options if opt.active and opt.id in remaining]
        if not group.min_select <= len(selected) <= group.max_select:
            raise ValueError(f'Настройте варианты блюда «{item.name}»: {group.name}')
        for opt in selected:
            remaining.remove(opt.id)
            snapshots.append(dict(option_id=opt.id, group_name=group.name, name=opt.name, price_delta=opt.price_delta))
    if remaining:
        raise ValueError(f'Модификаторы блюда «{item.name}» изменились. Обновите меню.')
    return snapshots


def aggregate(items):
    states = {item.status for item in items if item.status!='cancelled'}
    if not states:return 'cancelled'
    if states == {'completed'}: return 'completed'
    if states <= {'ready', 'completed'}: return 'ready'
    if states == {'confirmed'}: return 'confirmed'
    return 'cooking'


def change_status(order_id, item_id=None):
    data = body()
    target = data.get('status') if isinstance(data, dict) else None
    if target not in ('cooking', 'ready', 'completed'): return error('Неизвестный статус')
    who = current_staff()
    if who.role not in (*MANAGEMENT, 'waiter' if target == 'completed' else 'kitchen'):
        return error('Недостаточно прав', 403)
    if not valid_id(order_id) or (item_id is not None and not valid_id(item_id)):
        return error('Заказ или позиция не найдены', 404)
    # Serialize every line transition, even if aggregate status does not change.
    # The cash recording path also updates this order row but separate fields.
    count = Order.query.filter_by(id=order_id).update(
        {Order.fulfillment_revision: Order.fulfillment_revision + 1}, synchronize_session=False)
    if count != 1: return error('Заказ не найден', 404)
    order = db.session.get(Order, order_id, populate_existing=True)
    items = order.items.order_by(OrderItem.id).all()
    old = order.fulfillment_status
    selected = [item for item in items if item.status!='cancelled'] if item_id is None else [item for item in items if item.id == item_id]
    if item_id is not None and not selected: return error('Позиция не найдена в этом заказе', 404)
    if items and (not selected or any(item.status=='cancelled' for item in selected)):
        return error('Отменённая позиция не может быть приготовлена или выдана',409)
    if any(item.course_held for item in selected):
        return error('Курс ожидает разрешения официанта. Приготовление и списание запрещены.',409)
    if not items:  # Existing legacy header-only orders retain their old workflow.
        if old != target and NEXT.get(old) != target: return error('Недопустимый переход статуса', 409)
        changed = old != target
        new = target
    else:
        if any(item.status != target and NEXT.get(item.status) != target for item in selected):
            return error('Недопустимый переход статуса позиции. Обновите экран.', 409)
        changed = False
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if target=='cooking':
            try:consume_before_start(order,selected,who,now)
            except StockError as exc:return error(str(exc),exc.status)
            except IntegrityError:return error('Складское списание не завершилось. Обновите экран и повторите.',409)
        elif any(item.recipe_state=='planned' for item in selected):
            return error('Не найдено складское списание для подготовленной позиции. Требуется сверка.',409)
        for item in selected:
            if item.status == target: continue
            item.status = target
            setattr(item, {'cooking':'started_at','ready':'ready_at','completed':'served_at'}[target], now)
            db.session.add(OrderItemEvent(order_item_id=item.id, actor_id=who.id, status=target, created_at=now))
            changed = True
        new = aggregate(items)
    if not changed:
        db.session.rollback()
        return jsonify(db.session.get(Order, order_id).to_dict(who.role in ('admin','manager','kitchen')))
    if new != old:
        order.status = new
        db.session.add(OrderEvent(order_id=order_id, actor_id=who.id, event_type='fulfillment', detail=new))
    try:db.session.commit()
    except IntegrityError:return error('Заказ или склад изменился. Приготовление не сохранено; обновите экран.',409)
    return jsonify(order.to_dict(who.role in ('admin','manager','kitchen')))


@bp.post('/api/order/<int:order_id>/items/<int:item_id>/status')
@staff_required('admin', 'manager', 'kitchen', 'waiter')
def item_status(order_id, item_id):
    return change_status(order_id, item_id)


@bp.get('/api/kds/orders/<int:order_id>/status')
@bp.get('/api/kds/orders/<int:order_id>/items/<int:item_id>/status')
@staff_required('admin', 'manager', 'kitchen', 'waiter')
def fulfillment_snapshot(order_id, item_id=None):
    """Read the exact operation target even after it leaves the active queue.

    No price, customer, payment or recipe information is returned. A line
    moved into a different order does not match the previous order's ID.
    No locks, events, revision increments or inventory writes on recovery.
    """
    if not valid_id(order_id) or (item_id is not None and not valid_id(item_id)):
        return error('Заказ или позиция не найдены',404)
    if item_id is not None:
        item=OrderItem.query.filter_by(id=item_id,order_id=order_id).first()
        if item is None:return error('Позиция не найдена в этом заказе',404)
        return jsonify(order_id=order_id,item_id=item_id,status=item.status)
    order=db.session.get(Order,order_id)
    if order is None:return error('Заказ не найден',404)
    return jsonify(order_id=order.id,item_id=None,status=order.fulfillment_status)


@bp.get('/api/kds/cancellations')
@staff_required(*KITCHEN)
def recent_cancellations():
    # Notices remain visible even after all items were canceled and the bill
    # closed. Kitchen only receives fulfillment information, never the totals.
    since=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(minutes=30)
    operations=BillOperation.query.filter(BillOperation.operation_type=='cancel',BillOperation.created_at>=since).order_by(BillOperation.id.desc()).limit(100).all()
    return jsonify(cancellations=[dict(id=op.id,created_at=op.created_at.replace(tzinfo=timezone.utc).isoformat(),
        reason=op.reason,**{key:op.detail.get(key) for key in ('name','quantity','station_id','station_name','order_number','table','room','previous_status','recipe_state','consumption_document_id')}) for op in operations])


def init_kds(app):
    app.register_blueprint(bp)
