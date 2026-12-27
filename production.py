"""Management-only atomic production of a single output lot.

Recipe versions are immutable once published. Production is explicit (never
automatically initiated by a menu order); the actual ingredient amounts and
yield are recorded atomically with warehouse FEFO movements and cost layers.
"""
import hashlib
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from flask import Blueprint, jsonify, render_template, request
from models import db, utc_iso
from staff import current_staff, staff_required
from pos import valid_id, now_utc
from stock import (StockError, error, body, integer, printable, decimal_string, quantity, display,
    lock, lock_refs, balance_state, apply_delta, document_dict, product_dict, master_dict,
    optional_id, lot_date, MAX_BASE, MAX_INT, MANAGEMENT, STOCK_ROLES)
from stock_models import StockWarehouse, StockProduct, StockDocument, StockDocumentLine, StockOperation, StockMovement
from cost_engine import available_for_use, CostError
from cost_models import MAX_SAFE
from batch_policy import business_date
from recipes import instructions_text
from production_models import ProductionCatalogLock, ProductionCard, ProductionIngredient, ProductionRun, ProductionOperation

bp=Blueprint('production',__name__)


def card_dict(card,full=False):
    data=dict(id=card.id,output_product_id=card.output_product_id,sku=card.output_sku,name=card.output_name,
        base_unit=card.output_unit,output_quantity=display(card.output_unit,card.output_base),version=card.version,
        status=card.status,instructions=card.instructions,published_at=utc_iso(card.published_at),published_by=card.published_by_name,
        reason=card.reason,retired_at=utc_iso(card.retired_at),retired_by=card.retired_by_name,retired_reason=card.retired_reason)
    if full:data['ingredients']=[dict(product_id=l.product_id,sku=l.sku,name=l.name,base_unit=l.base_unit,
        quantity=display(l.base_unit,l.quantity_base)) for l in card.ingredients]
    return data


def run_dict(run,full=False):
    card=run.card;doc=run.document
    out=next(l for l in doc.lines if l.product_id==card.output_product_id)
    # Display-only rounded rubles per base unit; warehouse movements always
    # retain the exact integer kopecks, never use this rounded figure.
    unit_cost=None if run.actual_cost_kopecks is None else str(
        (Decimal(run.actual_cost_kopecks)*(1000 if card.output_unit in ('kg','l') else 1)
         /Decimal(run.actual_output_base)/100).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))
    data=dict(id=run.id,card_id=card.id,version=card.version,name=card.output_name,sku=card.output_sku,
        unit=card.output_unit,document_id=doc.id,number=doc.number,created_at=utc_iso(doc.posted_at),actor=doc.posted_by_name,
        from_warehouse=doc.from_warehouse_name,to_warehouse=doc.to_warehouse_name,batch_count=run.batch_count,
        batch_code=out.batch_code,manufactured_on=out.manufactured_on.isoformat(),expires_on=out.expires_on.isoformat(),
        planned_output=display(card.output_unit,run.planned_output_base),actual_output=display(card.output_unit,run.actual_output_base),
        output_variance=display(card.output_unit,run.actual_output_base-run.planned_output_base),
        known_input_cost_kopecks=run.known_input_cost_kopecks,actual_cost_kopecks=run.actual_cost_kopecks,unit_cost_display=unit_cost,reason=doc.reason)
    if full:
        norms={l.product_id:l for l in card.ingredients}
        movements={m.product_id:m for m in StockMovement.query.filter_by(document_id=doc.id)}
        data['ingredients']=[dict(product_id=l.product_id,sku=l.sku,name=l.name,unit=l.base_unit,
            planned=display(l.base_unit,norms[l.product_id].quantity_base*run.batch_count),
            actual=display(l.base_unit,l.quantity_base),
            variance=display(l.base_unit,l.quantity_base-norms[l.product_id].quantity_base*run.batch_count),
            actual_cost_kopecks=movements[l.product_id].cost_kopecks,known_cost_kopecks=movements[l.product_id].known_cost_kopecks)
            for l in doc.lines if l.product_id in norms]
    return data


def published(pid):return ProductionCard.query.filter_by(output_product_id=pid,status='published').one_or_none()


@bp.get('/production')
@staff_required(*STOCK_ROLES)
def page():return render_template('production.html')


@bp.get('/api/production/catalog')
@staff_required(*STOCK_ROLES)
def catalog():
    cards=dict(db.session.query(ProductionCard.output_product_id,ProductionCard.id).filter_by(status='published').all())
    return jsonify(products=[dict(product_dict(p),published_card_id=cards.get(p.id)) for p in StockProduct.query.order_by(StockProduct.name,StockProduct.id)],
        warehouses=[master_dict(w) for w in StockWarehouse.query.order_by(StockWarehouse.name_key)],
        today=business_date().isoformat())


@bp.get('/api/production/cards')
@staff_required(*STOCK_ROLES)
def cards():
    try:
        pid=optional_id('product_id');before=optional_id('before_id')
        if pid is None:raise StockError('Выберите выходной товар')
        q=ProductionCard.query.filter_by(output_product_id=pid)
        if before:q=q.filter(ProductionCard.id<before)
        rows=q.order_by(ProductionCard.id.desc()).limit(101).all()
        return jsonify(cards=[card_dict(c,True) for c in rows[:100]],next_before_id=rows[99].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/production/runs')
@staff_required(*STOCK_ROLES)
def runs():
    try:
        before=optional_id('before_id');pid=optional_id('product_id')
        q=ProductionRun.query
        if before:q=q.filter(ProductionRun.id<before)
        if pid:q=q.join(ProductionCard).filter(ProductionCard.output_product_id==pid)
        rows=q.order_by(ProductionRun.id.desc()).limit(101).all()
        return jsonify(runs=[run_dict(r) for r in rows[:100]],next_before_id=rows[99].id if len(rows)>100 else None)
    except StockError as exc:return error(str(exc),exc.status)


@bp.get('/api/production/runs/<int:ident>')
@staff_required(*STOCK_ROLES)
def detail(ident):
    row=db.session.get(ProductionRun,ident) if valid_id(ident) else None
    if row is None:return error('Производство не найдено',404)
    return jsonify(run=run_dict(row,True))


def parse_ingredients(raw):
    if not isinstance(raw,list) or not 1<=len(raw)<=100:raise StockError('Укажите от 1 до 100 ингредиентов')
    result=[];seen=set()
    for item in raw:
        if not isinstance(item,dict) or not valid_id(item.get('product_id')) or item['product_id'] in seen:
            raise StockError('Укажите каждый ингредиент ровно один раз')
        pid=item['product_id'];seen.add(pid);_,value=decimal_string(item.get('quantity'))
        result.append(dict(product_id=pid,quantity=value))
    return sorted(result,key=lambda x:x['product_id'])


def parse(kind,ident):
    if ident is not None and not valid_id(ident):raise StockError('Техкарта не найдена',404)
    if request.content_length is not None and request.content_length>65536:raise StockError('Запрос слишком большой',413)
    data=body()
    try:
        key=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if key.version!=4:raise ValueError()
        key=str(key)
    except (ValueError,AttributeError):raise StockError('Требуется ключ операции UUID v4')
    p=dict(reason=printable(data.get('reason'),200))
    if kind=='publish':
        pid=data.get('output_product_id');expected=data.get('expected_published_id')
        if not valid_id(pid) or 'expected_published_id' not in data or (expected is not None and not valid_id(expected)):
            raise StockError('Укажите товар и ожидаемую действующую техкарту')
        _,out=decimal_string(data.get('output_quantity'))
        p.update(output_product_id=pid,expected_published_id=expected,output_quantity=out,
            instructions=instructions_text(data.get('instructions','')),ingredients=parse_ingredients(data.get('ingredients')))
        if pid in {x['product_id'] for x in p['ingredients']}:raise StockError('Продукт не может быть ингредиентом самого себя')
    elif kind=='post':
        source,target=data.get('from_warehouse_id'),data.get('to_warehouse_id')
        batches=data.get('batch_count')
        if not valid_id(source) or not valid_id(target) or not integer(batches,1,1000):raise StockError('Укажите склады и количество замесов (1–1000)')
        _,out=decimal_string(data.get('actual_output'))
        expiry=lot_date(data.get('expires_on'))
        if expiry is None:raise StockError('Укажите срок годности выпуска')
        p.update(from_warehouse_id=source,to_warehouse_id=target,batch_count=batches,actual_output=out,
            expires_on=expiry.isoformat(),ingredients=parse_ingredients(data.get('ingredients')))
    digest=hashlib.sha256(json.dumps(dict(type=kind,id=ident,payload=p),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,p


def prior(key,digest,actor_id):
    op=ProductionOperation.query.filter_by(request_key=key).one_or_none()
    if not op:return None
    if op.actor_id!=actor_id or op.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    result=dict(op.result);db.session.rollback();return jsonify(**result,replayed=True)


def lock_catalog():
    # Serialize graph edits globally; creation is lazily supported for test DBs
    # built with create_all (the migration normally seeds this one row).
    if ProductionCatalogLock.query.filter_by(id=1).update({ProductionCatalogLock.revision:ProductionCatalogLock.revision},synchronize_session=False)!=1:
        db.session.add(ProductionCatalogLock(id=1));db.session.flush()


def prevent_cycle(output,ingredients):
    # Iterative graph traversal (no unbounded recursion). Historical cards are
    # intentionally excluded from the graph of current production recipes.
    graph={c.output_product_id:{l.product_id for l in c.ingredients} for c in ProductionCard.query.filter_by(status='published')}
    graph[output]=set(ingredients)
    queue=list(graph[output]);seen=set()
    while queue:
        pid=queue.pop()
        if pid==output:raise StockError('Циклический состав: полуфабрикат не может зависеть от самого себя через другие карты',409)
        if pid in seen:continue
        seen.add(pid);queue.extend(graph.get(pid,()))


def retire(card,who,reason):
    card.status='retired';card.retired_at=now_utc();card.retired_by_id=who.id;card.retired_by_name=who.username;card.retired_reason=reason


def publish(p,who):
    pid=p['output_product_id'];ids=[l['product_id'] for l in p['ingredients']]
    _,products,_=lock_refs(None,None,None,[pid,*ids])
    old=published(pid)
    if (old.id if old else None)!=p['expected_published_id']:raise StockError('Действующая техкарта изменилась. Обновите список.',409)
    prevent_cycle(pid,ids)
    last=db.session.query(func.max(ProductionCard.version)).filter_by(output_product_id=pid).scalar() or 0
    if last==MAX_INT:raise StockError('Достигнут предел версий',409)
    out=products[pid];ticks,_=quantity(out.base_unit,out.base_unit,p['output_quantity'])
    lines=[]
    for item in p['ingredients']:
        prod=products[item['product_id']];n,_=quantity(prod.base_unit,prod.base_unit,item['quantity'])
        lines.append(ProductionIngredient(product_id=prod.id,sku=prod.sku,name=prod.name,base_unit=prod.base_unit,quantity_base=n))
    if old:retire(old,who,p['reason']);db.session.flush()
    c=ProductionCard(output_product_id=pid,output_sku=out.sku,output_name=out.name,output_unit=out.base_unit,output_base=ticks,
        version=last+1,instructions=p['instructions'],published_by_id=who.id,published_by_name=who.username,reason=p['reason'])
    c.ingredients=lines;db.session.add(c);db.session.flush()
    return c


def existing_card(ident):
    card=db.session.get(ProductionCard,ident,populate_existing=True)
    if not card:raise StockError('Техкарта не найдена',404)
    return card


def post(card,p,who,key,digest):
    source,target=p['from_warehouse_id'],p['to_warehouse_id']
    ids={l.product_id for l in card.ingredients}
    if ids!={l['product_id'] for l in p['ingredients']}:raise StockError('Фактические ингредиенты должны совпадать с составом утверждённой карты')
    warehouses,products,_=lock_refs(source,target,None,[card.output_product_id,*ids])
    # Publishing/retiring takes the same output product lock before card state
    # changes. Refresh after that lock, not the pre-lock snapshot.
    card=existing_card(card.id)
    if card.status!='published':raise StockError('Техкарта уже не действует. Выберите актуальную версию.',409)
    if card.output_product_id in ids or not ids:raise StockError('Некорректный состав',409)
    out=products[card.output_product_id]
    if out.base_unit!=card.output_unit:raise StockError('Единица выпуска изменилась',409)
    actual,_=quantity(out.base_unit,out.base_unit,p['actual_output'])
    planned=card.output_base*p['batch_count']
    if planned>MAX_BASE:raise StockError('Нормативный выход превышает предел')
    when=now_utc();today=business_date(when);expiry=lot_date(p['expires_on'])
    if expiry<today:raise StockError('Срок годности выпуска не может быть в прошлом')
    norms={l.product_id:l for l in card.ingredients};input_lines=[]
    for item in p['ingredients']:
        prod=products[item['product_id']];norm=norms[prod.id]
        if prod.base_unit!=norm.base_unit or norm.quantity_base*p['batch_count']>MAX_BASE:
            raise StockError('Единица или норматив ингредиента некорректны',409)
        ticks,_=quantity(prod.base_unit,prod.base_unit,item['quantity'])
        _,before,_=balance_state(source,prod.id)
        try:usable=available_for_use(source,prod.id,before,when,prod.expiry_required)
        except CostError as exc:raise StockError(str(exc),409) from exc
        if usable<ticks:raise StockError(f'Недостаточно пригодного остатка: {prod.name} (доступно {display(prod.base_unit,usable)} {prod.base_unit})',409)
        input_lines.append(StockDocumentLine(product_id=prod.id,sku=prod.sku,name=prod.name,base_unit=prod.base_unit,
            input_unit=prod.base_unit,input_quantity=display(prod.base_unit,ticks),quantity_base=ticks,delta_base=-ticks))
    _,available,_=balance_state(target,out.id)
    if available+actual>MAX_BASE:raise StockError('Превышен допустимый остаток выпуска',409)
    number='PR-'+uuid.uuid4().hex[:15].upper()
    output_line=StockDocumentLine(product_id=out.id,sku=out.sku,name=out.name,base_unit=out.base_unit,
        input_unit=out.base_unit,input_quantity=display(out.base_unit,actual),quantity_base=actual,delta_base=actual,
        batch_code=number,manufactured_on=today,expires_on=expiry)
    doc=StockDocument(number=number,doc_type='production',origin='production',status='posted',
        from_warehouse_id=source,from_warehouse_name=warehouses[source].name,to_warehouse_id=target,to_warehouse_name=warehouses[target].name,
        reason=p['reason'],reference=f'Техкарта производства №{card.id}, версия {card.version}',revision=1,
        created_at=when,created_by_id=who.id,created_by_name=who.username,posted_at=when,posted_by_id=who.id,posted_by_name=who.username)
    doc.lines=[*input_lines,output_line];db.session.add(doc);db.session.flush()
    known=0;complete=True
    for line in input_lines:
        movement,_=apply_delta(doc,line,source,warehouses[source].name,-line.quantity_base,who,when)
        known+=movement.known_cost_kopecks;complete=complete and movement.cost_kopecks is not None
    if known>MAX_SAFE:raise StockError('Стоимость выпуска превышает допустимый предел',409)
    total=known if complete else None
    apply_delta(doc,output_line,target,warehouses[target].name,actual,who,when,incoming=[dict(quantity=actual,cost=total)])
    run=ProductionRun(card_id=card.id,document_id=doc.id,batch_count=p['batch_count'],planned_output_base=planned,
        actual_output_base=actual,known_input_cost_kopecks=known,actual_cost_kopecks=total)
    db.session.add(run);db.session.flush()
    db.session.add(StockOperation(request_key=key,request_digest=digest,document_id=doc.id,actor_id=who.id,actor_name=who.username,
        operation_type='post',reason=p['reason'],detail=dict(after=document_dict(doc,True),production_run_id=run.id),
        result=dict(document_id=doc.id)))
    return run


def operate(kind,ident=None):
    who=current_staff();actor_id=who.id;key=digest=None
    try:
        key,digest,p=parse(kind,ident)
        found=prior(key,digest,actor_id)
        if found is not None:return found
        run=None
        if kind in ('publish','retire'):
            lock_catalog()
            found=prior(key,digest,actor_id)
            if found is not None:return found
        if kind=='publish':card=publish(p,who)
        elif kind=='retire':
            card=existing_card(ident)
            if lock(StockProduct,card.output_product_id) is None:raise StockError('Товар не найден',404)
            card=existing_card(card.id)
            if card.status!='published':raise StockError('Техкарта уже снята',409)
            retire(card,who,p['reason'])
        else:
            card=existing_card(ident);run=post(card,p,who,key,digest)
        result=dict(card_id=card.id)
        if run is not None:result.update(run_id=run.id,document_id=run.document_id)
        db.session.add(ProductionOperation(request_key=key,request_digest=digest,actor_id=actor_id,actor_name=who.username,
            card_id=card.id,run_id=run.id if run else None,operation_type=kind,reason=p['reason'],result=result))
        db.session.commit();return jsonify(**result,replayed=False)
    except (StockError,IntegrityError) as exc:
        db.session.rollback()
        if key is not None:
            found=prior(key,digest,actor_id)
            if found is not None:return found
        return error(str(exc),exc.status) if isinstance(exc,StockError) else error('Состояние изменилось. Обновите данные и повторите операцию.',409)


@bp.post('/api/production/cards')
@staff_required(*MANAGEMENT)
def publish_card():return operate('publish')


@bp.post('/api/production/cards/<int:ident>/retire')
@staff_required(*MANAGEMENT)
def retire_card(ident):return operate('retire',ident)


@bp.post('/api/production/cards/<int:ident>/post')
@staff_required(*MANAGEMENT)
def post_run(ident):return operate('post',ident)


def init_production(app):app.register_blueprint(bp)
