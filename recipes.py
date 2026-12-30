"""Versioned per-portion technological cards and transactional production writeoffs.
Checkout snapshots the published recipe; stock is consumed only on the first
confirmed -> cooking transition, as part of the same order transaction.
"""
import hashlib
import json
import uuid
from collections import defaultdict

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from models import db, MenuItem, utc_iso
from pos import valid_id, now_utc
from staff import current_staff, staff_required
from stock import (StockError, MAX_INT, MAX_BASE, UNIT_LABELS, integer, printable, decimal_string,
    quantity, display, product_dict, master_dict, lock, lock_refs, balance_state, apply_delta, document_dict)
from stock_models import StockWarehouse, StockProduct, StockDocument, StockDocumentLine, StockOperation
from recipe_models import RecipeVersion, RecipeCoveredOption, RecipeIngredient, OrderItemRecipeIngredient, RecipeConsumption, RecipeOperation
from cost_engine import split_food_cost, available_for_use, CostError
from cost_models import MAX_SAFE

bp=Blueprint('recipes',__name__)
MANAGEMENT=('admin','manager')
READ_ROLES=(*MANAGEMENT,'kitchen','warehouse')


def error(message,status=400):db.session.rollback();return jsonify(error=message),status


def body():
    data=request.get_json(silent=True) if request.is_json else None
    if not isinstance(data,dict):raise StockError('Ожидается JSON-объект')
    return data


def active_options(menu):
    return {option.id:dict(id=option.id,name=option.name,group_name=group.name)
            for group in menu.modifier_groups for option in group.options if option.active}


def published(menu_id):return RecipeVersion.query.filter_by(menu_item_id=menu_id,status='published').one_or_none()


def recipe_dict(recipe,full=False):
    data=dict(id=recipe.id,menu_item_id=recipe.menu_item_id,menu_item_name=recipe.menu_item_name,
        version_number=recipe.version_number,status=recipe.status,warehouse_id=recipe.warehouse_id,warehouse_name=recipe.warehouse_name,
        output_label=recipe.output_label,instructions=recipe.instructions,revision=recipe.revision,created_at=utc_iso(recipe.created_at),created_by=recipe.created_by_name,
        published_at=utc_iso(recipe.published_at),published_by=recipe.published_by_name,retired_at=utc_iso(recipe.retired_at),retired_by=recipe.retired_by_name,
        retired_reason=recipe.retired_reason,ingredient_count=len(recipe.ingredients))
    if full:
        data['ingredients']=[dict(id=l.id,product_id=l.product_id,sku=l.sku,name=l.name,base_unit=l.base_unit,unit=l.input_unit,
            gross=l.gross_input,net=l.net_input,gross_base=display(l.base_unit,l.gross_base),net_base=display(l.base_unit,l.net_base),modifier_option_id=l.modifier_option_id) for l in recipe.ingredients]
        data['covered_options']=[dict(id=o.option_id,name=o.name,group_name=o.group_name) for o in recipe.covered_options]
    return data


@bp.get('/recipes')
@staff_required(*READ_ROLES)
def recipes_page():return render_template('recipes.html')


@bp.get('/api/recipes/catalog')
@staff_required(*READ_ROLES)
def catalog():
    active={r.menu_item_id:r for r in RecipeVersion.query.filter_by(status='published').all()}
    menus=[]
    for menu in MenuItem.query.order_by(MenuItem.name,MenuItem.id):
        current=active.get(menu.id);options=active_options(menu)
        menus.append(dict(id=menu.id,name=menu.name,published_recipe_id=current.id if current else None,
            published_version=current.version_number if current else None,modifier_options=list(options.values()),
            coverage_current=bool(current and {o.option_id for o in current.covered_options}==set(options))))
    return jsonify(menu_items=menus,products=[product_dict(p) for p in StockProduct.query.order_by(StockProduct.name,StockProduct.sku)],
                   warehouses=[master_dict(w) for w in StockWarehouse.query.order_by(StockWarehouse.name_key)])


@bp.get('/api/recipes/versions')
@staff_required(*READ_ROLES)
def versions():
    raw=request.args.get('menu_item_id','')
    if not raw.isascii() or not raw.isdigit() or len(raw)>10 or not valid_id(int(raw)):return error('Выберите блюдо')
    menu_id=int(raw)
    if db.session.get(MenuItem,menu_id) is None:return error('Блюдо не найдено',404)
    return jsonify(versions=[recipe_dict(r) for r in RecipeVersion.query.filter_by(menu_item_id=menu_id).order_by(RecipeVersion.version_number.desc())])


@bp.get('/api/recipes/versions/<int:ident>')
@staff_required(*READ_ROLES)
def detail(ident):
    recipe=db.session.get(RecipeVersion,ident) if valid_id(ident) else None
    if recipe is None:return error('Техкарта не найдена',404)
    operations=RecipeOperation.query.filter(or_(RecipeOperation.version_id==ident,RecipeOperation.related_version_id==ident)).order_by(RecipeOperation.id.desc()).all()
    return jsonify(recipe=recipe_dict(recipe,True),operations=[op.to_dict() for op in operations])


def instructions_text(value):
    if not isinstance(value,str):raise StockError('Технология должна быть текстом')
    value=value.replace('\r\n','\n').strip()
    if len(value)>4000 or any(not c.isprintable() and c not in '\n\t' for c in value):raise StockError('Технология: до 4000 печатных символов и переносов строк')
    return value


def parse_card(data):
    menu_id=data.get('menu_item_id');warehouse=data.get('warehouse_id')
    if not valid_id(menu_id) or not valid_id(warehouse):raise StockError('Укажите блюдо и склад приготовления')
    covered=data.get('covered_option_ids',[])
    if not isinstance(covered,list) or len(covered)>300 or any(not valid_id(x) for x in covered) or len(set(covered))!=len(covered):
        raise StockError('Некорректный список учтённых вариантов')
    raw=data.get('ingredients')
    if not isinstance(raw,list) or not 1<=len(raw)<=100:raise StockError('Укажите от 1 до 100 ингредиентов')
    ingredients=[];seen=set();has_base=False
    for line in raw:
        if not isinstance(line,dict) or not valid_id(line.get('product_id')) or not isinstance(line.get('unit'),str) or line['unit'] not in UNIT_LABELS:
            raise StockError('Выберите товар и единицу измерения')
        option=line.get('modifier_option_id')
        if option is not None and (not valid_id(option) or option not in covered):raise StockError('Сначала отметьте этот вариант как учтённый')
        key=(option or 0,line['product_id'])
        if key in seen:raise StockError('Товар не должен повторяться в одном составе')
        seen.add(key);has_base=has_base or option is None
        _,gross=decimal_string(line.get('gross'));_,net=decimal_string(line.get('net'))
        ingredients.append(dict(product_id=line['product_id'],unit=line['unit'],gross=gross,net=net,modifier_option_id=option))
    if not has_base:raise StockError('Добавьте хотя бы один базовый ингредиент')
    return dict(menu_item_id=menu_id,warehouse_id=warehouse,output_label=printable(data.get('output_label',''),120,False),
        instructions=instructions_text(data.get('instructions','')),covered_option_ids=sorted(covered),ingredients=sorted(ingredients,key=lambda x:(x['modifier_option_id'] or 0,x['product_id'])))


def operation_key():
    try:
        parsed=uuid.UUID(request.headers.get('Idempotency-Key',''))
        if parsed.version!=4:raise ValueError()
        return str(parsed)
    except (ValueError,AttributeError):raise StockError('Требуется ключ операции UUID v4')


def parse_operation(kind,ident,data,key):
    if ident is not None and not valid_id(ident):raise StockError('Техкарта не найдена',404)
    payload={'reason':printable(data.get('reason'),200)}
    if kind!='create':
        if not integer(data.get('revision')):raise StockError('Требуется актуальная версия техкарты')
        payload['revision']=data['revision']
    if kind in ('create','edit'):payload.update(parse_card(data))
    if kind=='publish':
        if 'expected_published_id' not in data or (data['expected_published_id'] is not None and not valid_id(data['expected_published_id'])):
            raise StockError('Укажите текущую опубликованную версию или её отсутствие')
        payload['expected_published_id']=data['expected_published_id']
    digest=hashlib.sha256(json.dumps({'type':kind,'id':ident,'payload':payload},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return key,digest,payload


def operation_receipt(key,kind,recipe_id,audit):
    # The immutable journal snapshot describes the original result, even if a
    # later operation edited/published/retired that version. Legacy journal
    # results contained only recipe_id; their audited after already has context.
    after=audit.get('after') if isinstance(audit,dict) else None
    if not isinstance(after,dict) or after.get('id')!=recipe_id or not valid_id(after.get('menu_item_id')) or not integer(after.get('revision')) or after.get('status') not in ('draft','published','retired','void'):
        return None
    return dict(recipe_id=recipe_id,request_key=key,operation=kind,menu_item_id=after['menu_item_id'],revision=after['revision'],status=after['status'])


def prior(key,digest,actor_id):
    op=RecipeOperation.query.filter_by(request_key=key).one_or_none()
    if op is None:return None
    if op.actor_id!=actor_id or op.request_digest!=digest:return error('Ключ уже использован для другой операции',409)
    result=operation_receipt(op.request_key,op.operation_type,op.version_id,op.detail)
    db.session.rollback()
    if result is None:return error('Не удалось подтвердить операцию по журналу. Требуется сверка.',503)
    return jsonify(**result,replayed=True)


def rejected_operation(message,status,key,kind,ident,menu_id,revision):
    # The caller rolled back and looked up this exact key again. A key whose
    # operation exists/conflicts is handled by prior(), not as a safe rejection.
    if key and valid_id(menu_id) and (kind=='create' or (valid_id(ident) and integer(revision))) and status in (400,404,409,413,422):
        db.session.rollback()
        return jsonify(error=message,code='recipe_not_committed',request_key=key,operation=kind,recipe_id=ident,menu_item_id=menu_id,expected_revision=revision),status
    return error(message,status)


def lock_menu(menu_id):
    # Checkout and modifier configuration lock this same dish row. Publish is
    # serialized against an order choosing its exact version and options.
    if not valid_id(menu_id):return None
    if MenuItem.query.filter_by(id=menu_id).update({MenuItem.catalog_revision:MenuItem.catalog_revision},synchronize_session=False)!=1:return None
    return db.session.get(MenuItem,menu_id,populate_existing=True)


def card_values(menu,data):
    options=active_options(menu)
    if not set(data['covered_option_ids'])<=set(options):raise StockError('Варианты блюда изменились. Обновите список модификаторов.',409)
    warehouses,products,_=lock_refs(None,data['warehouse_id'],None,{l['product_id'] for l in data['ingredients']})
    warehouse=warehouses[data['warehouse_id']];ingredients=[]
    for line in data['ingredients']:
        product=products[line['product_id']];gross,gross_text=quantity(product.base_unit,line['unit'],line['gross']);net,net_text=quantity(product.base_unit,line['unit'],line['net'],True)
        if net>gross:raise StockError(f'Нетто не может превышать брутто: {product.name}')
        ingredients.append(RecipeIngredient(product_id=product.id,sku=product.sku,name=product.name,base_unit=product.base_unit,input_unit=line['unit'],
            gross_input=gross_text,net_input=net_text,gross_base=gross,net_base=net,modifier_option_id=line['modifier_option_id'],scope_key=line['modifier_option_id'] or 0))
    covered=[RecipeCoveredOption(option_id=i,name=options[i]['name'],group_name=options[i]['group_name']) for i in data['covered_option_ids']]
    return dict(menu_item_name=menu.name,warehouse_id=warehouse.id,warehouse_name=warehouse.name,output_label=data['output_label'],instructions=data['instructions']),ingredients,covered


def retire(recipe,who,reason,kind='retired'):
    if recipe.revision==MAX_INT:raise StockError('Достигнут предел версий',409)
    recipe.status=kind;recipe.retired_at=now_utc();recipe.retired_by_id=who.id;recipe.retired_by_name=who.username;recipe.retired_reason=reason;recipe.revision+=1


def run(kind,ident=None):
    who=current_staff();actor_id=who.id;key=digest=menu_id=revision=None
    try:
        raw=body();key=operation_key()
        initial=None
        if kind=='create':menu_id=raw.get('menu_item_id') if valid_id(raw.get('menu_item_id')) else None
        elif valid_id(ident):
            initial=db.session.get(RecipeVersion,ident)
            menu_id=initial.menu_item_id if initial else None
            revision=raw.get('revision') if integer(raw.get('revision')) else None
        key,digest,data=parse_operation(kind,ident,raw,key);existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        related=None
        if kind=='create':menu_id=data['menu_item_id']
        elif not initial:raise StockError('Техкарта не найдена',404)
        menu=lock_menu(menu_id);existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        if not menu:raise StockError('Блюдо не найдено',404)
        if kind=='create':
            values,lines,covered=card_values(menu,data)
            last=db.session.query(func.max(RecipeVersion.version_number)).filter_by(menu_item_id=menu_id).scalar() or 0
            if last==MAX_INT:raise StockError('Достигнут предел версий блюда',409)
            recipe=RecipeVersion(menu_item_id=menu_id,version_number=last+1,created_by_id=who.id,created_by_name=who.username,**values)
            recipe.ingredients=lines;recipe.covered_options=covered;db.session.add(recipe);db.session.flush();audit={'after':recipe_dict(recipe,True)}
        else:
            recipe=lock(RecipeVersion,ident)
            if not recipe or recipe.menu_item_id!=menu_id:raise StockError('Техкарта не найдена',404)
            if recipe.revision!=data['revision'] or recipe.revision==MAX_INT:raise StockError('Техкарта уже изменилась. Обновите экран.',409)
            before=recipe_dict(recipe,True)
            if kind in ('edit','publish','void') and recipe.status!='draft':raise StockError('Опубликованная или архивная версия неизменяема. Создайте новый черновик.',409)
            if kind=='edit':
                if data['menu_item_id']!=menu_id:raise StockError('Нельзя перенести техкарту к другому блюду',409)
                values,lines,covered=card_values(menu,data)
                recipe.ingredients.clear();recipe.covered_options.clear();db.session.flush()
                for name,value in values.items():setattr(recipe,name,value)
                recipe.ingredients=lines;recipe.covered_options=covered;recipe.revision+=1;db.session.flush()
            elif kind=='publish':
                options=active_options(menu)
                if {o.option_id for o in recipe.covered_options}!=set(options):raise StockError('Подтвердите состав каждого активного варианта, включая варианты без дополнительных продуктов.',409)
                if not any(l.modifier_option_id is None for l in recipe.ingredients):raise StockError('Нет базовых ингредиентов',409)
                _,products,_=lock_refs(None,recipe.warehouse_id,None,{l.product_id for l in recipe.ingredients})
                if any(l.base_unit!=products[l.product_id].base_unit for l in recipe.ingredients):raise StockError('Единицы ингредиентов изменились. Проверьте техкарту.',409)
                current=published(menu_id)
                if (current.id if current else None)!=data['expected_published_id']:raise StockError('Действующая версия изменилась. Обновите техкарты.',409)
                last_published=db.session.query(func.max(RecipeVersion.version_number)).filter(RecipeVersion.menu_item_id==menu_id,RecipeVersion.published_at.is_not(None)).scalar() or 0
                if recipe.version_number<=last_published:raise StockError('Эта версия старше уже опубликованной. Создайте новую версию из её состава.',409)
                if current:
                    related=current.id;retire(current,who,data['reason']);db.session.flush()
                recipe.status='published';recipe.published_at=now_utc();recipe.published_by_id=who.id;recipe.published_by_name=who.username;recipe.revision+=1
            elif kind=='retire':
                if recipe.status!='published':raise StockError('Можно снять только действующую техкарту',409)
                retire(recipe,who,data['reason'])
            else:retire(recipe,who,data['reason'],'void')
            audit={'before':before,'after':recipe_dict(recipe,True)}
            if related:audit['retired_recipe_id']=related
        result=operation_receipt(key,kind,recipe.id,audit)
        if result is None:raise StockError('Не удалось подтвердить снимок операции.',503)
        db.session.add(RecipeOperation(request_key=key,request_digest=digest,version_id=recipe.id,related_version_id=related,actor_id=actor_id,
            actor_name=who.username,operation_type=kind,reason=data['reason'],detail=audit,result=result))
        db.session.commit();return jsonify(**result,replayed=False)
    except StockError as exc:
        db.session.rollback()
        if key is not None:
            existing=prior(key,digest,actor_id)
            if existing is not None:return existing
        return rejected_operation(str(exc),exc.status,key,kind,ident,menu_id,revision)
    except IntegrityError:
        db.session.rollback();existing=prior(key,digest,actor_id)
        if existing is not None:return existing
        return rejected_operation('Техкарта изменилась. Обновите данные и повторите операцию.',409,key,kind,ident,menu_id,revision)


@bp.post('/api/recipes/versions')
@staff_required(*MANAGEMENT)
def create():return run('create')


@bp.post('/api/recipes/versions/<int:ident>/edit')
@staff_required(*MANAGEMENT)
def edit(ident):return run('edit',ident)


@bp.post('/api/recipes/versions/<int:ident>/publish')
@staff_required(*MANAGEMENT)
def publish(ident):return run('publish',ident)


@bp.post('/api/recipes/versions/<int:ident>/retire')
@staff_required(*MANAGEMENT)
def retire_route(ident):return run('retire',ident)


@bp.post('/api/recipes/versions/<int:ident>/void')
@staff_required(*MANAGEMENT)
def void(ident):return run('void',ident)


def recipe_plan(menu,option_ids,portions):
    """Called under checkout's menu lock. Snapshots per-portion aggregate in
    immutable base units. This is intentionally not a reservation of stock."""
    recipe=published(menu.id)
    if not recipe:
        if RecipeVersion.query.filter(RecipeVersion.menu_item_id==menu.id,RecipeVersion.published_at.is_not(None)).first():
            raise ValueError(f'Техкарта блюда «{menu.name}» снята с публикации. Обратитесь к официанту.')
        return None,[]
    chosen=set(option_ids)
    if not chosen<={o.option_id for o in recipe.covered_options}:
        raise ValueError(f'Состав выбранного варианта блюда «{menu.name}» не утверждён. Обратитесь к официанту.')
    totals={}
    for ingredient in recipe.ingredients:
        if ingredient.modifier_option_id is not None and ingredient.modifier_option_id not in chosen:continue
        row=totals.setdefault(ingredient.product_id,dict(product_id=ingredient.product_id,sku=ingredient.sku,name=ingredient.name,base_unit=ingredient.base_unit,gross_base=0,net_base=0))
        row['gross_base']+=ingredient.gross_base;row['net_base']+=ingredient.net_base
    if not totals or any(row['gross_base']*portions>MAX_BASE for row in totals.values()):raise ValueError(f'Техкарта блюда «{menu.name}» требует сверки.')
    warehouse=db.session.get(StockWarehouse,recipe.warehouse_id)
    products=StockProduct.query.filter(StockProduct.id.in_(totals),StockProduct.active.is_(True)).all()
    if not warehouse or not warehouse.active or len(products)!=len(totals):raise ValueError(f'Склад или ингредиенты блюда «{menu.name}» недоступны. Обратитесь к официанту.')
    return recipe.id,list(totals.values())


def assign_snapshot(item,recipe_id,rows):
    item.recipe_version_id=recipe_id;item.recipe_state='planned' if recipe_id is not None else 'missing'
    item.recipe_ingredients=[OrderItemRecipeIngredient(**row) for row in rows]


def copy_snapshot(source,target):
    """A portion split never re-reads current recipes or repeats consumption.
    Already prepared portions share the single original production document."""
    target.recipe_version_id=source.recipe_version_id;target.recipe_state=source.recipe_state
    target.consumption_document_id=source.consumption_document_id
    target.recipe_ingredients=[OrderItemRecipeIngredient(product_id=l.product_id,sku=l.sku,name=l.name,base_unit=l.base_unit,gross_base=l.gross_base,net_base=l.net_base) for l in source.recipe_ingredients]
    split_food_cost(source,target)


def consume_before_start(order,items,who,when):
    planned=[item for item in items if item.status=='confirmed' and item.recipe_state=='planned']
    if not planned:return
    demand=defaultdict(int);warehouse_names={};product_names={};recipe_by_item={};product_ids=set()
    for item in planned:
        recipe=item.recipe_version
        if not recipe or not item.recipe_ingredients or not integer(item.quantity,1,100):raise StockError('Состав позиции требует ручной сверки',409)
        recipe_by_item[item.id]=recipe;warehouse_names[recipe.warehouse_id]=recipe.warehouse_name
        for ingredient in item.recipe_ingredients:
            product_ids.add(ingredient.product_id);product_names[ingredient.product_id]=ingredient.name
            demand[(recipe.warehouse_id,ingredient.product_id)]+=ingredient.gross_base*item.quantity
    # Across a whole-order shortcut, lock ALL warehouses first in stable order,
    # then ALL products. This matches stock posting and avoids inter-line races.
    warehouses={i:lock(StockWarehouse,i) for i in sorted(warehouse_names)}
    products={i:lock(StockProduct,i) for i in sorted(product_ids)}
    if any(w is None or not w.active for w in warehouses.values()):raise StockError('Склад приготовления отключён. Обратитесь к менеджеру.',409)
    if any(p is None or not p.active for p in products.values()):raise StockError('Ингредиент отключён. Обратитесь к менеджеру.',409)
    for (wid,pid),required in sorted(demand.items()):
        _,on_hand,_=balance_state(wid,pid);base=products[pid].base_unit
        if required>on_hand:
            raise StockError(f'Недостаточный остаток: {product_names[pid]}, {warehouse_names[wid]}. Нужно {display(base,required)} {UNIT_LABELS[base]}, есть {display(base,on_hand)}. Приготовление не начато.',409)
        try:available=available_for_use(wid,pid,on_hand,when,products[pid].expiry_required)
        except CostError as exc:raise StockError(str(exc),409) from exc
        if required>available:
            raise StockError(f'Недостаточно пригодного остатка: {product_names[pid]}, {warehouse_names[wid]}. Просроченные партии и партии без обязательного срока исключены. Приготовление не начато.',409)
    for item in planned:
        recipe=recipe_by_item[item.id]
        doc=StockDocument(number='AUTO-'+uuid.uuid4().hex[:12].upper(),doc_type='writeoff',origin='recipe',status='posted',
            from_warehouse_id=recipe.warehouse_id,from_warehouse_name=recipe.warehouse_name,
            reference=f'Заказ {order.order_number} / позиция {item.id}',reason=f'Приготовление по техкарте №{recipe.version_number}',
            revision=1,created_at=when,created_by_id=who.id,created_by_name=who.username,posted_at=when,posted_by_id=who.id,posted_by_name=who.username)
        doc.lines=[]
        for ingredient in item.recipe_ingredients:
            if products[ingredient.product_id].base_unit!=ingredient.base_unit:raise StockError('Единица ингредиента требует ручной сверки',409)
            ticks=ingredient.gross_base*item.quantity
            doc.lines.append(StockDocumentLine(product_id=ingredient.product_id,sku=ingredient.sku,name=ingredient.name,base_unit=ingredient.base_unit,
                input_unit=ingredient.base_unit,input_quantity=display(ingredient.base_unit,ticks),quantity_base=ticks,delta_base=-ticks))
        db.session.add(doc);db.session.flush()
        priced=[]
        for line in doc.lines:
            movement,_=apply_delta(doc,line,recipe.warehouse_id,recipe.warehouse_name,-line.quantity_base,who,when)
            priced.append(movement)
        known=sum(m.known_cost_kopecks for m in priced)
        if known>MAX_SAFE:raise StockError('Себестоимость позиции превышает допустимый предел',409)
        actual=known if all(m.cost_kopecks is not None for m in priced) else None
        item.recipe_state='consumed';item.consumption_document_id=doc.id
        item.actual_food_cost_kopecks=actual;item.known_food_cost_kopecks=known
        db.session.add(RecipeConsumption(origin_item_id=item.id,order_id=order.id,recipe_version_id=recipe.id,stock_document_id=doc.id,portion_count=item.quantity,actor_id=who.id,created_at=when,actual_cost_kopecks=actual,known_cost_kopecks=known))
        digest=hashlib.sha256(f'recipe:{item.id}:{recipe.id}'.encode()).hexdigest()
        db.session.add(StockOperation(request_key=str(uuid.uuid4()),request_digest=digest,document_id=doc.id,actor_id=who.id,actor_name=who.username,
            operation_type='post',reason='Автосписание при начале приготовления',detail=dict(movement_count=len(doc.lines),order_id=order.id,order_item_id=item.id,recipe_version_id=recipe.id,portion_count=item.quantity,actual_cost_kopecks=actual,known_cost_kopecks=known,after=document_dict(doc,True)),result={'document_id':doc.id},created_at=when))
    # The caller commits stock, consumption records and kitchen states together.


def init_recipes(app):app.register_blueprint(bp)
