"""Booking -> arrival -> real POS visit. No guest payment, contact or external messaging."""
import hashlib
import json
import re
import unicodedata
import uuid
from datetime import timedelta

from flask import Blueprint, current_app, jsonify, render_template, request
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from models import db, DiningTable, DiningVisit, StaffUser
from reservation_models import TableReservation, ReservationEvent
from personnel import boundary, date_arg, local_input, today, parse_local, ShiftError
from pos import POS_ROLES, active_visit, lock_room, lock_table, now_utc, valid_id, visit_event, iso_utc, json_body, error
from staff import current_staff, staff_required

bp = Blueprint('reservations', __name__)
PENDING = ('booked','arrived')
EARLY = timedelta(minutes=15)
PAGE_SIZE = 30


class BookingError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def hold_query():
    # A seated reservation still holds its original interval only while its
    # linked real visit is open on that table. Transfer or early close releases it.
    return TableReservation.query.filter(or_(TableReservation.status.in_(PENDING),
        and_(TableReservation.status == 'seated', TableReservation.visit.has(and_(
             DiningVisit.closed_at.is_(None), DiningVisit.table_id == TableReservation.table_id)))))


def overlapping(table_id, start, end, exclude=None):
    q = hold_query().filter(TableReservation.table_id == table_id,
                            TableReservation.starts_at < end, TableReservation.ends_at > start)
    if exclude is not None:
        q = q.filter(TableReservation.id != exclude)
    return q.first()


def protected_now(table_id, at=None, exclude=None, before_start=None):
    """Call after existing DiningTable write lock. No names or phone to POS checks."""
    at = at or now_utc()
    q = TableReservation.query.filter(TableReservation.table_id == table_id,
        TableReservation.status.in_(PENDING), TableReservation.starts_at <= at + EARLY,
        TableReservation.ends_at > at)
    if exclude is not None:
        q = q.filter(TableReservation.id != exclude)
    if before_start is not None:
        q = q.filter(TableReservation.starts_at < before_start)
    return q.order_by(TableReservation.starts_at, TableReservation.id).first()


def table_configuration_conflict(table, values):
    """Called under table lock by existing POS editor."""
    q = TableReservation.query.filter(TableReservation.table_id == table.id,
        TableReservation.status.in_(PENDING), TableReservation.ends_at > now_utc())
    if (not values['active'] or values['room_id'] != table.room_id or values['label'] != table.label) and q.first():
        return 'На стол есть действующие брони. Сначала перенесите или отмените бронирования.'
    active_seated=TableReservation.query.filter(TableReservation.status=='seated',
        TableReservation.visit.has(and_(DiningVisit.table_id==table.id,DiningVisit.closed_at.is_(None))),
        TableReservation.party_size>values['seats']).first()
    if active_seated or q.filter(TableReservation.party_size > values['seats']).first():
        return 'Новая вместимость меньше числа гостей в действующей брони.'
    return None


def transfer_capacity(visit_id, target):
    # If seating originated in a reservation, moving to a smaller table is not
    # permitted. Ordinary legacy visits continue to behave as before.
    reservation = TableReservation.query.filter_by(visit_id=visit_id).first()
    return not reservation or reservation.party_size <= target.seats


def hall_holds(table_ids):
    """Safe projection for open POS plan; no personal reservation fields."""
    if not table_ids:
        return {}
    at = now_utc()
    rows = (db.session.query(TableReservation.table_id, TableReservation.starts_at, TableReservation.ends_at,
            TableReservation.party_size, TableReservation.status).filter(TableReservation.table_id.in_(table_ids),
            TableReservation.status.in_(PENDING), TableReservation.ends_at > at,
            TableReservation.starts_at <= at + EARLY)
            .order_by(TableReservation.starts_at,TableReservation.table_id).all())
    result = {}
    for tid, start, end, guests, status in rows:
        result.setdefault(tid, dict(starts_at=iso_utc(start),ends_at=iso_utc(end),party_size=guests,status=status))
    return result


def cleaned(data, field, limit, required=False):
    value = data.get(field, '')
    if not isinstance(value, str):
        raise BookingError('Некорректное поле бронирования.')
    value = unicodedata.normalize('NFC',value).strip()
    if len(value)>limit or value and not value.isprintable() or required and not value:
        raise BookingError('Проверьте длину и формат полей бронирования.')
    return value or None


def period(data, *, validate_time=True, at=None):
    """The same venue-time and party validation for lookup and actual writes."""
    guests = data.get('party_size')
    if type(guests) is not int or not 1<=guests<=30:
        raise BookingError('Укажите количество гостей от 1 до 30.')
    try:
        start, end = parse_local(data.get('starts_at')), parse_local(data.get('ends_at'))
    except ShiftError as exc:
        raise BookingError(str(exc)) from None
    if end-start < timedelta(minutes=15) or end-start > timedelta(hours=8):
        raise BookingError('Бронь должна длиться от 15 минут до 8 часов.')
    at = at or now_utc()
    if validate_time and (end <= at or start < at-timedelta(minutes=15) or start > at+timedelta(days=180)):
        raise BookingError('Укажите время не более чем на 180 дней вперёд; прошлые брони создать нельзя.')
    return guests,start,end


def values(data, *, validate_time=True):
    tid = data.get('table_id')
    if not valid_id(tid):
        raise BookingError('Выберите стол.')
    guests,start,end = period(data,validate_time=validate_time)
    name = cleaned(data,'guest_name',80,True)
    phone = cleaned(data,'phone',32)
    if phone and (not re.fullmatch(r'[+0-9() .-]{5,32}',phone,flags=re.ASCII) or not 5<=sum(c.isdigit() for c in phone)<=20):
        raise BookingError('Укажите корректный телефон или оставьте поле пустым.')
    return dict(table_id=tid,party_size=guests,starts_at=start,ends_at=end,guest_name=name,phone=phone,note=cleaned(data,'note',240))


def ensure_slot(table, payload, exclude=None, *, allow_occupied=False):
    if not table or not table.active:
        raise BookingError('Стол отключён или не найден.',409)
    if table.seats < payload['party_size']:
        raise BookingError('Недостаточно мест за выбранным столом.',409)
    if overlapping(table.id,payload['starts_at'],payload['ends_at'],exclude):
        raise BookingError('Этот интервал уже занят другой бронью. Выберите время или стол.',409)
    if not allow_occupied and payload['starts_at']<=now_utc()+EARLY and active_visit(table.id):
        raise BookingError('Стол уже занят. Выберите другой стол или более позднее время.',409)


def audit(reservation, action):
    db.session.add(ReservationEvent(reservation_id=reservation.id,actor_id=current_staff().id,
        action=action,created_at=now_utc(),table_id=reservation.table_id,starts_at=reservation.starts_at,
        ends_at=reservation.ends_at,party_size=reservation.party_size))


def projection(r, *, occupied=False, earlier_hold=False, at=None):
    at = at or now_utc()
    visit = r.visit
    return dict(id=r.id,table_id=r.table_id,table=r.table.label,room=r.table.room.name,
        starts_at=local_input(r.starts_at),ends_at=local_input(r.ends_at),party_size=r.party_size,
        guest_name=r.guest_name,phone=r.phone,note=r.note,status='completed' if visit and visit.closed_at else r.status,
        revision=r.revision,visit_id=r.visit_id,occupied=occupied,earlier_hold=earlier_hold,
        can_seat=(r.status in PENDING and r.starts_at-EARLY<=at<r.ends_at and not occupied and not earlier_hold and r.table.active),
        can_no_show=(r.status=='booked' and at>=r.starts_at+EARLY))


def get_reservation(ident):
    if not valid_id(ident):
        raise BookingError('Бронь не найдена.',404)
    r=db.session.get(TableReservation,ident,populate_existing=True)
    if not r:
        raise BookingError('Бронь не найдена.',404)
    return r


def check_revision(r,data):
    revision=data.get('revision')
    if type(revision) is not int or not 0<=revision<=2147483647:
        raise BookingError('Требуется версия брони.')
    if revision!=r.revision:
        raise BookingError('Бронь изменилась. Обновите список.',409)


def commit_record(r):
    ident=r.id
    db.session.commit()
    return jsonify(reservation_id=ident)


@bp.get('/pos/reservations')
@staff_required(*POS_ROLES)
def page():
    return render_template('reservations.html',timezone=current_app.config['RESTAURANT_TIMEZONE'],day=today().isoformat())


@bp.get('/api/pos/reservations')
@staff_required(*POS_ROLES)
def list_reservations():
    try:
        day=date_arg('day',today())
        start,end=boundary(day),boundary(day+timedelta(days=1))
        page_num=request.args.get('page',1,type=int)
        if not 1<=page_num<=10000:
            raise BookingError('Некорректная страница.')
        state=request.args.get('state','all')
        if state not in ('all','pending','seated','cancelled','no_show','completed'):
            raise BookingError('Некорректный фильтр.')
    except (BookingError,ShiftError,OverflowError) as exc:
        return error(str(exc),400)
    query=TableReservation.query.filter(TableReservation.starts_at<end,TableReservation.ends_at>start)
    if state=='pending': query=query.filter(TableReservation.status.in_(PENDING))
    elif state=='completed': query=query.filter(TableReservation.status=='seated',TableReservation.visit.has(DiningVisit.closed_at.is_not(None)))
    elif state=='seated': query=query.filter(TableReservation.status=='seated',TableReservation.visit.has(DiningVisit.closed_at.is_(None)))
    elif state!='all': query=query.filter_by(status=state)
    table_filter=request.args.get('table_id')
    if table_filter:
        if not table_filter.isascii() or not table_filter.isdigit() or len(table_filter)>10 or not valid_id(int(table_filter)):
            return error('Некорректный стол.')
        query=query.filter_by(table_id=int(table_filter))
    rows=query.options(joinedload(TableReservation.table).joinedload(DiningTable.room),joinedload(TableReservation.visit)).order_by(
        TableReservation.starts_at,TableReservation.id).offset((page_num-1)*PAGE_SIZE).limit(PAGE_SIZE+1).all()
    all_tables=DiningTable.query.options(joinedload(DiningTable.room)).filter_by(active=True).order_by(DiningTable.room_id,DiningTable.label_key).limit(1001).all()
    occupied=set(db.session.scalars(db.select(DiningVisit.table_id).where(DiningVisit.closed_at.is_(None),
        DiningVisit.table_id.in_([r.table_id for r in rows]+[t.id for t in all_tables]))))
    at=now_utc()
    # Early seating must not displace a preceding still-protected reservation.
    # Mirror the final seat check so adjacent appointments do not display a
    # misleading enabled button. No guest identity is exposed by hall_holds.
    current_holds=hall_holds(list({r.table_id for r in rows}))
    return jsonify(day=day.isoformat(),local_now=local_input(at),timezone=current_app.config['RESTAURANT_TIMEZONE'],
        reservations=[projection(r,occupied=r.table_id in occupied,
            earlier_hold=(r.table_id in current_holds and current_holds[r.table_id]['starts_at']<iso_utc(r.starts_at)),
            at=at) for r in rows[:PAGE_SIZE]],
        page=page_num,more=len(rows)>PAGE_SIZE,table_limit=len(all_tables)>1000,
        tables=[dict(id=t.id,room=t.room.name,label=t.label,seats=t.seats,occupied=t.id in occupied) for t in all_tables[:1000]])



def query_int(name, minimum=1, maximum=2147483647):
    value=request.args.get(name,'')
    if not value.isascii() or not value.isdigit() or len(value)>10 or not minimum<=int(value)<=maximum:
        raise BookingError('Некорректные параметры подбора.')
    return int(value)


@bp.get('/api/pos/reservations/availability')
@staff_required(*POS_ROLES)
def availability():
    """Advisory bounded snapshot only; no lock, guest data, or table mutation.

    Reuse the exact half-open overlap and occupied-near-now rules of ensure_slot.
    Existing reservations may exclude only themselves, with their current revision.
    The actual write still takes stable table locks and repeats all checks.
    """
    try:
        at=now_utc()
        query=dict(starts_at=request.args.get('starts_at'),ends_at=request.args.get('ends_at'),
                   party_size=query_int('party_size',maximum=30))
        guests,start,end=period(query,validate_time=False,at=at)
        own=None
        if 'reservation_id' in request.args or 'revision' in request.args:
            own=get_reservation(query_int('reservation_id'))
            if own.status not in PENDING:
                raise BookingError('Бронь уже изменилась или закрыта.',409)
            check_revision(own,dict(revision=query_int('revision',minimum=0)))
        if not own or start!=own.starts_at:
            period(query,at=at)
        elif end<=at:
            raise BookingError('Бронь завершилась. Укажите новый интервал.',409)
        # Match the configured table limit of the booking page and never query
        # an unbounded IN list. Most restaurants have far fewer than 1000 tables.
        tables=(DiningTable.query.options(joinedload(DiningTable.room))
            .filter(DiningTable.active.is_(True),DiningTable.seats>=guests)
            .order_by(DiningTable.seats,DiningTable.room_id,DiningTable.label_key,DiningTable.id).limit(1001).all())
        truncated=len(tables)>1000;tables=tables[:1000]
        ids=[t.id for t in tables]
        conflicts=set()
        occupied=set()
        if ids:
            q=hold_query().with_entities(TableReservation.table_id).filter(
                TableReservation.table_id.in_(ids),TableReservation.starts_at<end,TableReservation.ends_at>start)
            if own:
                q=q.filter(TableReservation.id!=own.id)
            conflicts={row[0] for row in q.distinct().all()}
            occupied=set(db.session.scalars(db.select(DiningVisit.table_id).where(
                DiningVisit.table_id.in_(ids),DiningVisit.closed_at.is_(None))))
        rows=[]
        for t in tables:
            same_slot=bool(own and t.id==own.table_id and start==own.starts_at and end==own.ends_at)
            busy=t.id in occupied
            state=('reserved' if t.id in conflicts else
                   'occupied' if busy and start<=at+EARLY and not same_slot else
                   'occupied_future' if busy and start>at+EARLY else
                   'current_slot' if busy and same_slot else 'available')
            rows.append(dict(id=t.id,room=t.room.name,label=t.label,seats=t.seats,
                state=state,selectable=state not in ('reserved','occupied')))
        rows.sort(key=lambda t:(not t['selectable'],t['state']=='occupied_future',t['seats'],t['room'],t['label'],t['id']))
        return jsonify(tables=rows,more=truncated,checked_at=local_input(at),
                       available_count=sum(row['selectable'] for row in rows))
    except BookingError as exc:
        return error(str(exc),exc.status)

def create_replay(key,digest):
    previous=TableReservation.query.filter_by(request_key=key).one_or_none()
    if not previous:
        return None
    if previous.created_by_id!=current_staff().id or previous.request_digest!=digest:
        raise BookingError('Ключ уже использован для другой брони.',409)
    ident=previous.id
    db.session.rollback()
    return jsonify(reservation_id=ident,replayed=True)


@bp.post('/api/pos/reservations')
@staff_required(*POS_ROLES)
def create():
    try:
        raw=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if raw.version!=4: raise ValueError()
        key=str(raw)
    except (ValueError,AttributeError):
        return error('Требуется ключ бронирования UUID v4.')
    try:
        payload=values(json_body(),validate_time=False)
        digest=hashlib.sha256(json.dumps(payload,sort_keys=True,default=str,ensure_ascii=False).encode()).hexdigest()
        replay=create_replay(key,digest)
        if replay is not None:return replay
        table=lock_table(payload['table_id'],require_active=True)
        replay=create_replay(key,digest)
        if replay is not None:return replay
        # Revalidate date under lock. A retry of an already committed booking
        # remains idempotent even after its original interval has passed.
        values(json_body())
        ensure_slot(table,payload)
        r=TableReservation(**payload,created_at=now_utc(),created_by_id=current_staff().id,request_key=key,request_digest=digest)
        db.session.add(r);db.session.flush();audit(r,'created');ident=r.id;db.session.commit()
        return jsonify(reservation_id=ident),201
    except (BookingError,ValueError) as exc:return error(str(exc),getattr(exc,'status',400))
    except IntegrityError:
        db.session.rollback()
        try:
            replay=create_replay(key,digest)
            if replay is not None:return replay
        except BookingError as exc:return error(str(exc),exc.status)
        return error('Бронь изменилась. Обновите список.',409)


@bp.post('/api/pos/reservations/<int:ident>/edit')
@staff_required(*POS_ROLES)
def edit(ident):
    try:
        data=json_body(); payload=values(data,validate_time=False); r=get_reservation(ident); original=r.table_id
        # The same stable lock order as POS bill transfer. Refresh after acquiring
        # both locks because another editor may have moved this reservation.
        tables={tid:lock_table(tid) for tid in sorted({original,payload['table_id']})}
        r=get_reservation(ident)
        if r.table_id!=original or r.status not in PENDING:raise BookingError('Бронь уже изменилась или закрыта.',409)
        check_revision(r,data)
        if payload['starts_at'] != r.starts_at:
            values(data)
        elif payload['ends_at'] <= now_utc():
            raise BookingError('Бронь завершилась. Укажите новый интервал.',409)
        same_slot=(r.table_id==payload['table_id'] and r.starts_at==payload['starts_at'] and r.ends_at==payload['ends_at'])
        ensure_slot(tables[payload['table_id']],payload,ident,allow_occupied=same_slot)
        for field,value in payload.items():setattr(r,field,value)
        r.revision+=1;audit(r,'edited');return commit_record(r)
    except(ValueError,BookingError) as exc:return error(str(exc),getattr(exc,'status',400))
    except IntegrityError:return error('Бронь изменилась. Обновите список.',409)


@bp.post('/api/pos/reservations/<int:ident>/<action>')
@staff_required(*POS_ROLES)
def transition(ident,action):
    if action not in ('arrived','seat','cancelled','no_show'):
        return error('Неизвестное действие.',404)
    try:
        data=json_body();r=get_reservation(ident); original=r.table_id
        table=lock_table(original)
        r=get_reservation(ident)
        if r.table_id!=original:raise BookingError('Бронь перемещена. Обновите список.',409)
        if action=='seat' and r.status=='seated':
            # Idempotent only for its own existing open visit. Never attach a
            # reservation to an unrelated active bill or create another visit.
            if r.visit is None or r.visit.closed_at is not None:
                raise BookingError('Посещение по этой брони уже завершено.',409)
            result=dict(reservation_id=r.id,visit_id=r.visit_id,replayed=True);db.session.rollback();return jsonify(**result)
        check_revision(r,data)
        if r.status not in PENDING:
            raise BookingError('Бронь уже закрыта или гости посажены.',409)
        at=now_utc()
        if action=='arrived':
            if r.status!='booked' or not r.starts_at-EARLY<=at<r.ends_at:raise BookingError('Отметка прибытия недоступна вне интервала брони.',409)
            r.status='arrived'
        elif action=='no_show':
            if r.status!='booked' or at<r.starts_at+EARLY:raise BookingError('Неявку можно отметить через 15 минут после начала, если гость не прибыл.',409)
            r.status='no_show'
        elif action=='cancelled':
            r.status='cancelled'
        else:
            if not r.starts_at-EARLY<=at<r.ends_at:
                raise BookingError('Посадка доступна с 15 минут до начала и до конца брони.',409)
            if not table or not table.active or table.seats<r.party_size:
                raise BookingError('Стол отключён или недостаточно мест.',409)
            room=lock_room(table.room_id)
            if not room or active_visit(table.id):
                raise BookingError('На столе ещё открыт счёт. Дождитесь освобождения или перенесите бронь.',409)
            if protected_now(table.id,at,exclude=r.id,before_start=r.starts_at):
                raise BookingError('Другая бронь стола ещё действует. Проверьте расписание.',409)
            v=DiningVisit(table_id=table.id,table_label=table.label,room_name=room.name,opened_by_id=current_staff().id)
            db.session.add(v);db.session.flush();visit_event(v,'opened');r.visit_id=v.id;r.status='seated'
        r.revision+=1;audit(r,'seated' if action=='seat' else action)
        ident,vid=r.id,r.visit_id;db.session.commit()
        return jsonify(reservation_id=ident,visit_id=vid)
    except (ValueError,BookingError) as exc:return error(str(exc),getattr(exc,'status',400))
    except IntegrityError:return error('Стол или бронь изменились. Обновите список.',409)


@bp.get('/api/pos/reservations/<int:ident>/history')
@staff_required(*POS_ROLES)
def history(ident):
    try:
        get_reservation(ident)
    except BookingError as exc:
        return error(str(exc),exc.status)
    rows=(db.session.query(ReservationEvent,StaffUser.username).join(StaffUser,StaffUser.id==ReservationEvent.actor_id)
        .filter(ReservationEvent.reservation_id==ident).order_by(ReservationEvent.id.desc()).limit(101).all())
    return jsonify(events=[dict(action=event.action,actor=actor,at=local_input(event.created_at),
        table_id=event.table_id,party_size=event.party_size,starts_at=local_input(event.starts_at),ends_at=local_input(event.ends_at))
        for event,actor in rows[:100]],more=len(rows)>100)


def init_reservations(app):
    app.register_blueprint(bp)
