"""Dining-room, open-account and ephemeral QR visit boundary.

This is the single-location POS foundation. A signed guest session is a grant for
one open visit, not an entitlement to read its bill or other guests' orders.
"""
import base64
import hashlib
import hmac
import io
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import qrcode
from flask import Blueprint, current_app, jsonify, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError

from models import db, DiningRoom, DiningTable, DiningVisit, HelpRequest, Order, VisitEvent, BillOperation
from staff import current_staff, guest_scope, staff_required

bp = Blueprint('pos', __name__)
POS_ROLES = ('admin','manager','cashier','waiter')
CONFIGURE_ROLES = ('admin','manager')
QR_TTL_HOURS = 8
MAX_ID = 2147483647


def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value is not None else None


def valid_id(value):
    return type(value) is int and 1 <= value <= MAX_ID


def error(message, status=400):
    db.session.rollback()
    return jsonify(error=message), status


def json_body():
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict):
        raise ValueError('Ожидается JSON-объект')
    return data


def text_value(data, key, limit):
    value = data.get(key)
    if not isinstance(value, str): raise ValueError('Заполните название')
    value = unicodedata.normalize('NFC',value).strip()
    if not 1<=len(value)<=limit or not value.isprintable(): raise ValueError(f'Название: от 1 до {limit} символов')
    normalized = unicodedata.normalize('NFKC',value).casefold()
    if not normalized or len(normalized)>limit*2: raise ValueError('Слишком длинное название')
    return value, normalized


def room_values(data):
    return text_value(data,'name',80)


def table_values(data):
    label,key=text_value(data,'label',20)
    rid,seats,x,y,active=(data.get(k) for k in ('room_id','seats','x','y','active'))
    if not valid_id(rid) or db.session.get(DiningRoom,rid) is None: raise ValueError('Зал не найден')
    if type(seats) is not int or not 1<=seats<=30: raise ValueError('Количество мест от 1 до 30')
    if type(x) is not int or type(y) is not int or not 1<=x<=12 or not 1<=y<=12: raise ValueError('Координаты от 1 до 12')
    if type(active) is not bool: raise ValueError('Некорректный статус стола')
    return dict(room_id=rid,label=label,label_key=key,seats=seats,x=x,y=y,active=active)



def lock_room(room_id):
    if not valid_id(room_id): return None
    # A no-op write locks the room while opening a visit or renaming it.
    changed=db.session.query(DiningRoom).filter(DiningRoom.id==room_id).update({DiningRoom.name_key:DiningRoom.name_key},synchronize_session=False)
    if changed!=1:return None
    return db.session.get(DiningRoom,room_id,populate_existing=True)


def lock_table(table_id, require_active=False):
    if not valid_id(table_id): return None
    q = db.session.query(DiningTable).filter(DiningTable.id==table_id)
    if require_active: q=q.filter(DiningTable.active.is_(True))
    changed=q.update({DiningTable.revision:DiningTable.revision+1},synchronize_session=False)
    if changed!=1: return None
    return db.session.get(DiningTable,table_id,populate_existing=True)


def lock_open_visit(visit_id):
    """An actual conditional write locks the same row on SQLite and PostgreSQL.

    Orders, QR rotation, guest help and closing a bill all use it. A read-only
    SELECT FOR UPDATE is not sufficient with SQLite's deferred transactions.
    Caller must commit or roll back before replying.
    """
    if not valid_id(visit_id): return None
    changed=db.session.query(DiningVisit).filter(DiningVisit.id==visit_id,DiningVisit.closed_at.is_(None)).update(
        {DiningVisit.revision:DiningVisit.revision+1},synchronize_session=False)
    if changed!=1: return None
    return db.session.get(DiningVisit,visit_id,populate_existing=True)


def active_visit(table_id):
    return DiningVisit.query.filter_by(table_id=table_id,closed_at=None).one_or_none()


def orders_for(visit_id):
    return Order.query.filter_by(visit_id=visit_id).order_by(Order.created_at,Order.id).all()


def visit_summary(visit, orders=None, payment_rows=None):
    if orders is None: orders=orders_for(visit.id)
    if payment_rows is None:
        from payments import order_payment_projections
        payment_rows=order_payment_projections(orders)
    total=sum(o.total_price for o in orders)
    recorded=sum(payment_rows[o.id]['recorded_gross'] or 0 for o in orders)
    refunded=sum(payment_rows[o.id]['refunded_total'] for o in orders)
    review=sum(1 for o in orders if payment_rows[o.id]['payment_reconciliation']=='requires_review')
    all_served=all(o.fulfillment_status in ('completed','cancelled') for o in orders)
    accounted=all(payment_rows[o.id]['payment_reconciliation'] in ('recorded','historical_unallocated')
        or o.total_price==0 and payment_rows[o.id]['payment_reconciliation']=='unpaid' for o in orders)
    # A recorded refund reduces received money but does not reopen the bill
    # or ask the guest to pay again. An inconsistent ledger requires review,
    # never silent closure.
    return dict(id=visit.id,table_id=visit.table_id,table_label=visit.table_label,room_name=visit.room_name,
                opened_at=iso_utc(visit.opened_at),closed_at=iso_utc(visit.closed_at),
                order_count=len(orders),total=total,recorded_paid=recorded,balance=max(0,total-recorded),
                refunded_total=refunded,net_recorded=None if review else recorded-refunded,reconciliation_count=review,
                all_served=all_served,can_close=visit.closed_at is None and all_served and accounted,
                qr_expires_at=iso_utc(visit.guest_token_expires_at))


def visit_event(visit, event):
    db.session.add(VisitEvent(visit_id=visit.id,actor_id=current_staff().id,event_type=event))


def guest_visit(lock=False):
    vid=session.get('table_visit_id'); digest=session.get('table_grant_hash')
    if not valid_id(vid) or not isinstance(digest,str): return None
    v=lock_open_visit(vid) if lock else db.session.get(DiningVisit,vid)
    if not v or v.closed_at is not None or not v.table.active or not v.guest_token_hash or not v.guest_token_expires_at:
        return None
    if v.guest_token_expires_at<=now_utc() or not hmac.compare_digest(v.guest_token_hash,digest): return None
    return v


def guest_table_context():
    v = guest_visit()
    return {'visit_id':v.id,'table_label':v.table_label,'room_name':v.room_name} if v else None


def guest_order_context():
    """Return (visit, error). Do not silently downgrade an invalid/stale QR grant.

    A visit ID header is a context assertion, never authority: it prevents an old
    browser tab submitting to a newly joined table using the shared session.
    """
    header=request.headers.get('X-Visit-ID')
    v=guest_visit(lock=True)
    if v:
        if header!=str(v.id): return None,('Стол изменился. Обновите меню и проверьте QR.',409)
        return v,None
    if session.get('table_visit_id') is not None or header:
        return None,('Сессия стола завершена или QR заменён. Отсканируйте актуальный код.',403)
    if current_app.config.get('ALLOW_UNASSIGNED_GUEST_ORDERS'):
        return None,None
    return None,('Отсканируйте QR-код открытого столика или обратитесь к официанту.',403)


@bp.get('/pos')
@staff_required(*POS_ROLES)
def pos_page():
    return render_template('pos.html',staff_role=current_staff().role,kiosk=session.get('kiosk_pos_mode') is True)


@bp.get('/api/pos/hall')
@staff_required(*POS_ROLES)
def hall():
    rooms=DiningRoom.query.order_by(DiningRoom.name_key).all()
    tables=DiningTable.query.order_by(DiningTable.room_id,DiningTable.y,DiningTable.x,DiningTable.label_key).all()
    visits=DiningVisit.query.filter(DiningVisit.closed_at.is_(None)).all()
    by_table={v.table_id:v for v in visits}
    by_visit={v.id:[] for v in visits}
    help_counts={v.id:0 for v in visits}
    if by_visit:
        for order in Order.query.filter(Order.visit_id.in_(by_visit)).all(): by_visit[order.visit_id].append(order)
        for help_req in HelpRequest.query.filter(HelpRequest.visit_id.in_(by_visit),HelpRequest.resolved.is_(False)).all():
            help_counts[help_req.visit_id]+=1
    from payments import order_payment_projections
    payment_rows=order_payment_projections(o for group in by_visit.values() for o in group)
    from reservations import hall_holds
    reservations=hall_holds([t.id for t in tables])
    by_room={r.id:[] for r in rooms}
    for t in tables:
        visit=by_table.get(t.id)
        by_room[t.room_id].append(dict(id=t.id,room_id=t.room_id,label=t.label,seats=t.seats,x=t.x,y=t.y,
                                     active=t.active,reservation=reservations.get(t.id),visit={**visit_summary(visit,by_visit[visit.id],payment_rows),'help_count':help_counts[visit.id]} if visit else None))
    return jsonify(rooms=[dict(id=r.id,name=r.name,tables=by_room[r.id]) for r in rooms])


@bp.post('/api/pos/rooms')
@staff_required(*CONFIGURE_ROLES)
def create_room():
    try:
        name,key=room_values(json_body()); room=DiningRoom(name=name,name_key=key);db.session.add(room);db.session.commit()
    except ValueError as exc: return error(str(exc))
    except IntegrityError: return error('Зал с таким названием уже существует',409)
    return jsonify(id=room.id,name=room.name),201


@bp.post('/api/pos/rooms/<int:room_id>')
@staff_required(*CONFIGURE_ROLES)
def edit_room(room_id):
    if not valid_id(room_id): return error('Зал не найден',404)
    room=lock_room(room_id)
    if room is None:return error('Зал не найден',404)
    try:
        name,key=room_values(json_body())
        # Snapshot names on already-open visits are immutable. Renaming a room
        # while it is occupied would confuse staff at the physical tables.
        if name!=room.name and DiningVisit.query.join(DiningTable).filter(DiningTable.room_id==room_id,DiningVisit.closed_at.is_(None)).first():
            return error('Нельзя переименовать зал с открытыми счетами',409)
        room.name=name;room.name_key=key;db.session.commit()
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Зал с таким названием уже существует',409)
    return jsonify(id=room.id,name=room.name)


@bp.post('/api/pos/tables')
@staff_required(*CONFIGURE_ROLES)
def create_table():
    try:
        table=DiningTable(**table_values(json_body()));db.session.add(table);db.session.commit()
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Название или место уже занято в этом зале',409)
    return jsonify(id=table.id),201


@bp.post('/api/pos/tables/<int:table_id>')
@staff_required(*CONFIGURE_ROLES)
def edit_table(table_id):
    table=lock_table(table_id)
    if not table:return error('Стол не найден',404)
    try:
        values=table_values(json_body())
        if active_visit(table.id) and (not values['active'] or values['room_id']!=table.room_id or values['label']!=table.label):
            return error('Сначала закройте счёт перед отключением, переносом или переименованием стола',409)
        from reservations import table_configuration_conflict
        conflict=table_configuration_conflict(table,values)
        if conflict:return error(conflict,409)
        for key,value in values.items():setattr(table,key,value)
        db.session.commit()
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Название или место уже занято в этом зале',409)
    return jsonify(id=table.id)


@bp.post('/api/pos/tables/<int:table_id>/open')
@staff_required(*POS_ROLES)
def open_visit(table_id):
    table=lock_table(table_id,require_active=True)
    if not table:return error('Стол отключён или не найден',409)
    room=lock_room(table.room_id)
    if not room:return error('Зал не найден',409)
    existing=active_visit(table.id)
    if existing:
        ident=existing.id;db.session.rollback();return jsonify(visit_id=ident)
    from reservations import protected_now
    if protected_now(table.id):return error('Стол забронирован. Выполните посадку через раздел бронирований.',409)
    try:
        visit=DiningVisit(table_id=table.id,table_label=table.label,room_name=room.name,opened_by_id=current_staff().id)
        db.session.add(visit);db.session.flush();visit_event(visit,'opened');db.session.commit()
    except IntegrityError:
        db.session.rollback()
        found=active_visit(table_id)
        if found:return jsonify(visit_id=found.id)
        return error('Стол уже изменён. Обновите зал.',409)
    return jsonify(visit_id=visit.id),201


@bp.get('/api/pos/visits/<int:visit_id>')
@staff_required(*POS_ROLES)
def visit_detail(visit_id):
    if not valid_id(visit_id):return error('Счёт не найден',404)
    visit=db.session.get(DiningVisit,visit_id)
    if not visit:return error('Счёт не найден',404)
    orders=orders_for(visit.id)
    pending=HelpRequest.query.filter_by(visit_id=visit.id,resolved=False).order_by(HelpRequest.created_at).all()
    from payments import order_payment_projections
    payment_rows=order_payment_projections(orders)
    view_rows=payment_rows
    if current_staff().role=='waiter':
        permitted=('payment_reconciliation','refunded_total','net_recorded','recorded_gross')
        view_rows={ident:{k:row[k] for k in permitted} for ident,row in payment_rows.items()}
    from courses import course_controls
    controls=course_controls(orders) if visit.closed_at is None else {}
    return jsonify(visit={**visit_summary(visit,orders,payment_rows),'help_count':len(pending)},orders=[{**o.to_dict(current_staff().role in ('admin','manager')),**view_rows[o.id],**controls.get(o.id,{})} for o in orders],
                   help_requests=[{'id':r.id,'created_at':iso_utc(r.created_at)} for r in pending],
                   operations=[op.to_dict() for op in BillOperation.query.filter_by(visit_id=visit_id).order_by(BillOperation.id.desc())])


def public_origin():
    raw=current_app.config.get('PUBLIC_BASE_URL') or request.host_url
    try:
        u=urlsplit(raw)
        _=u.port  # reject malformed explicit ports
    except ValueError: raise ValueError('Некорректный публичный адрес ресторана')
    if u.scheme not in ('http','https') or any(ch.isspace() for ch in u.netloc) or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'):
        raise ValueError('PUBLIC_BASE_URL должен быть HTTP(S)-адресом без пути')
    if current_app.config.get('SESSION_COOKIE_SECURE') and u.scheme!='https':
        raise ValueError('Настройте PUBLIC_BASE_URL с HTTPS для гостевого QR')
    return f'{u.scheme}://{u.netloc}'


@bp.post('/api/pos/visits/<int:visit_id>/qr')
@staff_required(*POS_ROLES)
def issue_qr(visit_id):
    v=lock_open_visit(visit_id)
    if not v:return error('Открытый счёт не найден',409)
    try: origin=public_origin()
    except ValueError as exc:return error(str(exc))
    token=secrets.token_urlsafe(32)
    digest=hashlib.sha256(token.encode()).hexdigest()
    expires=now_utc()+timedelta(hours=QR_TTL_HOURS)
    # Fragment is never sent as part of the HTTP URL; the join page removes it
    # immediately, and exchanges it for a scoped signed session via JSON + CSRF.
    url=origin+url_for('pos.table_join_page')+'#'+token
    buf=io.BytesIO();qrcode.make(url).save(buf,format='PNG')
    image='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode('ascii')
    v.guest_token_hash=digest;v.guest_token_expires_at=expires
    visit_event(v,'qr_issued');db.session.commit()
    return jsonify(url=url,qr_image=image,expires_at=iso_utc(expires))


@bp.get('/table/join')
def table_join_page():
    return render_template('table_join.html')


@bp.post('/api/table/join')
def join_table():
    from security import public_allowed,guest_cookie_scope
    allowed,retry=public_allowed('table-join',1500,120,30,guest_cookie_scope())
    if not allowed:return jsonify(error='Слишком много запросов. Попробуйте позже.'),429,{'Retry-After':str(retry)}
    try: data=json_body();token=data.get('token')
    except ValueError as exc:return error(str(exc))
    expected=data.get('expected_visit_id')
    if expected is not None and not valid_id(expected):return error('Некорректный счёт для восстановления')
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        return error('QR недействителен или устарел. Обратитесь к официанту.',403)
    digest=hashlib.sha256(token.encode()).hexdigest()
    v=DiningVisit.query.filter_by(guest_token_hash=digest,closed_at=None).one_or_none()
    if not v or not v.table.active or not v.guest_token_expires_at or v.guest_token_expires_at<=now_utc():
        return error('QR недействителен или устарел. Обратитесь к официанту.',403)
    if expected is not None and v.id!=expected:
        return error('Ожидается QR прежнего счёта. Сначала подтвердите его заказ.',409)
    # A new visit starts a new guest idempotency scope. Scanning the same visit
    # again preserves the scope so a previously committed request can replay.
    if session.get('table_visit_id')!=v.id:session.pop('guest_scope',None)
    session['table_visit_id']=v.id;session['table_grant_hash']=digest;guest_scope()
    return jsonify(status='ok',visit_id=v.id)


@bp.post('/api/kiosk/guest/disconnect')
def disconnect_kiosk_guest():
    # Local terminal detach only: do not close the visit or revoke QR grants
    # belonging to other guests. The usual CSRF and same-origin guards apply.
    for key in ('table_visit_id','table_grant_hash','guest_scope'):
        session.pop(key,None)
    return jsonify(status='ok')


@bp.post('/api/pos/visits/<int:visit_id>/orders')
@staff_required(*POS_ROLES)
def staff_place_order(visit_id):
    actor=current_staff().id
    scope=hashlib.sha256(f'staff:{actor}'.encode()).hexdigest()
    # Common transactional checkout acquires the visit write lock and rechecks
    # it on retries. Staff cannot bypass opening an account.
    return current_app.extensions['resto_place_order'](scope=scope,visit_id=visit_id,actor_id=actor,source='staff')


@bp.post('/api/pos/visits/<int:visit_id>/close')
@staff_required(*POS_ROLES)
def close_visit(visit_id):
    v=lock_open_visit(visit_id)
    if not v:
        if valid_id(visit_id):
            old=db.session.get(DiningVisit,visit_id)
            if old and old.closed_at is not None:db.session.rollback();return jsonify(status='ok')
        return error('Открытый счёт не найден',409)
    summary=visit_summary(v)
    if not summary['all_served']:return error('Сначала выдайте все заказы',409)
    if not summary['can_close']:return error('Счёт не оплачен или требует сверки',409)
    v.closed_at=now_utc();v.closed_by_id=current_staff().id
    v.guest_token_hash=None;v.guest_token_expires_at=None
    HelpRequest.query.filter_by(visit_id=v.id,resolved=False).update({'resolved':True},synchronize_session=False)
    visit_event(v,'closed');db.session.commit()
    return jsonify(status='ok')


def init_pos(app, place_order):
    app.extensions['resto_place_order']=place_order
    app.register_blueprint(bp)
