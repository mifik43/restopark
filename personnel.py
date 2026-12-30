"""Role-scoped schedule, actual attendance and bounded management reports."""
import csv
import hashlib
import io
import json
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import Blueprint, current_app, jsonify, render_template, request, Response
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError
from models import db, StaffUser, OrderItemEvent
from staff import ROLES, current_staff, staff_required
from pos import now_utc, iso_utc, valid_id, error, json_body, text_value
from personnel_models import PersonnelShift, PersonnelOperation
from stock import safe_text

bp = Blueprint('personnel', __name__)
MANAGEMENT = ('admin','manager')
MAX_SHIFTS = 5000
MAX_EMPLOYEES = 1000


class ShiftError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def zone():
    return ZoneInfo(current_app.config['RESTAURANT_TIMEZONE'])


def local(value):
    return value.replace(tzinfo=timezone.utc).astimezone(zone()) if value is not None else None


def local_display(value):
    return local(value).strftime('%d.%m.%Y %H:%M %Z') if value is not None else None


def local_input(value):
    return local(value).strftime('%Y-%m-%dT%H:%M') if value is not None else ''


def parse_local(value):
    # Reject gaps and ambiguous repeated wall times rather than guessing an offset.
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}', value, flags=re.ASCII):
        raise ShiftError('Укажите местные дату и время: YYYY-MM-DDTHH:MM')
    try:
        dt=datetime.strptime(value, '%Y-%m-%dT%H:%M')
        if not 2000 <= dt.year <= 2100: raise ValueError()
        candidates=set()
        for fold in (0,1):
            instant=dt.replace(tzinfo=zone(),fold=fold).astimezone(timezone.utc)
            if instant.astimezone(zone()).replace(tzinfo=None)==dt:
                candidates.add(instant.replace(tzinfo=None))
        if len(candidates)!=1:
            raise ShiftError('В этот момент местное время неоднозначно или отсутствует. Выберите другое время.')
        return candidates.pop()
    except ShiftError:
        raise
    except (ValueError, OverflowError):
        raise ShiftError('Некорректная дата или время')


def boundary(day):
    # In zones changing at midnight, earliest representable instant on the
    # calendar day gives an unambiguous half-open UTC reporting window.
    naive=datetime.combine(day,time.min)
    return naive.replace(tzinfo=zone(),fold=0).astimezone(timezone.utc).replace(tzinfo=None)


def today():
    return local(now_utc()).date()


def date_arg(name, default):
    raw=request.args.get(name)
    if raw is None: return default
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw,flags=re.ASCII): raise ShiftError('Некорректная дата периода')
    try:
        value=date.fromisoformat(raw)
        if not 2000<=value.year<=2100: raise ValueError()
        return value
    except ValueError: raise ShiftError('Некорректная дата периода')


def report_parameters():
    first=today()-timedelta(days=today().weekday())
    start=date_arg('start',first)
    end=date_arg('end',start+timedelta(days=6))
    if end<start or (end-start).days>=31: raise ShiftError('Период от 1 до 31 календарного дня')
    who=current_staff()
    raw=request.args.get('employee_id','')
    if who.role not in MANAGEMENT:
        if raw and raw!=str(who.id): raise ShiftError('Недостаточно прав',403)
        employee=who.id
    else:
        if raw:
            if not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw)):
                raise ShiftError('Некорректный сотрудник')
            employee=int(raw)
            if not db.session.get(StaffUser,employee): raise ShiftError('Сотрудник не найден',404)
        else: employee=None
    return start,end,employee


def minutes(start,end):
    return int((end-start).total_seconds() // 60) if start is not None and end is not None else None


def state(shift, now):
    if shift.cancelled_at: return 'cancelled'
    if shift.actual_end: return 'completed'
    if shift.actual_start: return 'working'
    if shift.planned_end<=now: return 'missed'
    return 'scheduled'


def serialize(shift, now=None):
    if now is None: now=now_utc()
    planned=minutes(shift.planned_start,shift.planned_end)
    actual=minutes(shift.actual_start,shift.actual_end)
    return dict(id=shift.id,employee_id=shift.employee_id,employee_name=shift.employee_name,
        employee_role=shift.employee_role,planned_start=iso_utc(shift.planned_start),planned_end=iso_utc(shift.planned_end),
        planned_start_local=local_input(shift.planned_start),planned_end_local=local_input(shift.planned_end),
        planned_start_display=local_display(shift.planned_start),planned_end_display=local_display(shift.planned_end),
        actual_start=iso_utc(shift.actual_start),actual_end=iso_utc(shift.actual_end),
        actual_start_display=local_display(shift.actual_start),actual_end_display=local_display(shift.actual_end),
        cancelled_at=iso_utc(shift.cancelled_at),end_source=shift.end_source,status=state(shift,now),
        revision=shift.revision,planned_minutes=planned,actual_minutes=actual,
        difference_minutes=actual-planned if actual is not None else None,
        can_clock_in=not shift.cancelled_at and not shift.actual_start and
            shift.planned_start-timedelta(hours=1)<=now<shift.planned_end)


def snapshot(shift):
    return {k:v for k,v in serialize(shift).items() if k in (
        'id','employee_id','employee_name','employee_role','planned_start','planned_end','actual_start','actual_end','cancelled_at','end_source','revision')}


def report(start,end,employee_id,with_workload):
    now=now_utc()
    lower=boundary(start)
    upper=boundary(end+timedelta(days=1))
    q=PersonnelShift.query.filter(PersonnelShift.planned_start>=lower,PersonnelShift.planned_start<upper)
    if employee_id is not None: q=q.filter_by(employee_id=employee_id)
    shifts=q.order_by(PersonnelShift.planned_start,PersonnelShift.id).limit(MAX_SHIFTS+1).all()
    if len(shifts)>MAX_SHIFTS: raise ShiftError('Слишком много смен. Сократите период или выберите сотрудника.',422)
    # Whole shifts belong to the day of scheduled start. A live, unresolved
    # shift stays accessible separately even outside the selected period.
    result=[serialize(s,now) for s in shifts]
    totals=defaultdict(lambda:dict(planned_minutes=0,actual_minutes=0,completed_planned_minutes=0,
        completed_count=0,working_count=0,missed_count=0,scheduled_count=0,cancelled_count=0,
        activity_cooking=0,activity_ready=0,activity_completed=0))
    labels={}
    for s in result:
        t=totals[s['employee_id']]
        labels[s['employee_id']]=s['employee_name']
        status=s['status']
        t[status+'_count']+=1
        if status!='cancelled': t['planned_minutes']+=s['planned_minutes']
        if status=='completed':
            t['actual_minutes']+=s['actual_minutes']
            t['completed_planned_minutes']+=s['planned_minutes']
    if with_workload:
        events=db.session.query(OrderItemEvent.actor_id,StaffUser.username,OrderItemEvent.status,func.count(OrderItemEvent.id)).join(
            StaffUser,StaffUser.id==OrderItemEvent.actor_id).filter(OrderItemEvent.created_at>=lower,OrderItemEvent.created_at<upper,
            OrderItemEvent.status.in_(('cooking','ready','completed')))
        if employee_id is not None: events=events.filter(OrderItemEvent.actor_id==employee_id)
        event_rows=events.group_by(OrderItemEvent.actor_id,StaffUser.username,OrderItemEvent.status).limit(MAX_EMPLOYEES*3+1).all()
        if len(event_rows)>MAX_EMPLOYEES*3: raise ShiftError('Слишком много сотрудников. Выберите сотрудника.',422)
        for aid,name,status,count in event_rows:
            labels.setdefault(aid,name)
            totals[aid]['activity_'+status]=int(count)
    summary=[]
    for aid,t in sorted(totals.items(),key=lambda entry: (labels[entry[0]].casefold(),entry[0])):
        t['difference_minutes']=t['actual_minutes']-t['completed_planned_minutes'] if t['completed_count'] else None
        # Zero completed shifts is unknown actual duration, not a worked zero.
        if not t['completed_count']: t['actual_minutes']=None
        summary.append(dict(employee_id=aid,employee_name=labels[aid],**t))
    return dict(start=start.isoformat(),end=end.isoformat(),timezone=current_app.config['RESTAURANT_TIMEZONE'],
                shifts=result,summary=summary)


def open_shift(employee_id):
    return PersonnelShift.query.filter_by(employee_id=employee_id,actual_end=None).filter(
        PersonnelShift.actual_start.is_not(None)).one_or_none()


def other_open(employee_id, included, actor_id):
    q=PersonnelShift.query.filter(PersonnelShift.actual_start.is_not(None),PersonnelShift.actual_end.is_(None),
        PersonnelShift.employee_id!=actor_id)
    if employee_id is not None:q=q.filter_by(employee_id=employee_id)
    rows=q.order_by(PersonnelShift.actual_start,PersonnelShift.id).limit(MAX_EMPLOYEES+1).all()
    if len(rows)>MAX_EMPLOYEES:raise ShiftError('Слишком много открытых смен. Выберите сотрудника.',422)
    return [serialize(s) for s in rows if s.id not in included]


def own_open():
    shift=open_shift(current_staff().id)
    return serialize(shift) if shift else None


def roster():
    employees=StaffUser.query.order_by(StaffUser.username,StaffUser.id).limit(MAX_EMPLOYEES+1).all()
    if len(employees)>MAX_EMPLOYEES: raise ShiftError('Слишком много сотрудников для списка. Обратитесь к администратору.',422)
    return [dict(id=u.id,username=u.username,role=u.role,active=u.is_active) for u in employees]


@bp.get('/personnel')
@staff_required(*ROLES)
def page():
    try:
        who=current_staff()
        management=who.role in MANAGEMENT
        start,end,employee=report_parameters()
        data=report(start,end,employee,management)
        return render_template('personnel.html',data=data,employees=roster() if management else [],
            management=management,actor_id=who.id,employee=employee,
            open_own=own_open(),local_today=today().isoformat(),
            other_open_shifts=other_open(employee,{s['id'] for s in data['shifts']},who.id) if management else [])
    except ShiftError as exc:
        return render_template('personnel.html',error=str(exc),management=False,actor_id=current_staff().id),exc.status


@bp.get('/api/personnel/schedule')
@staff_required(*ROLES)
def schedule_api():
    try:
        who=current_staff()
        start,end,employee=report_parameters()
        result=report(start,end,employee,who.role in MANAGEMENT)
        result['open_own']=own_open()
        if who.role in MANAGEMENT:
            result['other_open_shifts']=other_open(employee,{s['id'] for s in result['shifts']},who.id)
        return jsonify(result)
    except ShiftError as exc: return error(str(exc),exc.status)


@bp.get('/api/personnel/report.csv')
@staff_required(*MANAGEMENT)
def export_report():
    try:
        data=report(*report_parameters(),True)
        out=io.StringIO()
        writer=csv.writer(out)
        writer.writerow(['Часовой пояс',data['timezone'],'Период начала смен',data['start'],data['end']])
        writer.writerow(['Сотрудник','План, мин (все неотменённые)','Факт, мин (закрытые)','План закрытых, мин','Отклонение, мин','Закрытые','Открытые','Без отметки','Запланированные','Отменённые','События: начало приготовления','События: готовность','События: выдача'])
        for row in data['summary']:
            writer.writerow([safe_text(row[k]) for k in ('employee_name','planned_minutes','actual_minutes','completed_planned_minutes','difference_minutes',
                'completed_count','working_count','missed_count','scheduled_count','cancelled_count','activity_cooking','activity_ready','activity_completed')])
        return Response(out.getvalue().encode('utf-8-sig'),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=personnel.csv'})
    except ShiftError as exc:return error(str(exc),exc.status)


@bp.get('/api/personnel/shifts/<int:ident>/audit')
@staff_required(*ROLES)
def audit(ident):
    who=current_staff()
    shift=db.session.get(PersonnelShift,ident) if valid_id(ident) else None
    if not shift or (who.role not in MANAGEMENT and shift.employee_id!=who.id):return error('Смена не найдена',404)
    raw=request.args.get('before_id','')
    if raw and (not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw))):
        return error('Некорректный фильтр')
    q=PersonnelOperation.query.filter_by(shift_id=ident)
    if raw:q=q.filter(PersonnelOperation.id<int(raw))
    rows=q.order_by(PersonnelOperation.id.desc()).limit(101).all()
    return jsonify(operations=[dict(id=o.id,actor=o.actor_name,action=o.operation_type,reason=o.reason,detail=o.detail,created_at=iso_utc(o.created_at)) for o in rows[:100]],
                   next_before_id=rows[99].id if len(rows)>100 else None)


def request_key():
    raw=request.headers.get('Idempotency-Key','')
    try: value=uuid.UUID(raw)
    except (ValueError,AttributeError): raise ShiftError('Требуется UUID операции')
    if value.version!=4: raise ShiftError('Требуется UUID v4 операции')
    return str(value)


def lock_employee(ident):
    # Serialize every schedule and attendance mutation for one employee, on
    # both SQLite and PostgreSQL. Never reassign shifts to another employee.
    changed=StaffUser.query.filter_by(id=ident).update({StaffUser.session_version:StaffUser.session_version},synchronize_session=False)
    if changed!=1: raise ShiftError('Сотрудник не найден',404)
    return db.session.get(StaffUser,ident,populate_existing=True)


def schedule_values(data):
    start=parse_local(data.get('planned_start'));end=parse_local(data.get('planned_end'))
    duration=end-start
    if not timedelta(minutes=15)<=duration<=timedelta(hours=24):
        raise ShiftError('Продолжительность смены от 15 минут до 24 часов')
    return start,end


def check_overlap(employee,start,end,exclude=None):
    q=PersonnelShift.query.filter(PersonnelShift.employee_id==employee,PersonnelShift.cancelled_at.is_(None),
        PersonnelShift.planned_start<end,PersonnelShift.planned_end>start)
    if exclude is not None: q=q.filter(PersonnelShift.id!=exclude)
    if q.first():raise ShiftError('Смена пересекается с другой назначенной сменой сотрудника',409)


def parse_mutation(action,ident):
    try: data=json_body()
    except ValueError as exc:raise ShiftError(str(exc))
    allowed={'create':{'employee_id','planned_start','planned_end','reason'},
             'edit':{'planned_start','planned_end','revision','reason'},
             'cancel':{'revision','reason'},'clock_in':{'revision'},'clock_out':{'revision'},
             'supervisor_out':{'revision','actual_end','reason'}}[action]
    if set(data)!=allowed:raise ShiftError('Некорректные поля операции')
    if action=='create':
        if not valid_id(data['employee_id']):raise ShiftError('Выберите сотрудника')
    elif type(data['revision']) is not int or not 0<=data['revision']<2147483647:
        raise ShiftError('Некорректная версия смены')
    if action in ('create','edit'): schedule_values(data)
    if action=='supervisor_out': parse_local(data['actual_end'])
    if action not in ('clock_in','clock_out'):
        try: data['reason']=text_value(data,'reason',200)[0]
        except ValueError:raise ShiftError('Укажите причину от 1 до 200 печатных символов')
    digest=hashlib.sha256(json.dumps(dict(action=action,id=ident,payload=data),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return data,digest


def replay(key,digest,who):
    prior=PersonnelOperation.query.filter_by(request_key=key).one_or_none()
    if prior:
        if prior.actor_id!=who.id or prior.request_digest!=digest:raise ShiftError('Ключ операции уже использован для другого запроса',409)
        return dict(prior.result,replayed=True,request_key=key)
    return None


def mutate(action,ident=None):
    who=current_staff()
    try:
        if action in ('create','edit','cancel','supervisor_out') and who.role not in MANAGEMENT:
            raise ShiftError('Недостаточно прав',403)
        key=request_key()
        data,digest=parse_mutation(action,ident)
        previous=replay(key,digest,who)
        if previous:return jsonify(previous)
        if action=='create':
            employee_id=data['employee_id']
        else:
            shift=db.session.get(PersonnelShift,ident) if valid_id(ident) else None
            if not shift or (action in ('clock_in','clock_out') and shift.employee_id!=who.id):
                raise ShiftError('Смена не найдена',404)
            employee_id=shift.employee_id
        employee=lock_employee(employee_id)
        # Recheck after the lock for same-key concurrent retries.
        previous=replay(key,digest,who)
        if previous:db.session.rollback();return jsonify(previous)
        now=now_utc()
        before=None
        if action=='create':
            if not employee.is_active:raise ShiftError('Сотрудник отключён',409)
            start,end=schedule_values(data)
            check_overlap(employee.id,start,end)
            shift=PersonnelShift(employee_id=employee.id,employee_name=employee.username,employee_role=employee.role,
                planned_start=start,planned_end=end,revision=0)
            db.session.add(shift)
            db.session.flush()
        else:
            shift=db.session.get(PersonnelShift,ident,populate_existing=True)
            if shift.revision!=data['revision']:raise ShiftError('Смена изменена. Обновите страницу.',409)
            if shift.cancelled_at:raise ShiftError('Смена отменена',409)
            before=snapshot(shift)
            if action=='edit':
                if not employee.is_active or shift.actual_start:raise ShiftError('Нельзя изменить начатую смену или смену отключённого сотрудника',409)
                start,end=schedule_values(data)
                check_overlap(employee.id,start,end,shift.id)
                shift.planned_start=start;shift.planned_end=end
            elif action=='cancel':
                if shift.actual_start:raise ShiftError('Нельзя отменить смену с фактической отметкой',409)
                shift.cancelled_at=now
            elif action=='clock_in':
                if not employee.is_active or shift.actual_start or open_shift(employee.id):
                    raise ShiftError('Уже есть открытая или начатая смена',409)
                if not shift.planned_start-timedelta(hours=1)<=now<shift.planned_end:
                    raise ShiftError('Начало доступно не раньше чем за час до смены и до её планового конца',409)
                shift.actual_start=now
            elif action in ('clock_out','supervisor_out'):
                if not shift.actual_start or shift.actual_end:raise ShiftError('Смена не открыта',409)
                if action=='supervisor_out':
                    if employee.id==who.id:raise ShiftError('Закройте свою смену обычной отметкой или обратитесь к другому руководителю',403)
                    end=parse_local(data['actual_end'])
                    if not shift.actual_start<end<=now:raise ShiftError('Укажите подтверждённое окончание после начала и не позже текущего времени')
                    shift.actual_end=end;shift.end_source='supervisor'
                else:
                    if not employee.is_active or now<=shift.actual_start:raise ShiftError('Некорректное фактическое время окончания',409)
                    shift.actual_end=now;shift.end_source='employee'
            shift.revision+=1
        result=dict(shift_id=shift.id,revision=shift.revision,status=state(shift,now))
        db.session.add(PersonnelOperation(shift_id=shift.id,actor_id=who.id,actor_name=who.username,
            request_key=key,request_digest=digest,operation_type=action,
            reason=data.get('reason') or ('Личная отметка начала' if action=='clock_in' else 'Личная отметка окончания'),
            detail=dict(before=before,after=snapshot(shift)),result=result,created_at=now))
        db.session.commit()
        return jsonify(dict(result,replayed=False,request_key=key))
    except ShiftError as exc:return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback()
        # A concurrent same-key request on different employee rows may collide
        # at the unique audit key. Replay only the original actor + digest.
        try:
            previous=replay(key,digest,who)
            if previous:return jsonify(previous)
        except ShiftError as exc:return error(str(exc),exc.status)
        return error('Конфликт операции. Обновите страницу.',409)
    except OperationalError:
        db.session.rollback()
        return error('Не удалось сохранить операцию. Повторите с тем же ключом.',503)


@bp.post('/api/personnel/shifts')
@staff_required(*MANAGEMENT)
def create_shift():return mutate('create')


@bp.post('/api/personnel/shifts/<int:ident>/<action>')
@staff_required(*ROLES)
def shift_action(ident,action):
    if action not in ('edit','cancel','clock_in','clock_out','supervisor_out'):return error('Операция не найдена',404)
    return mutate(action,ident)


def init_personnel(app):
    app.register_blueprint(bp)
