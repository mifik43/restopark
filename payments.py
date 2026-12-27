"""Manual, non-fiscal payment and refund registry for already executed money.

The legacy /api/order/<id>/pay endpoint keeps its existing behavior. New
operations lock visit -> order -> shift, validate the actual financial
revision and store immutable channel amounts plus an idempotency receipt.
No card data, payment transport, KKT driver or OFD requests.
"""
import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, render_template, request, send_file
from sqlalchemy import and_, or_, func
from sqlalchemy.exc import IntegrityError

from models import db, Order, CashMovement, CashRegister, OrderEvent, utc_iso
from payment_models import PaymentEvent, ExternalFiscalEvidence, MAX_RUB
from staff import current_staff, staff_required
from bills import lock_order
from pos import valid_id, lock_open_visit, now_utc
from cash import lock_shift, ledger_totals, open_shift_summaries, safe_text, CashError

bp=Blueprint('payments',__name__)
READ_ROLES=('admin','manager','cashier')
PAY_ROLES=('admin','cashier')
REFUND_ROLES=('admin','manager')
REF_LIMIT=48
RESULT_LIMIT=100


def error(message,status=400):
    db.session.rollback()
    return jsonify(error=message),status


class PaymentError(ValueError):
    def __init__(self,message,status=400):
        super().__init__(message)
        self.status=status


def integer(value,lo=0,hi=MAX_RUB):
    return type(value) is int and lo<=value<=hi


def payload():
    request.max_content_length=8192
    data=request.get_json(silent=True) if request.is_json else None
    if not isinstance(data,dict):
        raise PaymentError('Ожидается JSON-объект')
    return data


def request_key():
    try:
        key=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if key.version!=4:raise ValueError()
        return str(key)
    except (ValueError,TypeError):
        raise PaymentError('Требуется ключ операции UUID v4')


def digest_for(kind,ident,data):
    return hashlib.sha256(json.dumps(dict(kind=kind,id=ident,data=data),ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def parse_reference(value,card):
    if not card:
        if value not in (None,''):raise PaymentError('Для наличных не указывайте ссылку на документ терминала')
        return None,None
    if not isinstance(value,str):
        raise PaymentError('Укажите уникальную ссылку на документ терминала, без реквизитов карты')
    value=value.strip()
    # Restrict to short opaque references; reject digit-rich strings which
    # could contain a card number, even with spaces or separators.
    if not re.fullmatch(r'[A-Za-z0-9._/-]{1,48}',value) or sum(c.isdigit() for c in value)>11:
        raise PaymentError('Ссылка на документ: до 48 знаков A-Z, 0-9, . _ / -, не более 11 цифр; без данных карты')
    return value,value.lower()


def parse_money(kind,ident):
    if not valid_id(ident):raise PaymentError('Заказ не найден',404)
    data=payload()
    if data.get('confirmed') is not True:
        raise PaymentError('Подтвердите уже выполненное получение или возврат денег')
    allowed={'confirmed','expected_total','expected_financial_revision','cash_shift_id','cash_amount','card_amount','card_reference','reason'}
    if set(data)-allowed:
        raise PaymentError('Не передавайте реквизиты карты или дополнительные платёжные данные')
    cash=data.get('cash_amount');card=data.get('card_amount')
    if not integer(cash) or not integer(card) or not integer(cash+card,1):
        raise PaymentError('Укажите суммы наличных и картой целыми рублями; общая сумма должна быть положительной')
    if not integer(data.get('expected_total'),1) or not integer(data.get('expected_financial_revision')) or not valid_id(data.get('cash_shift_id')):
        raise PaymentError('Требуются актуальная сумма, версия заказа и открытая кассовая смена')
    reason=data.get('reason')
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=200 or not reason.strip().isprintable():
        raise PaymentError('Укажите причину от 1 до 200 печатных символов')
    if re.search(r'(?:[0-9][ -]?){12,}',reason):
        raise PaymentError('Не вводите номера карт или другие длинные цифровые реквизиты в комментарий')
    ref,ref_key=parse_reference(data.get('card_reference'),card)
    normalized=dict(expected_total=data['expected_total'],expected_financial_revision=data['expected_financial_revision'],
                    cash_shift_id=data['cash_shift_id'],cash_amount=cash,card_amount=card,
                    card_reference=ref,card_reference_key=ref_key,reason=reason.strip(),confirmed=True)
    key=request_key()
    return key,digest_for(kind,ident,normalized),normalized


def reconcile_payment(order,sale,movement):
    """Return original recorded channel amounts or None if needs review.

    A legacy cash tag alone never establishes a refundable payment. It must
    match exactly one existing cash-movement record and the original shift.
    New records require matching order header and cash movement if applicable.
    """
    if order.payment_status!='recorded' or not integer(order.total_price,1):return None
    if sale:
        expected_method='manual_mixed' if sale.cash_amount and sale.card_amount else ('manual_cash' if sale.cash_amount else 'manual_card')
        if (sale.total!=order.total_price or sale.shift_id!=order.cash_shift_id or order.payment_method!=expected_method
                or sale.created_at!=order.paid_at or sale.actor_id!=order.paid_by_id or sale.order_number!=order.order_number):
            return None
        if sale.cash_amount:
            if (not movement or movement.amount!=sale.cash_amount or movement.shift_id!=sale.shift_id
                    or movement.order_number!=sale.order_number or movement.actor_id!=sale.actor_id):return None
        elif movement:return None
        return dict(cash=sale.cash_amount,card=sale.card_amount,source='payment_event')
    if order.payment_method=='manual_cash' and movement and order.cash_shift_id is not None and movement.shift_id==order.cash_shift_id and movement.amount==order.total_price:
        return dict(cash=movement.amount,card=0,source='verified_legacy_cash_movement')
    return None


def payment_intent(order):
    sale=PaymentEvent.query.filter_by(order_id=order.id,kind='sale').one_or_none()
    movement=CashMovement.query.filter_by(order_id=order.id,kind='sale').one_or_none()
    return reconcile_payment(order,sale,movement)


def order_payment_projections(orders):
    """Read-only batch reconciliation for POS, reports and order exports.

    Gross settlement remains separate from refunds; a refund does not reopen
    the bill. Old records predating shifts retain their explicitly unallocated
    status. Inconsistent current ledger/header pairs do not create revenue.
    """
    orders=list(orders)
    ids=[o.id for o in orders];sales={};movements={};refunds={}
    for start in range(0,len(ids),500):
        subset=ids[start:start+500]
        for sale in PaymentEvent.query.filter(PaymentEvent.order_id.in_(subset),PaymentEvent.kind=='sale'):
            sales[sale.order_id]=sale
        for movement in CashMovement.query.filter(CashMovement.order_id.in_(subset),CashMovement.kind=='sale'):
            movements[movement.order_id]=movement
        for oid,cash,card in db.session.query(PaymentEvent.order_id,func.sum(PaymentEvent.cash_amount),func.sum(PaymentEvent.card_amount)).filter(
                PaymentEvent.order_id.in_(subset),PaymentEvent.kind=='refund').group_by(PaymentEvent.order_id):
            refunds[oid]=int(cash or 0),int(card or 0)
    result={}
    for order in orders:
        sale,movement=sales.get(order.id),movements.get(order.id)
        cash_refunded,card_refunded=refunds.get(order.id,(0,0))
        refund=cash_refunded+card_refunded
        reconciled=reconcile_payment(order,sale,movement)
        gross=cash=card=net=None
        if reconciled and cash_refunded<=reconciled['cash'] and card_refunded<=reconciled['card']:
            state='recorded';gross=order.total_price;cash=reconciled['cash'];card=reconciled['card'];net=gross-refund
        elif (order.payment_status=='recorded' and order.payment_method=='manual_cash' and order.cash_shift_id is None
              and sale is None and movement is None and refund==0 and integer(order.total_price,1)):
            # Prior to shifts the old explicitly recorded cash header was all
            # we had. Preserve historical revenue while marking the missing
            # drawer; do not make it refundable or invent a channel ledger.
            state='historical_unallocated';gross=order.total_price;net=gross
        elif order.payment_status=='unpaid' and sale is None and movement is None and refund==0:
            state='unpaid';gross=cash=card=net=0
        else:
            state='requires_review'
        result[order.id]=dict(payment_reconciliation=state,recorded_gross=gross,
            cash_paid=cash,card_paid=card,cash_returned=cash_refunded,card_returned=card_refunded,
            refunded_total=refund,net_recorded=net)
    return result


def reporting_local(at):
    """Business-zone timestamp; persisted timestamps are UTC."""
    if at is None:return None
    if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
    return at.astimezone(ZoneInfo(current_app.config['RESTAURANT_TIMEZONE']))


def accounting_period(days):
    """The last N local calendar dates including today's elapsed part.

    A rolling 24-hour window made 'today' cross two calendar dates. Both cash
    and food-cost reports use the same local start and the same current-time
    upper bound; future records are never counted.
    """
    now=now_utc()
    local=reporting_local(now)
    first=local.date()-timedelta(days=days-1)
    since=datetime.combine(first,time.min,local.tzinfo).astimezone(timezone.utc).replace(tzinfo=None)
    return since,now,first.isoformat(),local.date().isoformat()


def refund_totals(order_id):
    values=db.session.query(func.sum(PaymentEvent.cash_amount),func.sum(PaymentEvent.card_amount)).filter_by(order_id=order_id,kind='refund').one()
    return int(values[0] or 0),int(values[1] or 0)


def can_refund_order(order):
    # This is a monetary adjustment, not cancellation or stock re-entry.
    # Require served/closed-out fulfillment first; leave preparation history
    # intact even when money has been returned.
    active=order.items.all()
    return order.fulfillment_status=='completed' and bool(active) and all(line.status in ('completed','cancelled') for line in active)


def event_dict(event,evidence=None):
    value=event.to_dict()
    value['fiscal_status']='external_document_recorded_unverified' if evidence else 'not_sent'
    value['external_fiscal_document']=evidence.to_dict() if evidence else None
    return value


def order_dict(order,include_events=False):
    paid=payment_intent(order)
    cash_returned,card_returned=refund_totals(order.id)
    data=dict(id=order.id,order_number=order.order_number,total_price=order.total_price,status=order.fulfillment_status,
              payment_status=order.payment_status,payment_method=order.payment_method,paid_at=utc_iso(order.paid_at),
              financial_revision=order.financial_revision,cash_shift_id=order.cash_shift_id,
              cash_paid=paid['cash'] if paid else None,card_paid=paid['card'] if paid else None,
              payment_source=paid['source'] if paid else None,cash_returned=cash_returned,card_returned=card_returned,
              cash_refundable=max(0,paid['cash']-cash_returned) if paid else 0,
              card_refundable=max(0,paid['card']-card_returned) if paid else 0,
              refundable=bool(paid and can_refund_order(order) and cash_returned<=paid['cash'] and card_returned<=paid['card'] and cash_returned+card_returned<paid['cash']+paid['card']),
              created_at=utc_iso(order.created_at))
    data['payment_reconciliation']=order_payment_projections([order])[order.id]['payment_reconciliation']
    if include_events:
        events=PaymentEvent.query.filter_by(order_id=order.id).order_by(PaymentEvent.id.desc()).limit(RESULT_LIMIT+1).all()
        found={e.event_id:e for e in ExternalFiscalEvidence.query.filter(ExternalFiscalEvidence.event_id.in_([r.id for r in events[:RESULT_LIMIT]]))} if events else {}
        data.update(events=[event_dict(e,found.get(e.id)) for e in events[:RESULT_LIMIT]],more_events=len(events)>RESULT_LIMIT)
    return data


def prior(key,digest,actor):
    old=PaymentEvent.query.filter_by(request_key=key).one_or_none()
    if old is None:return None
    if old.actor_id!=actor or old.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    ident,order_id,revision=old.id,old.order_id,old.financial_revision
    db.session.rollback()
    return jsonify(event_id=ident,order_id=order_id,financial_revision=revision,replayed=True)


def run_money(kind,ident):
    who=current_staff();actor=who.id
    key=digest=None
    try:
        key,digest,data=parse_money(kind,ident)
        replay=prior(key,digest,actor)
        if replay is not None:return replay
        initial=db.session.get(Order,ident)
        if not initial:raise PaymentError('Заказ не найден',404)
        visit_id=initial.visit_id
        visit=lock_open_visit(visit_id) if visit_id is not None else None
        order=lock_order(ident)
        replay=prior(key,digest,actor)
        if replay is not None:return replay
        if not order:raise PaymentError('Заказ не найден',404)
        if visit_id!=order.visit_id or order.financial_revision!=data['expected_financial_revision'] or order.total_price!=data['expected_total'] or order.financial_revision>=MAX_RUB:
            raise PaymentError('Сумма, счёт или версия заказа изменились. Проверьте актуальные данные.',409)
        cash=data['cash_amount'];card=data['card_amount']
        if kind=='sale':
            if order.payment_status!='unpaid':raise PaymentError('Заказ уже имеет отметку оплаты; повторная оплата запрещена.',409)
            if order_payment_projections([order])[order.id]['payment_reconciliation']!='unpaid':
                raise PaymentError('Запись оплаты противоречит журналу. Не получайте деньги повторно; требуется сверка.',409)
            if visit_id is not None and visit is None:raise PaymentError('Счёт уже закрыт',409)
            if order.fulfillment_status=='cancelled':raise PaymentError('Отменённый заказ нельзя оплатить',409)
            if cash+card!=order.total_price:raise PaymentError('Наличные и карта должны в сумме точно совпадать с суммой заказа',409)
            lines=[line for line in order.items if line.status!='cancelled']
            if not lines or any(not integer(line.quantity,1) or not integer(line.price) for line in lines) or not integer(order.discount_amount) or sum(line.quantity*line.price for line in lines)-order.discount_amount!=order.total_price:
                raise PaymentError('Сумма заказа не совпадает с позициями; требуется сверка.',409)
        else:
            paid=payment_intent(order)
            if paid is None:raise PaymentError('Нет проверенной исходной записи каналов оплаты. Требуется ручная сверка.',409)
            if not can_refund_order(order):raise PaymentError('Возврат доступен после завершения выдачи; отмена приготовления — отдельный процесс.',409)
            ch,ca=refund_totals(order.id)
            if ch>paid['cash'] or ca>paid['card'] or cash>paid['cash']-ch or card>paid['card']-ca:
                raise PaymentError('Сумма возврата превышает остаток фактически оплаченного канала',409)
        shift=lock_shift(data['cash_shift_id'])
        if not shift:raise PaymentError('Смена закрыта или не найдена',409)
        register=db.session.get(CashRegister,shift.register_id)
        if not register or not register.active:raise PaymentError('Касса неактивна',409)
        expected=ledger_totals(shift)['ledger_expected_cash']
        after=expected+(cash if kind=='sale' else -cash)
        if not integer(expected) or not integer(after) or shift.revision>=MAX_RUB:
            raise PaymentError('Недостаточно наличных для возврата, достигнут лимит или требуется сверка кассы',409)
        if data['card_reference_key'] and PaymentEvent.query.filter_by(card_reference_key=data['card_reference_key']).first():
            raise PaymentError('Документ терминала уже учтён в журнале; повторная запись запрещена.',409)
        now=now_utc()
        order.financial_revision+=1
        shift.revision+=1
        event=PaymentEvent(order_id=order.id,order_number=order.order_number,shift_id=shift.id,
            actor_id=who.id,actor_name=who.username,kind=kind,cash_amount=cash,card_amount=card,
            card_reference=data['card_reference'],card_reference_key=data['card_reference_key'],reason=data['reason'],
            request_key=key,request_digest=digest,financial_revision=order.financial_revision,created_at=now)
        db.session.add(event)
        if kind=='sale':
            order.cash_shift_id=shift.id
            if cash:
                db.session.add(CashMovement(shift_id=shift.id,order_id=order.id,order_number=order.order_number,kind='sale',amount=cash,
                    actor_id=who.id,actor_name=who.username,reason='Учтена наличная часть фактически полученной оплаты',created_at=now))
            order.paid=True;order.payment_method='manual_mixed' if cash and card else ('manual_cash' if cash else 'manual_card')
            order.paid_at=now;order.paid_by_id=who.id
            db.session.add(OrderEvent(order_id=order.id,actor_id=who.id,event_type='payment_recorded',detail=order.payment_method))
        else:
            db.session.add(OrderEvent(order_id=order.id,actor_id=who.id,event_type='refund_recorded',detail='manual_refund'))
        db.session.flush()
        result=dict(event_id=event.id,order_id=order.id,financial_revision=order.financial_revision,replayed=False)
        db.session.commit()
        return jsonify(**result)
    except PaymentError as exc:return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback()
        if key:
            replay=prior(key,digest,actor)
            if replay is not None:return replay
        return error('Операция конфликтует с журналом. Обновите данные и повторите с тем же ключом.',409)


@bp.get('/payments')
@staff_required(*READ_ROLES)
def page():return render_template('payments.html')


@bp.get('/api/payments/orders')
@staff_required(*READ_ROLES)
def orders():
    raw=request.args.get('before_id')
    number=request.args.get('number','').strip()
    q=Order.query
    if raw is not None:
        if not re.fullmatch(r'[0-9]{1,10}',raw) or not valid_id(int(raw)):return error('Некорректная страница')
        q=q.filter(Order.id<int(raw))
    if number:
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,20}',number):return error('Введите точный номер заказа')
        q=q.filter(func.upper(Order.order_number)==number.upper())
    rows=q.order_by(Order.id.desc()).limit(RESULT_LIMIT+1).all()
    return jsonify(orders=[dict(id=o.id,order_number=o.order_number,total_price=o.total_price,
                                payment_status=o.payment_status,status=o.fulfillment_status,
                                financial_revision=o.financial_revision,created_at=utc_iso(o.created_at)) for o in rows[:RESULT_LIMIT]],
                   next_before_id=rows[RESULT_LIMIT-1].id if len(rows)>RESULT_LIMIT else None)


@bp.get('/api/payments/orders/<int:ident>')
@staff_required(*READ_ROLES)
def detail(ident):
    order=db.session.get(Order,ident) if valid_id(ident) else None
    if not order:return error('Заказ не найден',404)
    return jsonify(order=order_dict(order,True),shifts=open_shift_summaries(),fiscal_integration='not_connected')


@bp.post('/api/payments/orders/<int:ident>/sale')
@staff_required(*PAY_ROLES)
def sale(ident):return run_money('sale',ident)


@bp.post('/api/payments/orders/<int:ident>/refund')
@staff_required(*REFUND_ROLES)
def refund(ident):return run_money('refund',ident)


def fiscal_prior(key,digest,actor):
    old=ExternalFiscalEvidence.query.filter_by(request_key=key).one_or_none()
    if old is None:return None
    if old.actor_id!=actor or old.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    result=dict(evidence_id=old.id,event_id=old.event_id,replayed=True,status='external_document_recorded_unverified')
    db.session.rollback();return jsonify(**result)


@bp.post('/api/payments/events/<int:ident>/external-fiscal-document')
@staff_required(*REFUND_ROLES)
def external_fiscal(ident):
    """Record operator-entered receipt identifiers without asserting validity."""
    who=current_staff();actor=who.id
    key=digest=None
    try:
        if not valid_id(ident):raise PaymentError('Операция не найдена',404)
        data=payload()
        if set(data)!={'confirmed','fiscal_drive','document_number','fiscal_sign'} or data['confirmed'] is not True:
            raise PaymentError('Подтвердите, что внешний документ уже оформлен и реквизиты переписаны с него')
        for field,pattern in (('fiscal_drive',r'[0-9]{16}'),('document_number',r'[1-9][0-9]{0,9}'),('fiscal_sign',r'[0-9]{1,10}')):
            if not isinstance(data[field],str) or not re.fullmatch(pattern,data[field]) or not int(data[field]):
                raise PaymentError('Некорректные реквизиты внешнего документа (ФН, ФД, ФПД)')
        key=request_key();digest=digest_for('external_fiscal',ident,data)
        replay=fiscal_prior(key,digest,actor)
        if replay is not None:return replay
        # The operation is immutable; its row lock serializes attachment.
        found=PaymentEvent.query.filter_by(id=ident).update({PaymentEvent.id:PaymentEvent.id},synchronize_session=False)
        if found!=1:raise PaymentError('Операция не найдена',404)
        replay=fiscal_prior(key,digest,actor)
        if replay is not None:return replay
        if ExternalFiscalEvidence.query.filter_by(event_id=ident).first():raise PaymentError('Реквизиты уже внесены. Для исправления необходима отдельная сверка.',409)
        evidence=ExternalFiscalEvidence(event_id=ident,fiscal_drive=data['fiscal_drive'],document_number=data['document_number'],
            fiscal_sign=data['fiscal_sign'],actor_id=actor,actor_name=who.username,request_key=key,request_digest=digest)
        db.session.add(evidence);db.session.flush();eid=evidence.id;db.session.commit()
        return jsonify(evidence_id=eid,event_id=ident,status='external_document_recorded_unverified',replayed=False)
    except PaymentError as exc:return error(str(exc),exc.status)
    except IntegrityError:
        db.session.rollback()
        if key:
            replay=fiscal_prior(key,digest,actor)
            if replay is not None:return replay
        return error('Этот внешний документ уже внесён в журнал. Повторная запись запрещена.',409)


def recorded_orders_for_period(since,until):
    header=and_(Order.paid.is_(True),Order.paid_at>=since,Order.paid_at<=until,
                Order.payment_method.is_not(None))
    # A missing/damaged paid flag must not hide a matching ledger operation.
    # Include candidates by journal time too; valid sales are recognized only
    # on their original header payment date. Actual refunds are reported
    # separately on refund date.
    event=db.session.query(PaymentEvent.id).filter(PaymentEvent.order_id==Order.id,
        PaymentEvent.created_at>=since,PaymentEvent.created_at<=until).correlate(Order).exists()
    movement=db.session.query(CashMovement.id).filter(CashMovement.order_id==Order.id,CashMovement.kind=='sale',
        CashMovement.created_at>=since,CashMovement.created_at<=until).correlate(Order).exists()
    candidates=Order.query.filter(or_(header,event,movement)).order_by(Order.paid_at,Order.id).all()
    projections=order_payment_projections(candidates)
    recorded=[];excluded=[]
    for order in candidates:
        state=projections[order.id]['payment_reconciliation']
        if state in ('recorded','historical_unallocated') and order.paid_at is not None and since<=order.paid_at<=until:
            recorded.append(order)
        elif state=='requires_review':excluded.append(order)
    return recorded,excluded,projections


def period_refunds(since,until=None):
    q=PaymentEvent.query.filter(PaymentEvent.kind=='refund',PaymentEvent.created_at>=since)
    if until is not None:q=q.filter(PaymentEvent.created_at<=until)
    return q.order_by(PaymentEvent.id).all()


def period_channel_totals(paid_orders,refunds,projections=None):
    projections=order_payment_projections(paid_orders) if projections is None else projections
    cash=card=0
    for order in paid_orders:
        actual=projections[order.id]
        if actual['payment_reconciliation']=='historical_unallocated':
            cash+=actual['recorded_gross']
        elif actual['payment_reconciliation']=='recorded':
            cash+=actual['cash_paid'];card+=actual['card_paid']
    cash_refunded=sum(r.cash_amount for r in refunds);card_refunded=sum(r.card_amount for r in refunds)
    return dict(cash_sales=cash,card_sales=card,cash_refunds=cash_refunded,card_refunds=card_refunded,
                refunds_total=cash_refunded+card_refunded,net_revenue=cash+card-cash_refunded-card_refunded)


def init_payments(app):app.register_blueprint(bp)
