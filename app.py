import os
import hashlib
import json
import secrets
import string
import uuid
import re
import warnings
from pathlib import Path
from datetime import datetime, timedelta, timezone
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash, send_file, send_from_directory, abort, g
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect, CSRFError
from werkzeug.exceptions import BadRequest
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from PIL import Image, ImageOps, UnidentifiedImageError
from config import Config
from models import db, Category, MenuItem, Order, OrderItem, GameSession, HelpRequest, StaffUser, OrderEvent, OrderItemModifier, CashMovement
from staff import authenticate, current_staff, guest_scope, home_endpoint, init_staff, staff_required, register_login_attempt, OPERATIONS, create_staff_session, revoke_staff_session
from security import configure_production, production_errors, same_origin_write, public_allowed, guest_cookie_scope
from urllib.parse import urlsplit
import click
from pos import POS_ROLES, init_pos, guest_order_context, guest_table_context, lock_open_visit
from reservations import init_reservations
from courses import init_courses
from kds import init_kds, change_status, resolve_modifiers
from bills import init_bills, lock_order, integer as financial_integer
from cash import init_cash, attach_sale, CashError, open_shift_summaries
from payments import (init_payments, recorded_orders_for_period, period_refunds, period_channel_totals,
                      accounting_period, reporting_local, order_payment_projections)
from stock import init_stock
from batch_routes import init_batches
from recipes import init_recipes, recipe_plan, assign_snapshot
from costs import init_costs
from production import init_production
from purchases import init_purchases
from planning import init_planning
from losses import init_losses
from workspace import init_workspace
from developer_feedback import init_developer_feedback
from personnel import init_personnel
from suppliers import init_suppliers
from supplier_settlements import init_supplier_settlements
CAMERAS = []
if Config.ENABLE_CAMERA_VIEW and os.getenv('DISABLE_CAMERAS','').lower() not in ('1','true','yes'):
    try:
        from cameras_config import CAMERAS
    except ModuleNotFoundError as exc:
        if exc.name != 'cameras_config': raise
from sqlalchemy import func, extract, event
import csv
import io
from openpyxl import Workbook
from printer import print_receipt, print_kitchen_order


app = Flask(__name__)
app.config.from_object(Config)
configure_production(app)
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
try: ZoneInfo(app.config['RESTAURANT_TIMEZONE'])
except ZoneInfoNotFoundError as exc: raise RuntimeError('Некорректная RESTAURANT_TIMEZONE; укажите часовой пояс IANA') from exc
db.init_app(app)
# The schema deliberately stores naive UTC timestamps. PostgreSQL casts
# TIMESTAMPTZ values (including CURRENT_TIMESTAMP in migrations) to its
# session zone when inserting into TIMESTAMP WITHOUT TIME ZONE. Enforce UTC
# per app connection without touching server/database global settings.
with app.app_context():
    if db.engine.dialect.name=='postgresql':
        @event.listens_for(db.engine,'connect',insert=True)
        def postgres_utc(connection, _):
            previous=connection.autocommit
            connection.autocommit=True
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET TIME ZONE 'UTC'")
            finally:
                connection.autocommit=previous
migrate = Migrate(app, db)
@app.before_request
def request_security():
    g.csp_nonce=secrets.token_urlsafe(24)
    if request.method not in ('GET','HEAD','OPTIONS','TRACE'):
        if not same_origin_write():
            return jsonify(error='Запрос с другого адреса сайта запрещён'),403
        # Flask 3.1 exposes request.max_content_length as a read-only
        # property. Enforce the smaller per-endpoint limits explicitly.
        request_size = request.content_length
        if request.path.startswith('/api/game/'):
            max_request_size = 1024
        elif request.path == '/developer-feedback':
            max_request_size = 65536
            if request_size is None:
                return 'Слишком большой или неопределённый размер запроса.', 413
        elif request.path in ('/admin/login','/kiosk/pos'):
            max_request_size = 8192
        elif request.path.startswith('/api/'):
            max_request_size = 131072
        else:
            max_request_size = None
        if request_size is not None and max_request_size is not None and request_size > max_request_size:
            return jsonify(error='Слишком большой запрос'), 413


@app.context_processor
def security_template_helpers():
    return dict(csp_nonce=g.get('csp_nonce',''), menu_image_url=menu_image_url)


csrf = CSRFProtect(app)
init_staff(app)
app.permanent_session_lifetime = timedelta(hours=12)
if not os.environ.get('SECRET_KEY'):
    app.logger.warning('Set a stable SECRET_KEY before running production workers.')

@app.after_request
def response_security(response):
    if request.path.startswith(('/admin','/api','/kitchen','/waiter','/camera','/pos','/kds','/cash','/stock','/recipes','/costs','/production','/purchases','/planning','/losses','/workspace','/developer-feedback','/personnel','/suppliers','/supplier-returns','/supplier-settlements','/payments','/table/join','/kiosk','/healthz')) or request.path == '/menu':
        response.headers['Cache-Control'] = 'no-store'
    if request.path.startswith(('/table/join','/api/table/join','/pos','/api/pos','/kiosk','/api/kiosk')):
        response.headers['X-Robots-Tag']='noindex, nofollow'
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('X-Frame-Options','DENY')
    response.headers.setdefault('Permissions-Policy','camera=(), microphone=(), geolocation=(), payment=()')
    if response.mimetype=='text/html' and 'Content-Security-Policy' not in response.headers:
        # Legacy styles are inline; scripts require strict per-response nonce
        # or locally vendored files. Inline event handlers are prohibited.
        frame_src=g.get('camera_frame_origin') or "'none'"
        response.headers['Content-Security-Policy']=(
            "default-src 'self'; script-src 'self' 'nonce-"+g.get('csp_nonce','')+"'; script-src-attr 'none'; "
            "style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data: blob:; "
            "media-src 'self' blob: data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'; frame-src "+frame_src)
    if app.config.get('PRODUCTION_MODE') and request.is_secure:
        response.headers.setdefault('Strict-Transport-Security','max-age=31536000')
    return response

@app.errorhandler(CSRFError)
def csrf_error(e):
    if request.path.startswith('/api/'):
        return jsonify(error='Сессия устарела. Обновите страницу.'), 400
    return 'Сессия устарела. Обновите страницу и повторите действие.', 400

@app.errorhandler(BadRequest)
def bad_request(e):
    if request.path.startswith('/api/'):
        return jsonify(error=e.description), 400
    return e



os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

@app.cli.command('check-production')
def check_production():
    errors=production_errors(app)
    if errors:raise click.ClickException('; '.join(errors))
    click.echo('Production configuration checks passed (no database writes).')


@app.get('/healthz')
def healthz():
    from sqlalchemy import text
    try:
        db.session.execute(text('SELECT 1'))
        return jsonify(status='ok')
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify(status='unavailable'),503



# ---------- Главные страницы ----------
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/menu')
def menu_page():
    return render_guest_menu(False)


@app.route('/kiosk/guest')
def kiosk_guest():
    return render_guest_menu(True)


def render_guest_menu(kiosk):
    guest_scope()
    categories = Category.query.order_by(Category.order).all()
    def build_tree(cats, parent=None, seen=frozenset(), depth=0):
        if depth>=24:return []
        result = []
        for cat in cats:
            if cat.parent_id == (parent.id if parent else None) and cat.id not in seen:
                cat_data = cat.to_dict()
                # переименовываем в 'dishes', чтобы не конфликтовать с методом словаря
                cat_data['dishes'] = [item.to_dict() for item in cat.items.filter_by(is_available=True, stop_listed=False).order_by(MenuItem.order)]
                cat_data['subcategories'] = build_tree(cats, cat, seen|{cat.id}, depth+1)
                result.append(cat_data)
        return result
    menu_tree = build_tree(categories)

    # A category may have its own dishes as well as nested subcategories.
    # Each non-empty group appears once, with its path distinguishing deeper groups.
    def dish_groups(category, path=()):
        if category['dishes']:
            yield dict(slug=category['slug'], name=' / '.join(path) or category['name'],
                       dishes=category['dishes'])
        for child in category['subcategories']:
            yield from dish_groups(child, (*path, child['name']))

    for category in menu_tree:
        category['dish_groups'] = list(dish_groups(category))
        category['dish_count'] = sum(len(group['dishes']) for group in category['dish_groups'])

    return render_template('menu.html', menu_tree=menu_tree, table_context=guest_table_context(), kiosk=kiosk,
                           allow_unassigned_orders=not kiosk and bool(app.config.get('ALLOW_UNASSIGNED_GUEST_ORDERS')))

# The public arcade and analytics share one allowlist; keep historical game3d
# identifiers so old sessions remain part of the same report.
GAME_CATALOG = {
    'tic_tac_toe': ('tic_tac_toe', 'Крестики-нолики', '⭕', 'Лёгкая', 'Играй вдвоём или против компьютера на одном экране.'),
    'odd_one': ('odd_one', 'Найди лишнее', '🔍', 'Лёгкая', 'Рассмотри карточки и найди ту, которая отличается. Без спешки.'),
    'memory': ('memory_game', 'Найди пару', '🍓', 'Лёгкая', 'Переворачивай карточки и находи одинаковые картинки. Играй в своём темпе.'),
    'stars': ('stars_game', 'Поймай звёздочку', '⭐', 'Лёгкая', 'Нажимай на звёздочку. Простые правила, большой экран и режим без спешки.'),
    'game3d': ('game_3d', 'Трудная дорога Скандика', '🏃', 'Реакция', 'Беги по извилистой дороге, обходи машины, собирай монеты и печати трёх мостов.'),
    'racing': ('racing', 'Гонки', '🏎️', 'Реакция', 'Уклоняйся от соперников и поставь свой рекорд.'),
    '3match': ('match3', 'Три в ряд', '💎', 'Головоломка', 'Меняй соседние самоцветы, собирай цепочки и бонусы.'),
    'saper': ('saper', 'Мухоловка', '🪤', 'Логика', 'Открывай безопасные клетки, помечай ловушки.'),
    'snake': ('snake', 'Змейка', '🐍', 'Реакция', 'Собирай яблоки и не врезайся в хвост.'),
    'tetris': ('tetris', 'Тетрис', '🧩', 'Логика', 'Вращай фигуры и заполняй горизонтальные линии.'),
    'sudoku': ('sudoku', 'Судоку', '🔢', 'Логика', 'Реши головоломку из цифр от 1 до 9.'),
    'maze': ('maze', 'Лабиринт', '🌀', 'Головоломка', 'Проведи шарик к выходу по извилистым дорожкам.'),
}
GAME_ALIASES = {'game-3d': 'game3d'}
# Anonymous play is always available, but even distributed traffic cannot
# allocate more than this many new telemetry records per UTC day.
GAME_DAILY_TELEMETRY_LIMIT = 5000

def game_page(template):
    # Establish the signed guest cookie before any concurrent telemetry calls.
    guest_scope()
    response = app.make_response(render_template(template))
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/games')
def games_page():
    guest_scope()
    response = app.make_response(render_template('games.html', games=GAME_CATALOG))
    response.headers['Cache-Control'] = 'no-store'
    return response

def quiet_activity_page(template):
    response = app.make_response(render_template(template))
    # All narrative, animation and controls are self-contained repository code.
    # No third-party scripts, embedded video players, telemetry or network access.
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; connect-src 'none'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'self'; form-action 'none'"
    )
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/cartoons')
def cartoons_page():
    return quiet_activity_page('cartoons.html')

@app.route('/creative')
def creative():
    return quiet_activity_page('creative.html')

@app.route('/table-cards')
def table_cards():
    return quiet_activity_page('table_cards.html')

@app.route('/kitchen')
@staff_required('admin', 'manager', 'kitchen')
def kitchen_page():
    return render_template('kitchen.html')

# ---------- Игры ----------
@app.route('/tic-tac-toe')
def tic_tac_toe():
    return game_page('tic_tac_toe.html')

@app.route('/odd-one')
def odd_one():
    return game_page('odd_one.html')

@app.route('/memory')
def memory_game():
    return game_page('memory.html')

@app.route('/stars')
def stars_game():
    return game_page('stars.html')

@app.route('/game-3d')
def game_3d():
    response = game_page('game-3d.html')
    # The runner has no form, worker, embeds, remote assets or inline script.
    # Only its same-origin duration API is needed; no scores or money move.
    response.headers['Content-Security-Policy'] = (
        "default-src 'none'; script-src 'self'; script-src-attr 'none'; "
        "style-src 'self'; img-src 'self'; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; worker-src 'none'; "
        "frame-ancestors 'none'; form-action 'none'"
    )
    response.headers['Referrer-Policy']='no-referrer'
    return response

@app.route('/racing')
def racing():
    return game_page('racing.html')

@app.route('/3match')
def match3():
    return game_page('3match.html')

@app.route('/saper')
def saper():
    return game_page('saper.html')

@app.route('/snake')
def snake():
    return game_page('snake.html')

@app.route('/tetris')
def tetris():
    return game_page('tetris.html')

@app.route('/sudoku')
def sudoku():
    return game_page('sudoku.html')

@app.route('/maze')
def maze():
    return game_page('maze.html')

# ---------- Камеры ----------
def validated_cameras():
    if not app.config.get('ENABLE_CAMERA_VIEW'):return []
    result=[]
    for c in CAMERAS:
        if not isinstance(c,dict) or type(c.get('id')) is not int or not isinstance(c.get('name'),str) or not isinstance(c.get('url'),str):continue
        try:
            u=urlsplit(c['url'])
            if u.scheme!='https' or not u.hostname or u.username or u.password or u.fragment or any(ch.isspace() for ch in u.netloc):continue
            if not re.fullmatch(r'[A-Za-z0-9.:-]+',u.hostname):continue
            _=u.port
        except ValueError:continue
        result.append(dict(id=c['id'],name=c['name'],url=c['url'],origin=f'https://{u.netloc}'))
    return result


@app.route('/cameras')
@staff_required('admin','manager')
def cameras_page():
    if not app.config.get('ENABLE_CAMERA_VIEW'):abort(404)
    return render_template('cameras.html', cameras=validated_cameras())

@app.route('/camera/<int:cam_id>')
@staff_required('admin','manager')
def camera_single(cam_id):
    cameras=validated_cameras()
    cam=next((c for c in cameras if c['id']==cam_id),None)
    if not cam:abort(404)
    g.camera_frame_origin=cam['origin']

    # Определяем индексы для навигации
    ids = [c["id"] for c in cameras]
    try:
        idx = ids.index(cam_id)
    except ValueError:
        idx = -1
    prev_id = ids[idx - 1] if idx > 0 else None
    next_id = ids[idx + 1] if idx != -1 and idx < len(ids) - 1 else None

    return render_template('camera_single.html', cam=cam, prev_id=prev_id, next_id=next_id)

# ---------- API для меню ----------
@app.route('/api/categories')
def api_categories():
    categories = Category.query.order_by(Category.order).all()
    result = []
    for cat in categories:
        cat_dict = cat.to_dict()
        cat_dict['items'] = [item.to_dict() for item in cat.items.filter_by(is_available=True, stop_listed=False).order_by(MenuItem.order)]
        result.append(cat_dict)
    return jsonify(result)

# ---------- Orders and fulfillment ----------

def json_object():
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict):
        abort(400, description='Ожидается JSON-объект')
    return data


def order_error(message, status=400):
    return jsonify(error=message), status


def menu_checkout_rejected(message, key, visit_id):
    # Only called after the locked visit's existing-order check and before any
    # order insertion. An ordinary conflict is not proof of a declined checkout.
    if visit_id is None:
        return order_error(message, 409)
    return jsonify(error=message, code='menu_changed', request_key=key, visit_id=visit_id), 409


def parse_order(data, *, allow_courses=False):
    cart = data.get('cart')
    if not isinstance(cart, list) or not 1 <= len(cart) <= 100:
        raise ValueError('Корзина должна содержать от 1 до 100 позиций')
    counts = {}
    dish_counts = {}
    quotes = {}
    for line in cart:
        if not isinstance(line, dict): raise ValueError('Некорректная позиция')
        ident, qty = line.get('id'), line.get('quantity')
        if type(ident) is not int or not 1 <= ident <= 2147483647 or type(qty) is not int or not 1 <= qty <= 100:
            raise ValueError('Некорректное количество или блюдо')
        raw_options = line.get('modifier_ids', [])
        if (not isinstance(raw_options, list) or len(raw_options) > 60 or
            any(type(opt) is not int or not 1 <= opt <= 2147483647 for opt in raw_options) or
            len(set(raw_options)) != len(raw_options)):
            raise ValueError('Некорректные модификаторы')
        course=line.get('course_number',1)
        if type(course) is not int or not 1<=course<=6 or (not allow_courses and course!=1):
            raise ValueError('Курсы 1–6 доступны только в заказе сотрудника.')
        variant = (ident, tuple(sorted(raw_options)))
        if 'expected_unit_price' in line:
            quote = line['expected_unit_price']
            if type(quote) is not int or not 0 <= quote <= 2147483647:
                raise ValueError('Некорректная ожидаемая цена')
            if variant in quotes and quotes[variant] != quote:
                raise ValueError('Позиции с разными ценами. Обновите корзину.')
            quotes[variant] = quote
        course_variant=(*variant,course)
        counts[course_variant] = counts.get(course_variant, 0) + qty
        dish_counts[ident] = dish_counts.get(ident, 0) + qty
        if dish_counts[ident] > 100: raise ValueError('Не более 100 порций одного блюда')
    if sum(counts.values()) > 300:
        raise ValueError('Слишком много порций в одном заказе')
    name = data.get('customer_name', 'Гость')
    serve_time = data.get('serve_time', 'now')
    main_order = data.get('is_main_order', True)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not name.strip().isprintable() or serve_time not in ('now', 'later') or type(main_order) is not bool:
        raise ValueError('Некорректные данные заказа')
    # Keep the canonical representation of old unmodified orders so their
    # pending idempotency keys still replay after deployment.
    courses={course for _,_,course in counts}
    if max(courses)>1 and 1 not in courses:
        raise ValueError('Для последовательной подачи назначьте хотя бы одно блюдо в курс 1.')
    normalized = [(ident, qty, options, course) if course>1 else (ident, qty, options) if options else (ident, qty)
                  for (ident, options, course), qty in sorted(counts.items())]
    return {'cart': normalized, 'customer_name': name.strip(), 'serve_time': serve_time, 'is_main_order': main_order}, quotes


def order_response(order, replayed=False):
    # A successful checkout/replay acknowledges exactly the caller's stored
    # request and its visit, not just an arbitrary order number and amount.
    return jsonify(order_number=order.order_number, order_id=order.id,
                   total_price=order.original_total, replayed=replayed,
                   request_key=order.request_key, visit_id=order.visit_id)


def existing_order(key, scope, digest):
    order = Order.query.filter_by(request_key=key).one_or_none()
    if order is None:
        return None
    if order.guest_scope != scope or order.request_digest != digest:
        return order_error('Этот ключ уже использован для другого заказа', 409)
    return order_response(order, True)


@app.route('/api/order/create', methods=['POST'])
def api_create_order():
    scope=guest_scope()
    allowed,retry=public_allowed('guest-order',1000,120,60,scope)
    if not allowed:return jsonify(error='Слишком много запросов. Повторите отправку с тем же ключом позже.'),429,{'Retry-After':str(retry)}
    return place_order(scope=scope,source='guest')


def place_order(*,scope,source,visit_id=None,actor_id=None):
    """One common checkout for staff POS and scoped guest QR sessions."""
    data = json_object()
    try:
        key = str(uuid.UUID(request.headers.get('Idempotency-Key', '')))
        if uuid.UUID(key).version != 4:
            raise ValueError('Требуется UUID v4 для заказа')
    except (ValueError, AttributeError):
        return order_error('Требуется уникальный ключ заказа')
    try:
        values, quotes = parse_order(data,allow_courses=source=='staff')
    except ValueError as exc:
        return order_error(str(exc))
    variants = [(line[0], line[1], line[2] if len(line)>=3 else (), line[3] if len(line)==4 else 1) for line in values['cart']]
    staged=any(line[3]>1 for line in variants)
    menu_ids = {line[0] for line in variants}
    fields = {k:v for k,v in values.items() if k!='cart'}
    # The unique key is retained across retries and the visit lock is acquired
    # again after any rollback. It serializes checkout with QR rotation/closing.
    for _ in range(3):
        if source=='guest':
            v,problem=guest_order_context()
            if problem:
                db.session.rollback(); return order_error(*problem)
        else:
            v=lock_open_visit(visit_id)
            if not v:
                db.session.rollback(); return order_error('Счёт закрыт или не найден',409)
        bound_id=v.id if v else None
        # Keep the original digest for explicit unassigned development orders;
        # for table orders the visit and actor source form part of the intent.
        intent={**values,'visit_id':bound_id,'source':source} if bound_id else values
        digest=hashlib.sha256(json.dumps(intent,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        existing=existing_order(key,scope,digest)
        if existing is not None:
            db.session.rollback();return existing
        # A scanned QR is a limited visit grant, not proof of physical presence.
        # Rate-limit new guest orders under the same visit lock; safe replays and
        # staff checkout are unaffected by the cap.
        if source=='guest' and bound_id:
            recent=Order.query.filter(Order.visit_id==bound_id,Order.source=='guest',
                Order.created_at>=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(seconds=60))
            if recent.count()>=30 or recent.filter_by(guest_scope=scope).count()>=8:
                db.session.rollback();return order_error('Слишком много заказов за минуту. Обратитесь к официанту.',429)
            # A visit grant is a convenience token, not authority to flood
            # the kitchen. Large banquets are handled by the staff POS.
            portions=sum(line[1] for line in variants)
            if portions>60:
                db.session.rollback();return order_error('Большой заказ оформите у официанта (не более 60 порций за гостевой заказ).',400)
            queued=db.session.query(func.coalesce(func.sum(OrderItem.quantity),0)).join(Order,Order.id==OrderItem.order_id).filter(
                Order.visit_id==bound_id,Order.source=='guest',OrderItem.status.in_(('confirmed','cooking','ready'))).scalar()
            if int(queued or 0)+portions>120:
                db.session.rollback();return order_error('У стола слишком много активных порций. Обратитесь к официанту.',429)
        items=MenuItem.query.filter(MenuItem.id.in_(menu_ids)).order_by(MenuItem.id).with_for_update().all()
        if len(items)!=len(menu_ids) or any(not item.available_for_order or item.price<0 for item in items):
            db.session.rollback();return menu_checkout_rejected('Одно из блюд недоступно. Обновите меню.',key,bound_id)
        menu_by_id={item.id:item for item in items}
        lines=[]; total=0
        try:
            for ident, quantity, options, course in variants:
                item=menu_by_id[ident]
                snapshots=resolve_modifiers(item, options)
                price=item.price+sum(opt['price_delta'] for opt in snapshots)
                # Quotes are assertions, never client-controlled prices. Do not
                # create a new order at a different amount than the UI showed.
                if (ident, options) in quotes and quotes[(ident, options)] != price:
                    db.session.rollback();return menu_checkout_rejected(f'Цена блюда «{item.name}» изменилась. Удалите позицию и добавьте её заново из обновлённого меню.',key,bound_id)
                recipe_id,ingredients=recipe_plan(item,options,quantity)
                total+=price*quantity
                lines.append((item,quantity,price,snapshots,recipe_id,ingredients,course))
        except ValueError as exc:
            db.session.rollback();return order_error(str(exc),409)
        if total>2147483647:
            db.session.rollback();return order_error('Слишком большая сумма заказа')
        try:
            order=Order(order_number=generate_order_number(),status='confirmed',total_price=total,original_total_price=total,
                request_key=key,guest_scope=scope,request_digest=digest,visit_id=bound_id,source=source,course_group_key=key if staged else None,**fields)
            db.session.add(order);db.session.flush()
            for item, quantity, price, snapshots,recipe_id,ingredients,course in lines:
                line=OrderItem(order_id=order.id,menu_item_id=item.id,item_name=item.name,
                    quantity=quantity,price=price,base_price=item.price,estimated_time=item.estimated_time or 15,
                    station_id=item.station_id,station_name=item.station.name if item.station else None,
                    status='confirmed',course_number=course,course_held=course>1)
                line.modifiers=[OrderItemModifier(**snapshot) for snapshot in snapshots]
                assign_snapshot(line,recipe_id,ingredients)
                db.session.add(line)
            db.session.add(OrderEvent(order_id=order.id,actor_id=actor_id,event_type='created',detail='confirmed'))
            db.session.commit();return order_response(order)
        except IntegrityError:
            # Idempotency-key or rare random order-number collision. Recheck
            # access/visit and all authoritative prices on the next attempt.
            db.session.rollback()
    return order_error('Заказ не создан. Повторите отправку с тем же ключом.',503)


@app.route('/api/orders/active')
@staff_required(*OPERATIONS)
def api_active_orders():
    orders = Order.query.filter(Order.status.in_(['confirmed', 'cooking', 'ready', 'paid'])).order_by(Order.created_at.desc()).all()
    return jsonify([order.to_dict(current_staff().role in ('admin','manager','kitchen')) for order in orders])


@app.route('/api/order/<int:order_id>/status', methods=['POST'])
@staff_required('admin', 'manager', 'kitchen', 'waiter')
def api_update_order_status(order_id):
    return change_status(order_id)


def generate_order_number():
    return ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def record_cash_payment(order_id, expected_total=None, expected_financial_revision=None, cash_shift_id=None):
    def failure(message,status):
        db.session.rollback();return None,message,status
    if not financial_integer(order_id,1):return failure('Заказ не найден',404)
    if None in (expected_total,expected_financial_revision,cash_shift_id):
        return failure('Выберите открытую кассовую смену и подтвердите актуальную сумму заказа.',409)
    if not (financial_integer(expected_total) and financial_integer(expected_financial_revision) and financial_integer(cash_shift_id,1)):
        return failure('Некорректная подтверждённая сумма, версия или смена',400)
    initial=db.session.get(Order,order_id)
    if not initial:return failure('Заказ не найден',404)
    # Global lock order: visit, order, then shift. Shift closing locks only the
    # shift and reads its ledger; it never tries to lock an order in reverse.
    visit_id=initial.visit_id
    open_visit=lock_open_visit(visit_id) if visit_id is not None else None
    order=lock_order(order_id)
    if not order:return failure('Заказ не найден',404)
    if expected_total!=order.total_price or expected_financial_revision!=order.financial_revision:
        return failure('Сумма или состав заказа изменились. Проверьте сумму перед учётом наличных.',409)
    reconciled=order_payment_projections([order])[order.id]['payment_reconciliation']
    if reconciled=='requires_review':
        return failure('Запись оплаты противоречит журналу. Не получайте деньги повторно; требуется сверка.',409)
    if order.paid:
        if order.payment_status=='recorded' and order.payment_method=='manual_cash':
            if order.cash_shift_id!=cash_shift_id:
                return failure('Наличные уже учтены в другой смене или до введения смен. Повторно учитывать их нельзя.',409)
            movement=CashMovement.query.filter_by(order_id=order.id,shift_id=cash_shift_id,kind='sale').one_or_none()
            if not movement or movement.amount!=order.total_price:
                return failure('Запись оплаты требует ручной сверки с кассовым журналом.',409)
            db.session.rollback();return db.session.get(Order,order_id),None,200
        return failure('Старая отметка оплаты требует ручной сверки',409)
    if visit_id is not None and open_visit is None:return failure('Счёт уже закрыт',409)
    if order.total_price<=0:return failure('Нулевая сумма: денежная оплата не требуется',409)
    lines=[line for line in order.items if line.status!='cancelled']
    if not lines or any(not financial_integer(line.quantity,1) or not financial_integer(line.price) for line in lines) or sum(line.quantity*line.price for line in lines)-order.discount_amount!=order.total_price:
        return failure('Сумма заказа не совпадает с действующими позициями. Требуется ручная сверка.',409)
    who=current_staff()
    try:
        attach_sale(order,cash_shift_id,who)
        order.paid=True;order.payment_method='manual_cash';order.paid_at=datetime.now(timezone.utc).replace(tzinfo=None);order.paid_by_id=who.id
        db.session.add(OrderEvent(order_id=order_id,actor_id=who.id,event_type='payment_recorded',detail='manual_cash'))
        db.session.commit()
    except CashError as exc:return failure(str(exc),exc.status)
    except IntegrityError:return failure('Платёж или смена уже изменились. Обновите экран и проверьте кассовый журнал.',409)
    return order,None,200


@app.route('/api/order/<int:order_id>/pay', methods=['POST'])
@staff_required('admin', 'cashier')
def api_pay_order(order_id):
    # No payment provider, no real charge and no guest-controlled paid flag.
    # Staff may explicitly record cash already received outside this application.
    data=json_object()
    if data.get('method') != 'manual_cash':
        return order_error('Подтвердите фактически полученные наличные')
    order, error, status = record_cash_payment(order_id,data.get('expected_total'),data.get('expected_financial_revision'),data.get('cash_shift_id'))
    if error: return order_error(error, status)
    return jsonify(status='ok', order_number=order.order_number, payment_status=order.payment_status,cash_shift_id=order.cash_shift_id)


# ---------- Staff login ----------
admin_required = staff_required('admin')
reports_required = staff_required('admin', 'manager')
orders_required = staff_required('admin', 'manager', 'cashier')

def staff_login_page(kiosk=False):
    def home(who):
        if kiosk:
            if who.role not in POS_ROLES:abort(403)
            session['kiosk_pos_mode']=True
            return render_template('pos.html',staff_role=who.role,kiosk=True)
        return redirect(url_for(home_endpoint(who.role)))
    def login_form(error=None,status=200):
        return render_template('admin/login.html',error=error,kiosk=kiosk),status
    if request.method == 'POST':
        allowed, retry = register_login_attempt(request.form.get('username'))
        if not allowed:
            return render_template('admin/login.html',error='Слишком много попыток. Попробуйте позже.',kiosk=kiosk),429,{'Retry-After':str(retry)}
        who = authenticate(request.form.get('username'), request.form.get('password'))
        if who and kiosk and who.role not in POS_ROLES:
            return login_form('Эта роль не имеет доступа к POS.',403)
        if who and create_staff_session(who):
            if kiosk:session['kiosk_pos_mode']=True
            return redirect(url_for('kiosk_pos') if kiosk else url_for(home_endpoint(who.role)))
        return login_form('Неверные данные',401)
    who = current_staff()
    return home(who) if who else login_form()


@app.route('/admin/login', methods=['GET','POST'])
def admin_login():
    if session.get('kiosk_pos_mode') is True:return redirect(url_for('kiosk_pos'))
    return staff_login_page()


@app.route('/kiosk/pos', methods=['GET','POST'])
def kiosk_pos():
    return staff_login_page(kiosk=True)


def end_staff_session():
    revoke_staff_session()
    session.clear()


@app.route('/admin/logout', methods=['POST'])
def admin_logout():
    kiosk=session.get('kiosk_pos_mode') is True
    end_staff_session()
    return redirect(url_for('kiosk_pos' if kiosk else 'admin_login'))


@app.route('/kiosk/pos/logout', methods=['POST'])
def kiosk_pos_logout():
    end_staff_session()
    return redirect(url_for('kiosk_pos'))


@app.route('/admin')
@admin_required
def admin_dashboard():
    categories_count = Category.query.count()
    items_count = MenuItem.query.count()
    orders_count = Order.query.count()
    return render_template('admin/dashboard.html',
                           categories_count=categories_count,
                           items_count=items_count,
                           orders_count=orders_count)

# ---------- Catalog management ----------
@app.route('/admin/categories')
@admin_required
def admin_categories():
    categories = Category.query.order_by(Category.order, Category.id).all()
    return render_template('admin/categories.html', categories=categories)


def form_text(name, maximum, required=False, default=''):
    value = request.form.get(name, default).strip()
    if len(value) > maximum or (required and not value):
        raise ValueError(f'Некорректное поле: {name}')
    return value


def form_int(name, minimum, maximum, default=None):
    try:
        value = int(request.form.get(name, default))
    except (ValueError, TypeError):
        raise ValueError(f'Некорректное число: {name}')
    if not minimum <= value <= maximum:
        raise ValueError(f'Некорректное число: {name}')
    return value


def lock_catalog_tree():
    # Serialize concurrent category edits before validating ancestor chains.
    # SQLite's no-op write acquires the database writer lock, PostgreSQL
    # rowlocks are taken in stable order.
    if db.engine.dialect.name=='postgresql':
        db.session.query(Category.id).order_by(Category.id).with_for_update().all()
    else:
        Category.query.update({Category.order:Category.order},synchronize_session=False)


def category_values(edit_id=None):
    lock_catalog_tree()
    name = form_text('name', 100, True)
    slug = form_text('slug', 100, True)
    if not re.fullmatch(r'[\w-]+', slug): raise ValueError('Код категории: буквы, цифры и дефис')
    parent = request.form.get('parent_id')
    parent_id = form_int('parent_id',1,2147483647) if parent else None
    seen = {edit_id}
    cursor = parent_id
    while cursor is not None:
        if cursor in seen: raise ValueError('Нельзя создать цикл в категориях')
        if len(seen)>=16:raise ValueError('Не более 16 уровней вложенности категорий')
        seen.add(cursor)
        entry = db.session.get(Category, cursor)
        if not entry: raise ValueError('Родительская категория не найдена')
        cursor = entry.parent_id
    duplicate = Category.query.filter_by(slug=slug).one_or_none()
    if duplicate and duplicate.id != edit_id: raise ValueError('Код уже используется')
    return dict(name=name,slug=slug,parent_id=parent_id,order=form_int('order',0,1000000,0))


def catalog_error(message, destination, status=400):
    db.session.rollback()
    flash(message, 'danger')
    # Use a non-success status, but render the corresponding page so staff can retry.
    page = admin_categories() if destination == 'admin_categories' else admin_items()
    return page, status


@app.route('/admin/categories/add', methods=['POST'])
@admin_required
def admin_category_add():
    try:
        db.session.add(Category(**category_values())); db.session.commit()
    except ValueError as exc: return catalog_error(str(exc),'admin_categories')
    except IntegrityError: return catalog_error('Категория уже существует или конфликтует с данными','admin_categories',409)
    flash('Категория добавлена', 'success')
    return redirect(url_for('admin_categories'))


@app.route('/admin/categories/edit/<int:id>', methods=['POST'])
@admin_required
def admin_category_edit(id):
    cat = db.get_or_404(Category,id)
    try:
        for key,value in category_values(id).items(): setattr(cat,key,value)
        db.session.commit()
    except ValueError as exc: return catalog_error(str(exc),'admin_categories')
    except IntegrityError: return catalog_error('Не удалось сохранить категорию','admin_categories',409)
    flash('Категория обновлена', 'success')
    return redirect(url_for('admin_categories'))


@app.route('/admin/categories/delete/<int:id>', methods=['POST'])
@admin_required
def admin_category_delete(id):
    lock_catalog_tree()
    cat = db.get_or_404(Category,id)
    if cat.items.count() or Category.query.filter_by(parent_id=id).first():
        return catalog_error('Сначала переместите блюда и дочерние категории. История не удаляется.','admin_categories',409)
    try:
        db.session.delete(cat); db.session.commit()
    except IntegrityError: return catalog_error('Категория используется','admin_categories',409)
    flash('Пустая категория удалена','success')
    return redirect(url_for('admin_categories'))


@app.route('/admin/items')
@admin_required
def admin_items():
    items = MenuItem.query.order_by(MenuItem.category_id, MenuItem.order).all()
    categories = Category.query.order_by(Category.name).all()
    return render_template('admin/items.html', items=items, categories=categories)


def menu_item_values():
    cid = form_int('category_id',1,2147483647)
    if db.session.get(Category,cid) is None: raise ValueError('Категория не найдена')
    values = dict(name=form_text('name',200,True), price=form_int('price',0,1000000), category_id=cid,
        description=form_text('description',4000), order=form_int('order',0,1000000,0),
        estimated_time=form_int('estimated_time',1,1440,15), is_available=request.form.get('is_available') in ('on','true','1','yes'))
    for key,limit in [('weight',50),('volume',50),('calories',50),('proteins',20),('fats',20),('carbs',20),('alcohol_content',20)]:
        values[key]=form_text(key,limit)
    icon = form_text('icon_class',100,default='fa-utensils')
    if not re.fullmatch(r'[\w -]+',icon): raise ValueError('Некорректная иконка')
    values['icon_class']=icon
    return values


def menu_image_url(path):
    if not isinstance(path,str) or not path or '\\' in path or any(ord(ch)<32 for ch in path):
        return None
    match=re.fullmatch(r'(?:/?static/)?uploads/([0-9a-f]{32}\.jpg)',path)
    if match:return url_for('menu_media',filename=match.group(1))
    # Legacy images may be static-relative. Never emit stored remote URLs,
    # traversal or active HTML/SVG as image sources.
    relative=path.removeprefix('/static/').removeprefix('static/')
    if relative.startswith('/') or any(p in ('','..','.') for p in relative.split('/')) or any(ch in relative for ch in ('?', '#', ':')):
        return None
    if Path(relative).suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.gif'):
        return None
    return url_for('static',filename=relative)


@app.get('/media/menu/<filename>')
def menu_media(filename):
    if not re.fullmatch(r'[0-9a-f]{32}\.jpg',filename):abort(404)
    folder=Path(app.config['UPLOAD_FOLDER'])
    if not (folder/filename).is_file():
        # Maintain old static uploads during a configured storage migration.
        folder=Path(app.static_folder)/'uploads'
    return send_from_directory(folder,filename,mimetype='image/jpeg',max_age=86400)


def save_menu_image():
    uploaded = request.files.get('image')
    if not uploaded or not uploaded.filename: return None
    target = Path(app.config['UPLOAD_FOLDER']) / (uuid.uuid4().hex + '.jpg')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(uploaded.stream,formats=['JPEG','PNG','WEBP']) as image:
                if image.format not in ('JPEG','PNG','WEBP') or image.width * image.height > 20000000:
                    raise ValueError('Допустимы JPEG, PNG и WebP, до 20 мегапикселей')
                safe = ImageOps.exif_transpose(image).convert('RGB')
                safe.thumbnail((1800,1800))
                safe.info.clear()
                safe.save(target,format='JPEG',quality=88)
    except (OSError,ValueError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        target.unlink(missing_ok=True)
        raise ValueError('Не удалось прочитать изображение. Выберите JPEG, PNG или WebP.')
    return '/static/uploads/' + target.name


def cleanup_new_upload(path):
    if path and re.fullmatch(r'/static/uploads/[0-9a-f]{32}\.jpg',path):
        (Path(app.config['UPLOAD_FOLDER']) / Path(path).name).unlink(missing_ok=True)


def persist_item(item):
    new_image = None
    try:
        data = menu_item_values()
        new_image = save_menu_image()
        for key,value in data.items(): setattr(item,key,value)
        if new_image: item.image_path = new_image
        db.session.add(item); db.session.commit()
    except ValueError as exc:
        cleanup_new_upload(new_image); return catalog_error(str(exc),'admin_items')
    except IntegrityError:
        db.session.rollback(); cleanup_new_upload(new_image)
        return catalog_error('Не удалось сохранить блюдо','admin_items',409)
    # Preserve old files: an image may also be used by another menu item or
    # historical document. Storage cleanup is a separate reviewed maintenance job.
    flash('Блюдо сохранено','success')
    return redirect(url_for('admin_items'))


@app.route('/admin/items/add', methods=['POST'])
@admin_required
def admin_item_add():
    return persist_item(MenuItem())


@app.route('/admin/items/edit/<int:id>', methods=['POST'])
@admin_required
def admin_item_edit(id):
    return persist_item(db.get_or_404(MenuItem,id))


@app.route('/admin/items/delete/<int:id>', methods=['POST'])
@admin_required
def admin_item_delete(id):
    # Archive all dishes instead of deleting a catalog record referenced by sales.
    item = db.get_or_404(MenuItem,id)
    item.is_available = False
    db.session.commit()
    flash('Блюдо скрыто из меню. История продаж сохранена.','success')
    return redirect(url_for('admin_items'))


# ---------- Orders and reports ----------
@app.route('/admin/orders')
@orders_required
def admin_orders():
    orders = Order.query.order_by(Order.created_at.desc()).limit(500).all()
    return render_template('admin/orders.html', orders=orders,cash_shifts=open_shift_summaries(),
                           payment_rows=order_payment_projections(orders),reporting_local=reporting_local)


@app.route('/admin/order/<int:id>/record-cash',methods=['POST'])
@staff_required('admin','cashier')
def admin_record_cash(id):
    if request.form.get('confirmed') != 'yes':
        abort(400, description='Подтвердите получение наличных')
    try:
        expected_total=int(request.form['expected_total']) if 'expected_total' in request.form else None
        expected_revision=int(request.form['expected_financial_revision']) if 'expected_financial_revision' in request.form else None
        cash_shift_id=int(request.form['cash_shift_id']) if request.form.get('cash_shift_id') else None
    except (ValueError,TypeError): abort(400,description='Некорректная подтверждённая сумма')
    _, error, status = record_cash_payment(id,expected_total,expected_revision,cash_shift_id)
    flash(error or 'Полученные наличные отмечены. Это не фискальный чек.', 'danger' if error else 'success')
    return redirect(url_for('admin_orders'))


@app.route('/admin/stats')
@reports_required
def admin_stats():
    sessions = GameSession.query.order_by(GameSession.start_time.desc()).limit(100).all()
    return render_template('admin/stats.html', sessions=sessions, summary=game_stats_summary(), games=GAME_CATALOG, aliases=GAME_ALIASES)


# Anonymous games remain playable without login. Only JSON requests are accepted;
# no cross-site CORS, and a session can close only its own telemetry record.
@app.route('/api/game/start', methods=['POST'])
@csrf.exempt
def api_game_start():
    request.max_content_length = 1024
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return order_error('Запрос с другого сайта', 403)
    data = json_object()
    if set(data) not in ({'game_id'}, {'game'}):
        return order_error('Ожидается только имя игры')
    game_id = data.get('game_id', data.get('game'))
    if not isinstance(game_id, str):
        return order_error('Некорректная игра')
    game_id = GAME_ALIASES.get(game_id, game_id)
    if game_id not in GAME_CATALOG:
        return order_error('Некорректная игра')
    scope=guest_cookie_scope()
    if not scope:return order_error('Откройте страницу игры перед началом',403)
    allowed,retry=public_allowed('game-start',1500,120,30,scope,daily_global_limit=GAME_DAILY_TELEMETRY_LIMIT)
    if not allowed:return jsonify(error='Слишком много запусков; игра доступна без статистики.'),429,{'Retry-After':str(retry)}
    s = GameSession(game_id=game_id, start_time=datetime.now(timezone.utc).replace(tzinfo=None), guest_scope=scope)
    db.session.add(s); db.session.commit()
    return jsonify(session_id=s.id)


@app.route('/api/game/end', methods=['POST'])
@csrf.exempt
def api_game_end():
    request.max_content_length = 1024
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        return order_error('Запрос с другого сайта', 403)
    data = json_object()
    if set(data) != {'session_id'}:
        return order_error('Ожидается только номер игровой сессии')
    sid = data.get('session_id')
    if type(sid) is not int or not 1<=sid<=2147483647:
        return order_error('Некорректная сессия')
    scope=guest_cookie_scope()
    if not scope:return order_error('Сессия не найдена',404)
    allowed,retry=public_allowed('game-end',1800,180,60,scope)
    if not allowed:return jsonify(error='Слишком много запросов'),429,{'Retry-After':str(retry)}
    owned = GameSession.query.filter_by(id=sid, guest_scope=scope)
    if not owned.with_entities(GameSession.id).first():
        return order_error('Сессия не найдена',404)
    # Concurrent pagehide / restart requests must not rewrite a recorded finish.
    owned.filter(GameSession.end_time.is_(None)).update({
        GameSession.end_time: datetime.now(timezone.utc).replace(tzinfo=None)
    }, synchronize_session=False)
    db.session.commit()
    return jsonify(status='ok')


@app.route('/admin/sales')
@reports_required
def admin_sales():
    return render_template('admin/dashboard_sales.html')


def report_days():
    try: days=int(request.args.get('days','30'))
    except (ValueError,TypeError): abort(400,description='Некорректный период')
    if not 1<=days<=365: abort(400,description='Период от 1 до 365 дней')
    return days


@app.route('/api/sales/data')
@reports_required
def api_sales_data():
    days = report_days(); since,until,start,end=accounting_period(days)
    orders = Order.query.filter(Order.created_at>=since,Order.created_at<=until).all()
    # Revenue is recognized on payment date, not the creation date. Historic
    # fake-paid records are deliberately separate and require reconciliation.
    paid_orders,needs_review,projections = recorded_orders_for_period(since,until)
    daily_revenue = {}; item_sales = {}
    for order in paid_orders:
        day=reporting_local(order.paid_at).date().isoformat()
        daily_revenue[day]=daily_revenue.get(day,0)+order.total_price
        for item in order.items:
            if item.status=='cancelled':continue
            item_sales[item.display_name]=item_sales.get(item.display_name,0)+item.quantity
    total_revenue=sum(o.total_price for o in paid_orders)
    refunds=period_refunds(since,until);channels=period_channel_totals(paid_orders,refunds,projections)
    # Sales are booked on receipt date, refunds on refund date (possibly of an
    # older order); the chart is net money, gross sales remain available.
    for event in refunds:
        day=reporting_local(event.created_at).date().isoformat()
        daily_revenue[day]=daily_revenue.get(day,0)-event.total
    unallocated=[o for o in paid_orders if o.payment_method=='manual_cash' and o.cash_shift_id is None]
    events=OrderEvent.query.filter(OrderEvent.event_type=='fulfillment', OrderEvent.created_at>=since, OrderEvent.created_at<=until).order_by(OrderEvent.id).all()
    started={}; elapsed=[]
    for event_record in events:
        if event_record.detail=='cooking': started[event_record.order_id]=event_record.created_at
        if event_record.detail=='ready' and event_record.order_id in started:
            elapsed.append(max(0,(event_record.created_at-started[event_record.order_id]).total_seconds()))
    legacy = [o for o in orders if o.payment_status=='legacy_unverified']
    return jsonify(daily_revenue=dict(sorted(daily_revenue.items())),start=start,end=end,timezone=app.config["RESTAURANT_TIMEZONE"],
        reconciliation_count=len(needs_review),reconciliation_total=sum(o.total_price for o in needs_review),
        top_items=sorted(item_sales.items(),key=lambda x:x[1],reverse=True)[:10],
        total_orders=len(orders), paid_orders=len(paid_orders),
        total_revenue=total_revenue, **channels, unallocated_cash_count=len(unallocated), unallocated_cash_total=sum(o.total_price for o in unallocated), avg_check=round(total_revenue/len(paid_orders),2) if paid_orders else 0,
        legacy_unverified_count=len(legacy), legacy_unverified_total=sum(o.total_price for o in legacy),
        avg_cooking_time=sum(elapsed)/len(elapsed) if elapsed else 0)


def game_stats_summary():
    if db.engine.dialect.name == 'postgresql':
        duration = extract('epoch', GameSession.end_time-GameSession.start_time)
    else:
        duration = (func.julianday(GameSession.end_time)-func.julianday(GameSession.start_time))*86400
    # Ignore invalid historical timestamps rather than showing negative durations.
    rows = db.session.query(GameSession.game_id, func.count(GameSession.id), func.sum(duration)).filter(
        GameSession.start_time.is_not(None), GameSession.end_time >= GameSession.start_time
    ).group_by(GameSession.game_id).all()
    totals = {}
    for name, count, total in rows:
        key = GAME_ALIASES.get(name, name)
        row = totals.setdefault(key, {'count': 0, 'total_seconds': 0.0})
        row['count'] += count
        row['total_seconds'] += float(total or 0)
    for row in totals.values():
        row['avg_seconds'] = round(row['total_seconds']/row['count'], 2)
        row['total_seconds'] = round(row['total_seconds'], 2)
    return totals


@app.route('/api/stats/games')
@reports_required
def api_stats_games():
    return jsonify(game_stats_summary())


@app.route('/kitchen-admin')
@staff_required('admin','manager','kitchen')
def kitchen_admin():
    return render_template('kitchen.html')


@app.cli.command('init-db')
def init_db():
    """Set up a disposable development DB; use db upgrade for existing installations."""
    if app.config.get('PRODUCTION_MODE'):raise click.ClickException('На боевой БД используйте проверенные миграции: flask db upgrade')
    db.create_all()
    print('Database initialized.')


@app.route('/api/help-request', methods=['POST'])
def api_help_request():
    allowed,retry=public_allowed('guest-help',1000,100,10,guest_scope())
    if not allowed:return jsonify(error='Слишком много вызовов. Повторите позже.'),429,{'Retry-After':str(retry)}
    data=json_object()
    visit,problem=guest_order_context()
    if problem:
        db.session.rollback();return order_error(*problem)
    if visit:
        table=visit.table_label;visit_id=visit.id
        prior=HelpRequest.query.filter_by(visit_id=visit_id,resolved=False).first()
    else:
        table=data.get('table','');visit_id=None
        if not isinstance(table,str) or not re.fullmatch(r'[\w -]{1,20}',table.strip()):
            return order_error('Укажите номер столика')
        table=table.strip();prior=HelpRequest.query.filter_by(visit_id=None,table_number=table,resolved=False).first()
    if prior:
        db.session.rollback();return jsonify(status='ok')
    db.session.add(HelpRequest(table_number=table,visit_id=visit_id));db.session.commit()
    return jsonify(status='ok')


@app.route('/api/help-requests/active')
@staff_required('admin','manager','kitchen','waiter')
def api_help_requests_active():
    entries = HelpRequest.query.filter_by(resolved=False).order_by(HelpRequest.created_at.desc()).all()
    return jsonify([{'id':r.id,'table_number':r.table_number,'room_name':r.visit.room_name if r.visit else None,'visit_id':r.visit_id,
        'created_at':r.created_at.replace(tzinfo=timezone.utc).isoformat() if r.created_at.tzinfo is None else r.created_at.isoformat()} for r in entries])


@app.route('/api/help-request/<int:id>/resolve', methods=['POST'])
@staff_required('admin','manager','kitchen','waiter')
def api_help_request_resolve(id):
    if id>2147483647: return order_error('Запрос не найден',404)
    req=db.session.get(HelpRequest,id)
    if not req: return order_error('Запрос не найден',404)
    req.resolved=True; db.session.commit()
    return jsonify(status='ok')


# --- Экспорт заказов ---
def export_text(value):
    # Neutralize spreadsheet formula-like text, including leading whitespace.
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
        return "'"+value
    return value


def get_orders_for_period(days):
    """Возвращает заказы за указанное количество дней (по дате создания)."""
    since,until,_,_=accounting_period(days)
    return Order.query.filter(Order.created_at>=since,Order.created_at<=until).order_by(Order.created_at.desc()).all()

@app.route('/admin/orders/export/excel')
@reports_required
def admin_orders_export_excel():
    days = report_days()
    orders = get_orders_for_period(days)
    payment_rows=order_payment_projections(orders)

    wb = Workbook()
    ws = wb.active
    ws.title = f"Заказы за {days} дн."
    ws.append(["Номер заказа", "Дата (местное время)", "Сумма", "Статус", "Учёт оплаты", "Блюда", "Зал", "Стол", "Счёт", "Источник", "До скидки", "Скидка", "Исходная сумма", "Разделён из", "Кассовая смена", "Сверка оплаты", "Получено наличными", "Получено картой", "Возвращено наличными (вся история заказа)", "Возвращено на карту (вся история заказа)", "Нетто поступлений (вся история заказа)"])

    for order in orders:
        items = ', '.join(f"{item.configured_name} x{item.quantity}" + (" (ОТМЕНЕНО)" if item.status=="cancelled" else "") for item in order.items)
        ws.append([
            order.order_number,
            reporting_local(order.created_at).strftime('%d.%m.%Y %H:%M'),
            order.total_price,
            order.fulfillment_status,
            order.payment_status,
            export_text(items),
            export_text(order.room_name or ""),
            export_text(order.table_label or ""),
            order.visit_id or "",
            order.source or "legacy",
            order.subtotal_price, order.discount_amount, order.original_total, order.split_from_order_id or "", order.cash_shift_id or "",
            *[payment_rows[order.id][k] for k in ("payment_reconciliation","cash_paid","card_paid","cash_returned","card_returned","net_recorded")]
        ])

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'orders_{days}d.xlsx'
    )

@app.route('/admin/orders/export/csv')
@reports_required
def admin_orders_export_csv():
    days = report_days()
    orders = get_orders_for_period(days)
    payment_rows=order_payment_projections(orders)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Номер заказа", "Дата (местное время)", "Сумма", "Статус", "Учёт оплаты", "Блюда", "Зал", "Стол", "Счёт", "Источник", "До скидки", "Скидка", "Исходная сумма", "Разделён из", "Кассовая смена", "Сверка оплаты", "Получено наличными", "Получено картой", "Возвращено наличными (вся история заказа)", "Возвращено на карту (вся история заказа)", "Нетто поступлений (вся история заказа)"])
    for order in orders:
        items = ', '.join(f"{item.configured_name} x{item.quantity}" + (" (ОТМЕНЕНО)" if item.status=="cancelled" else "") for item in order.items)
        writer.writerow([
            order.order_number,
            reporting_local(order.created_at).strftime('%d.%m.%Y %H:%M'),
            order.total_price,
            order.fulfillment_status,
            order.payment_status,
            export_text(items),
            export_text(order.room_name or ""),
            export_text(order.table_label or ""),
            order.visit_id or "",
            order.source or "legacy",
            order.subtotal_price, order.discount_amount, order.original_total, order.split_from_order_id or "", order.cash_shift_id or "",
            *[payment_rows[order.id][k] for k in ("payment_reconciliation","cash_paid","card_paid","cash_returned","card_returned","net_recorded")]
        ])

    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'orders_{days}d.csv'
    )

@app.route('/admin/orders/export/print')
@reports_required
def admin_orders_export_print():
    days = report_days()
    orders = get_orders_for_period(days)
    return render_template('admin/orders_print.html', orders=orders, days=days,
                           payment_rows=order_payment_projections(orders),reporting_local=reporting_local)

@app.route('/admin/order/<int:id>/print', methods=['POST'])
@staff_required('admin','cashier')
def admin_print_receipt(id):
    order = db.session.get(Order, id)
    if not order:
        abort(404)
    try:
        from printer import print_receipt
        print_receipt(order)
        flash('Нефискальный заказ отправлен на печать', 'success')
    except Exception as e:
        app.logger.warning('Receipt printing failed: %s',type(e).__name__)
        flash('Ошибка печати. Проверьте конфигурацию принтера.', 'danger')
    return redirect(url_for('admin_orders'))



#################################################
######-----для официантов------##################
#################################################
@app.route('/waiter')
@staff_required('admin','manager','waiter')
def waiter_page():
    return render_template('waiter.html')

init_pos(app,place_order)
init_reservations(app)
init_courses(app)
init_kds(app)
init_bills(app,generate_order_number)
init_cash(app)
init_payments(app)
init_stock(app)
init_batches(app)
init_recipes(app)
init_costs(app)
init_production(app)
init_purchases(app)
init_planning(app)
init_losses(app)
init_workspace(app)
init_developer_feedback(app)
init_personnel(app)
init_suppliers(app)
init_supplier_settlements(app)

if __name__ == '__main__':
    app.run(debug=False, host=os.getenv('BIND_HOST', '127.0.0.1'), port=int(os.getenv('PORT','5000')))
