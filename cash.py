"""Non-fiscal cash registers and shift ledger. No payment provider or hardware.
All shift mutations lock the same row; order payment holds visit/order first,
then shift. Shift closing never locks orders, only its own append-only ledger.
"""
import csv
import hashlib
import io
import json
import uuid

from flask import Blueprint, jsonify, render_template, request, send_file
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from models import db, CashRegister, CashShift, CashMovement, CashOperation, utc_iso
from payment_models import PaymentEvent
from pos import now_utc, text_value, valid_id
from staff import current_staff, staff_required

bp=Blueprint('cash',__name__)
CASH_ROLES=('admin','manager','cashier')
MANAGEMENT=('admin','manager')
MAX_INT=2147483647


class CashError(ValueError):
    def __init__(self,message,status=400):
        super().__init__(message);self.status=status


def error(message,status=400):
    db.session.rollback();return jsonify(error=message),status


def integer(value,low=0,high=MAX_INT):
    return type(value) is int and low<=value<=high


def body():
    data=request.get_json(silent=True) if request.is_json else None
    if not isinstance(data,dict):raise CashError('Ожидается JSON-объект')
    return data


def open_shift(register_id):
    return CashShift.query.filter_by(register_id=register_id,closed_at=None).one_or_none()


def lock_register(register_id):
    if not valid_id(register_id):return None
    if CashRegister.query.filter_by(id=register_id).update({CashRegister.revision:CashRegister.revision},synchronize_session=False)!=1:return None
    return db.session.get(CashRegister,register_id,populate_existing=True)


def lock_shift(shift_id):
    if not valid_id(shift_id):return None
    # An UPDATE acquires a row write lock on PostgreSQL and on supported SQLite
    # development databases; cash totals are always read after obtaining it.
    if CashShift.query.filter_by(id=shift_id,closed_at=None).update({CashShift.revision:CashShift.revision},synchronize_session=False)!=1:return None
    return db.session.get(CashShift,shift_id,populate_existing=True)


def ledger_totals(shift,movements=None):
    if movements is None:
        rows=db.session.query(CashMovement.kind,func.sum(CashMovement.amount),func.count(CashMovement.id)).filter(CashMovement.shift_id==shift.id).group_by(CashMovement.kind).all()
        amounts={kind:(int(total),count) for kind,total,count in rows}
    else:
        amounts={}
        for movement in movements:
            total,count=amounts.get(movement.kind,(0,0));amounts[movement.kind]=(total+movement.amount,count+1)
    sales,sales_count=amounts.get('sale',(0,0));deposit=amounts.get('deposit',(0,0))[0];withdrawal=amounts.get('withdrawal',(0,0))[0]
    # New payments share the existing sale movement for the cash portion.
    # Card receipts do not enter cash on hand; cash refunds are independent
    # immutable payment events, not generic cash withdrawals.
    external=db.session.query(PaymentEvent.kind,func.sum(PaymentEvent.cash_amount),func.sum(PaymentEvent.card_amount),func.count(PaymentEvent.id)).filter(PaymentEvent.shift_id==shift.id).group_by(PaymentEvent.kind).all()
    channels={kind:(int(ch),int(ca),count) for kind,ch,ca,count in external}
    card_sales=channels.get('sale',(0,0,0))[1]
    cash_refunds,card_refunds,refund_count=channels.get('refund',(0,0,0))
    return dict(sales_total=sales,sales_count=sales_count,deposit_total=deposit,withdrawal_total=withdrawal,
                cash_refunds_total=cash_refunds,card_sales_total=card_sales,card_refunds_total=card_refunds,
                refund_count=refund_count,
                ledger_expected_cash=shift.opening_cash+sales+deposit-withdrawal-cash_refunds)


def summary(shift,movements=None):
    totals=ledger_totals(shift,movements);computed=totals['ledger_expected_cash'];closed=shift.closed_at is not None
    return dict(id=shift.id,register_id=shift.register_id,register_name=shift.register_name,
        opened_at=utc_iso(shift.opened_at),opened_by=shift.opened_by_name,opening_cash=shift.opening_cash,
        opening_reason=shift.opening_reason,closed_at=utc_iso(shift.closed_at),closed_by=shift.closed_by_name,
        expected_cash=shift.expected_at_close if closed else computed,counted_cash=shift.counted_cash,
        difference=shift.difference,revision=shift.revision,close_reason=shift.close_reason,
        status='closed' if closed else 'open',ledger_consistent=(integer(computed) and (not closed or shift.expected_at_close==computed)),**totals)


def open_shift_summaries():
    return [summary(s) for s in CashShift.query.filter_by(closed_at=None).order_by(CashShift.id)]


def register_dict(register):
    shift=open_shift(register.id)
    return dict(id=register.id,name=register.name,active=register.active,revision=register.revision,
                shift=summary(shift) if shift else None)


@bp.get('/cash')
@staff_required(*CASH_ROLES)
def cash_page():
    return render_template('cash.html')


@bp.get('/api/cash/registers')
@staff_required(*CASH_ROLES)
def registers():
    return jsonify(registers=[register_dict(r) for r in CashRegister.query.order_by(CashRegister.name_key)])


@bp.post('/api/cash/registers')
@staff_required(*MANAGEMENT)
def register_create():
    try:
        name,key=text_value(body(),'name',80)
        register=CashRegister(name=name,name_key=key,active=True)
        db.session.add(register);db.session.commit()
        return jsonify(register=register_dict(register)),201
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Касса с таким названием уже существует',409)


@bp.post('/api/cash/registers/<int:register_id>')
@staff_required(*MANAGEMENT)
def register_edit(register_id):
    try:
        data=body();name,key=text_value(data,'name',80);active=data.get('active');revision=data.get('revision')
        if type(active) is not bool or not integer(revision):raise CashError('Некорректный статус или версия кассы')
        register=lock_register(register_id)
        if not register:return error('Касса не найдена',404)
        if revision!=register.revision or revision==MAX_INT:return error('Касса изменилась. Обновите список.',409)
        if open_shift(register_id) and (not active or name!=register.name):return error('Сначала закройте открытую смену этой кассы',409)
        register.name=name;register.name_key=key;register.active=active;register.revision+=1;db.session.commit()
        return jsonify(register=register_dict(register))
    except ValueError as exc:return error(str(exc))
    except IntegrityError:return error('Касса с таким названием уже существует',409)


def parse_operation(kind,ident):
    if not valid_id(ident):raise CashError('Касса или смена не найдена',404)
    data=body()
    try:
        parsed=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if parsed.version!=4:raise ValueError()
        key=str(parsed)
    except (ValueError,AttributeError):raise CashError('Требуется ключ операции UUID v4')
    reason=data.get('reason')
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=200 or not reason.strip().isprintable():raise CashError('Укажите причину от 1 до 200 печатных символов')
    payload={'reason':reason.strip()}
    if kind=='open':
        if not integer(data.get('opening_cash')):raise CashError('Сумма размена должна быть целым неотрицательным числом рублей')
        payload['opening_cash']=data['opening_cash']
    else:
        if not integer(data.get('revision')):raise CashError('Требуется актуальная версия смены')
        payload['revision']=data['revision']
    if kind=='movement':
        if data.get('kind') not in ('deposit','withdrawal') or not integer(data.get('amount'),1):raise CashError('Укажите тип движения и положительную целую сумму')
        payload.update(kind=data['kind'],amount=data['amount'])
    if kind=='close':
        if not integer(data.get('counted_cash')) or not integer(data.get('expected_cash')):raise CashError('Укажите фактически пересчитанную и ожидаемую сумму наличных')
        payload.update(counted_cash=data['counted_cash'],expected_cash=data['expected_cash'])
    digest=hashlib.sha256(json.dumps({'type':kind,'id':ident,'payload':payload},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,payload


def prior(key,digest,actor_id):
    row=CashOperation.query.filter_by(request_key=key).one_or_none()
    if row is None:return None
    if row.actor_id!=actor_id or row.request_digest!=digest:return error('Ключ использован для другой операции',409)
    result=dict(row.result);db.session.rollback();return jsonify(**result,replayed=True)


def check_revision(shift,data):
    if shift.revision!=data['revision'] or shift.revision==MAX_INT:
        raise CashError('Смена или остаток изменились. Обновите данные и пересчитайте наличные перед подтверждением.',409)


def shift_open(register,data,who):
    if not register or not register.active:raise CashError('Касса отключена или не найдена',409)
    if open_shift(register.id):raise CashError('На этой кассе уже открыта смена',409)
    shift=CashShift(register_id=register.id,register_name=register.name,opened_by_id=who.id,opened_by_name=who.username,
                    opening_cash=data['opening_cash'],opening_reason=data['reason'])
    db.session.add(shift);db.session.flush()
    return shift,'open',dict(register_id=register.id,register_name=register.name,opening_cash=shift.opening_cash),dict(shift_id=shift.id)


def shift_movement(shift,data,who):
    check_revision(shift,data);before=ledger_totals(shift)['ledger_expected_cash'];amount=data['amount'];kind=data['kind']
    after=before+(amount if kind=='deposit' else -amount)
    if not integer(before) or not integer(after):raise CashError('Недостаточно наличных для изъятия или превышен лимит остатка',409)
    movement=CashMovement(shift_id=shift.id,kind=kind,amount=amount,actor_id=who.id,actor_name=who.username,reason=data['reason'])
    db.session.add(movement);shift.revision+=1;db.session.flush()
    return shift,kind,dict(amount=amount,old_expected_cash=before,new_expected_cash=after),dict(shift_id=shift.id,movement_id=movement.id)


def shift_close(shift,data,who):
    check_revision(shift,data);totals=ledger_totals(shift);expected=totals['ledger_expected_cash']
    if not integer(expected) or data['expected_cash']!=expected:raise CashError('Ожидаемый остаток изменился. Обновите экран и пересчитайте наличные.',409)
    counted=data['counted_cash'];difference=counted-expected
    if difference and who.role=='cashier':raise CashError('При расхождении наличных смену должен закрыть менеджер или администратор с причиной.',403)
    shift.closed_at=now_utc();shift.closed_by_id=who.id;shift.closed_by_name=who.username
    shift.expected_at_close=expected;shift.counted_cash=counted;shift.difference=difference;shift.close_reason=data['reason'];shift.revision+=1
    return shift,'close',dict(expected_cash=expected,counted_cash=counted,difference=difference,**totals),dict(shift_id=shift.id)


def run(kind,ident):
    who=current_staff();actor_id=who.id
    try:
        key,digest,data=parse_operation(kind,ident)
        old=prior(key,digest,actor_id)
        if old is not None:return old
        target=lock_register(ident) if kind=='open' else lock_shift(ident)
        # Repeat after lock, even if a concurrent close made the row unavailable.
        old=prior(key,digest,actor_id)
        if old is not None:return old
        if target is None:raise CashError('Касса не найдена или смена уже закрыта',409)
        shift,op_type,detail,result={'open':shift_open,'movement':shift_movement,'close':shift_close}[kind](target,data,who)
        db.session.add(CashOperation(request_key=key,request_digest=digest,shift_id=shift.id,actor_id=actor_id,
            actor_name=who.username,operation_type=op_type,reason=data['reason'],detail=detail,result=result))
        db.session.commit();return jsonify(**result,replayed=False)
    except CashError as exc:return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback();old=prior(key,digest,actor_id)
        if old is not None:return old
        return error('Операция не завершилась. Обновите кассу и повторите с тем же ключом.',409)


@bp.post('/api/cash/registers/<int:register_id>/open')
@staff_required(*CASH_ROLES)
def shift_open_route(register_id):return run('open',register_id)


@bp.post('/api/cash/shifts/<int:shift_id>/movement')
@staff_required(*MANAGEMENT)
def shift_movement_route(shift_id):return run('movement',shift_id)


@bp.post('/api/cash/shifts/<int:shift_id>/close')
@staff_required(*CASH_ROLES)
def shift_close_route(shift_id):return run('close',shift_id)


def attach_sale(order,shift_id,who):
    """Called only while visit and order are locked, before order payment commit."""
    shift=lock_shift(shift_id)
    if not shift:raise CashError('Выберите открытую кассовую смену. Закрытая смена не принимает оплату.',409)
    register=db.session.get(CashRegister,shift.register_id)
    if not register or not register.active:raise CashError('Касса отключена. Нужна сверка смены.',409)
    expected=ledger_totals(shift)['ledger_expected_cash']
    if not integer(expected) or not integer(expected+order.total_price) or shift.revision==MAX_INT:
        raise CashError('Превышен лимит остатка кассы или смена требует сверки',409)
    db.session.add(CashMovement(shift_id=shift.id,order_id=order.id,order_number=order.order_number,kind='sale',amount=order.total_price,
        actor_id=who.id,actor_name=who.username,reason='Учтены фактически полученные наличные'))
    order.cash_shift_id=shift.id;shift.revision+=1
    return shift


@bp.get('/api/cash/shifts')
@staff_required(*CASH_ROLES)
def history():
    raw=request.args.get('before_id');query=CashShift.query
    if raw is not None:
        if not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw)):return error('Некорректная страница смен')
        query=query.filter(CashShift.id<int(raw))
    shifts=query.order_by(CashShift.id.desc()).limit(101).all()
    return jsonify(shifts=[summary(s) for s in shifts[:100]],next_before_id=shifts[99].id if len(shifts)>100 else None)


@bp.get('/api/cash/shifts/<int:shift_id>')
@staff_required(*CASH_ROLES)
def detail(shift_id):
    shift=db.session.get(CashShift,shift_id) if valid_id(shift_id) else None
    if not shift:return error('Смена не найдена',404)
    movements=CashMovement.query.filter_by(shift_id=shift_id).order_by(CashMovement.id.desc()).all()
    payments=PaymentEvent.query.filter_by(shift_id=shift_id).order_by(PaymentEvent.id.desc()).all()
    cash_entries=[m.to_dict() for m in movements]
    cash_entries.extend(dict(id=e.id,kind='refund',amount=e.cash_amount,actor=e.actor_name,reason=e.reason,
         order_id=e.order_id,order_number=e.order_number,created_at=utc_iso(e.created_at)) for e in payments if e.kind=='refund' and e.cash_amount)
    cash_entries.sort(key=lambda e:(e['created_at'] or '',e['id']),reverse=True)
    return jsonify(shift=summary(shift,movements),movements=cash_entries,
                   card_movements=[e.to_dict() for e in payments if e.card_amount],
                   operations=[op.to_dict() for op in CashOperation.query.filter_by(shift_id=shift_id).order_by(CashOperation.id.desc())])


def safe_text(value):
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):return "'"+value
    return value


@bp.get('/api/cash/shifts/<int:shift_id>/export.csv')
@staff_required(*CASH_ROLES)
def export_shift(shift_id):
    shift=db.session.get(CashShift,shift_id) if valid_id(shift_id) else None
    if not shift:return error('Смена не найдена',404)
    movements=CashMovement.query.filter_by(shift_id=shift_id).order_by(CashMovement.id).all()
    data=summary(shift,movements);buffer=io.StringIO();writer=csv.writer(buffer)
    writer.writerow(['НЕФИСКАЛЬНЫЙ ОТЧЁТ ПО КАССОВОЙ СМЕНЕ',shift.id,safe_text(shift.register_name),'Закрытая смена' if shift.closed_at else 'Текущий остаток, смена открыта'])
    writer.writerow(['Открыта',data['opened_at'],safe_text(data['opened_by']),safe_text(data['opening_reason'] or '')])
    writer.writerow(['Размен','Наличные продажи','Внесения','Изъятия','Возвраты наличными','Ожидаемый остаток','Фактический остаток','Расхождение','Получено картой','Возвращено на карту'])
    writer.writerow([data['opening_cash'],data['sales_total'],data['deposit_total'],data['withdrawal_total'],data['cash_refunds_total'],data['expected_cash'],data['counted_cash'],data['difference'],data['card_sales_total'],data['card_refunds_total']])
    writer.writerow(['Закрыта',data['closed_at'],safe_text(data['closed_by'] or ''),safe_text(data['close_reason'] or '')])
    writer.writerow(['Время UTC','Тип','Сумма ₽','Сотрудник','Заказ','Причина'])
    names={'sale':'Наличные за заказ','deposit':'Внесение','withdrawal':'Изъятие'}
    for movement in movements:
        writer.writerow([utc_iso(movement.created_at),names[movement.kind],movement.amount,safe_text(movement.actor_name),safe_text(movement.order_number or ''),safe_text(movement.reason)])
    events=PaymentEvent.query.filter_by(shift_id=shift_id).order_by(PaymentEvent.id).all()
    for event in events:
        if event.kind=='refund' and event.cash_amount:
            writer.writerow([utc_iso(event.created_at),'Возврат наличными',event.cash_amount,safe_text(event.actor_name),safe_text(event.order_number),safe_text(event.reason)])
    writer.writerow(['КАРТА (не входит в остаток наличных)'])
    writer.writerow(['Время UTC','Тип','Сумма ₽','Сотрудник','Заказ','Ссылка на документ','Причина'])
    for event in events:
        if event.card_amount:
            writer.writerow([utc_iso(event.created_at),'Получено картой' if event.kind=='sale' else 'Возврат на карту',event.card_amount,safe_text(event.actor_name),safe_text(event.order_number),safe_text(event.card_reference),safe_text(event.reason)])
    return send_file(io.BytesIO(buffer.getvalue().encode('utf-8-sig')),mimetype='text/csv',as_attachment=True,download_name=f'cash_shift_{shift_id}.csv')


def init_cash(app):app.register_blueprint(bp)
