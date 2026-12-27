import hmac
import os
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash, send_file, abort
from flask_migrate import Migrate
from werkzeug.utils import secure_filename
from config import Config
from models import db, Category, MenuItem, Order, OrderItem, GameSession, HelpRequest
from cameras_config import CAMERAS
from sqlalchemy import func, extract
import csv
import io
from openpyxl import Workbook
from printer import print_receipt, print_kitchen_order


if os.getenv('RESTOPARK_PRODUCTION','').lower() in ('1','true','yes'):
    raise RuntimeError('Legacy branch: do not publish. Use the reviewed fix/restaurant-foundation branch.')
app = Flask(__name__)
app.config.from_object(Config)
db.init_app(app)
migrate = Migrate(app, db)


os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# ---------- Главные страницы ----------
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/menu')
def menu_page():
    categories = Category.query.order_by(Category.order).all()
    def build_tree(cats, parent=None):
        result = []
        for cat in cats:
            if cat.parent_id == (parent.id if parent else None):
                cat_data = cat.to_dict()
                # переименовываем в 'dishes', чтобы не конфликтовать с методом словаря
                cat_data['dishes'] = [item.to_dict() for item in cat.items.filter_by(is_available=True).order_by(MenuItem.order)]
                cat_data['subcategories'] = build_tree(cats, cat)
                result.append(cat_data)
        return result
    menu_tree = build_tree(categories)
    return render_template('menu.html', menu_tree=menu_tree)

@app.route('/games')
def games_page():
    return render_template('games.html')

@app.route('/cartoons')
def cartoons_page():
    return render_template('cartoons.html')

@app.route('/kitchen')
def kitchen_page():
    return render_template('kitchen.html')

# ---------- Игры ----------
@app.route('/game-3d')
def game_3d():
    return render_template('game-3d.html')

@app.route('/racing')
def racing():
    return render_template('racing.html')

@app.route('/3match')
def match3():
    return render_template('3match.html')

@app.route('/saper')
def saper():
    return render_template('saper.html')

@app.route('/snake')
def snake():
    return render_template('snake.html')

@app.route('/tetris')
def tetris():
    return render_template('tetris.html')

@app.route('/sudoku')
def sudoku():
    return render_template('sudoku.html')

@app.route('/maze')
def maze():
    return render_template('maze.html')

# ---------- Камеры ----------
@app.route('/cameras')
def cameras_page():
    return render_template('cameras.html', cameras=CAMERAS)

@app.route('/camera/<int:cam_id>')
def camera_single(cam_id):
    cam = next((c for c in CAMERAS if c["id"] == cam_id), None)
    if not cam:
        return "Камера не найдена", 404

    # Определяем индексы для навигации
    ids = [c["id"] for c in CAMERAS]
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
        cat_dict['items'] = [item.to_dict() for item in cat.items.filter_by(is_available=True).order_by(MenuItem.order)]
        result.append(cat_dict)
    return jsonify(result)

# ---------- API для заказов ----------
@app.route('/api/order/create', methods=['POST'])
def api_create_order():
    data = request.get_json()
    cart_items = data.get('cart', [])
    serve_time = data.get('serve_time', 'now')
    customer_name = data.get('customer_name', 'Гость')
    is_main_order = data.get('is_main_order', True)

    if not cart_items:
        return jsonify({'error': 'Корзина пуста'}), 400

    total_price = 0
    order = Order(
        order_number=generate_order_number(),
        status='confirmed',
        total_price=0,
        customer_name=customer_name,
        serve_time=serve_time,
        is_main_order=is_main_order
    )
    db.session.add(order)
    db.session.flush()

    for item_data in cart_items:
        menu_item = db.session.get(MenuItem, item_data['id'])
        if not menu_item:
            continue
        order_item = OrderItem(
            order_id=order.id,
            menu_item_id=menu_item.id,
            quantity=item_data['quantity'],
            price=menu_item.price,
            estimated_time=menu_item.estimated_time  # <-- добавить
        )
        db.session.add(order_item)
        total_price += menu_item.price * item_data['quantity']

    order.total_price = total_price
    db.session.commit()

    return jsonify({'order_number': order.order_number, 'order_id': order.id, 'total_price': total_price})

@app.route('/api/orders/active')
def api_active_orders():
    orders = Order.query.filter(Order.status.in_(['confirmed', 'cooking', 'paid'])).order_by(Order.created_at.desc()).all()
    return jsonify([order.to_dict() for order in orders])

@app.route('/api/order/<int:order_id>/status', methods=['POST'])
def api_update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.get_json().get('status')
    if new_status in ['cooking', 'ready', 'completed']:
        order.status = new_status
        db.session.commit()
    return jsonify(order.to_dict())

def generate_order_number():
    import random, string
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))


@app.route('/api/order/<int:order_id>/pay', methods=['POST'])
def api_pay_order(order_id):
    order = Order.query.get_or_404(order_id)
    if order.paid:
        return jsonify({'error': 'Заказ уже оплачен'}), 400
    # Имитация оплаты
    order.paid = True
    order.status = 'paid'
    db.session.commit()
    return jsonify({'status': 'ok', 'order_number': order.order_number})

# ---------- Админ-панель ----------
def admin_required(f):
    def decorated(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    decorated.__name__ = f.__name__
    return decorated

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if (app.config.get('ADMIN_USERNAME') and app.config.get('ADMIN_PASSWORD') and len(app.config['ADMIN_PASSWORD']) >= 12
            and username is not None and password is not None
            and hmac.compare_digest(username.encode(), app.config['ADMIN_USERNAME'].encode())
            and hmac.compare_digest(password.encode(), app.config['ADMIN_PASSWORD'].encode())):
            session['admin_logged_in'] = True
            return redirect(url_for('admin_dashboard'))
        flash('Неверные данные', 'danger')
    return render_template('admin/login.html')

@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged_in', None)
    return redirect(url_for('admin_login'))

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

# ---------- Категории ----------
@app.route('/admin/categories')
@admin_required
def admin_categories():
    categories = Category.query.order_by(Category.order).all()
    return render_template('admin/categories.html', categories=categories)

@app.route('/admin/categories/add', methods=['POST'])
@admin_required
def admin_category_add():
    name = request.form.get('name')
    slug = request.form.get('slug')
    parent_id = request.form.get('parent_id')
    if parent_id == '':
        parent_id = None
    order = int(request.form.get('order', 0))
    cat = Category(name=name, slug=slug, parent_id=parent_id, order=order)
    db.session.add(cat)
    db.session.commit()
    flash('Категория добавлена', 'success')
    return redirect(url_for('admin_categories'))

@app.route('/admin/categories/edit/<int:id>', methods=['POST'])
@admin_required
def admin_category_edit(id):
    cat = Category.query.get_or_404(id)
    cat.name = request.form.get('name')
    cat.slug = request.form.get('slug')
    parent_id = request.form.get('parent_id')
    cat.parent_id = None if parent_id == '' else int(parent_id)
    cat.order = int(request.form.get('order', 0))
    db.session.commit()
    flash('Категория обновлена', 'success')
    return redirect(url_for('admin_categories'))

@app.route('/admin/categories/delete/<int:id>')
@admin_required
def admin_category_delete(id):
    cat = Category.query.get_or_404(id)
    db.session.delete(cat)
    db.session.commit()
    flash('Категория удалена', 'success')
    return redirect(url_for('admin_categories'))

# ---------- Блюда ----------
@app.route('/admin/items')
@admin_required
def admin_items():
    items = MenuItem.query.order_by(MenuItem.category_id, MenuItem.order).all()
    categories = Category.query.order_by(Category.name).all()
    return render_template('admin/items.html', items=items, categories=categories)

@app.route('/admin/items/add', methods=['POST'])
@admin_required
def admin_item_add():
    name = request.form.get('name')
    price = int(request.form.get('price', 0))
    category_id = int(request.form.get('category_id'))
    description = request.form.get('description', '')
    weight = request.form.get('weight', '')
    volume = request.form.get('volume', '')
    order = int(request.form.get('order', 0))
    icon_class = request.form.get('icon_class', 'fa-utensils')
    alcohol = request.form.get('alcohol_content', '')
    calories = request.form.get('calories', '')
    proteins = request.form.get('proteins', '')
    fats = request.form.get('fats', '')
    carbs = request.form.get('carbs', '')
    is_available = bool(request.form.get('is_available'))
    estimated_time = int(request.form.get('estimated_time', 15))

    image_file = request.files.get('image')
    image_path = None
    if image_file and image_file.filename:
        filename = secure_filename(image_file.filename)
        base, ext = os.path.splitext(filename)
        timestamp = datetime.utcnow().strftime('%Y%m%d%H%M%S')
        filename = f"{base}_{timestamp}{ext}"
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        image_file.save(filepath)
        image_path = f"/static/uploads/{filename}"

    item = MenuItem(
        name=name, price=price, category_id=category_id,
        description=description, weight=weight, volume=volume,
        image_path=image_path, icon_class=icon_class,
        alcohol_content=alcohol, calories=calories,
        proteins=proteins, fats=fats, carbs=carbs,
        order=order, is_available=is_available
    )
    db.session.add(item)
    db.session.commit()
    flash('Блюдо добавлено', 'success')
    return redirect(url_for('admin_items'))

@app.route('/admin/items/edit/<int:id>', methods=['POST'])
@admin_required
def admin_item_edit(id):
    item = MenuItem.query.get_or_404(id)
    item.name = request.form.get('name')
    item.price = int(request.form.get('price', 0))
    item.category_id = int(request.form.get('category_id'))
    item.description = request.form.get('description', '')
    item.weight = request.form.get('weight', '')
    item.volume = request.form.get('volume', '')
    item.order = int(request.form.get('order', 0))
    item.icon_class = request.form.get('icon_class', 'fa-utensils')
    item.alcohol_content = request.form.get('alcohol_content', '')
    item.calories = request.form.get('calories', '')
    item.proteins = request.form.get('proteins', '')
    item.fats = request.form.get('fats', '')
    item.carbs = request.form.get('carbs', '')
    item.is_available = bool(request.form.get('is_available'))
    estimated_time = int(request.form.get('estimated_time', 15))

    image_file = request.files.get('image')
    if image_file and image_file.filename:
        filename = secure_filename(image_file.filename)
        base, ext = os.path.splitext(filename)
        timestamp = datetime.utcnow().strftime('%Y%m%d%H%M%S')
        filename = f"{base}_{timestamp}{ext}"
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        image_file.save(filepath)
        if item.image_path:
            old_path = os.path.join(app.root_path, item.image_path.lstrip('/'))
            if os.path.exists(old_path):
                os.remove(old_path)
        item.image_path = f"/static/uploads/{filename}"

    db.session.commit()
    flash('Блюдо обновлено', 'success')
    return redirect(url_for('admin_items'))

@app.route('/admin/items/delete/<int:id>')
@admin_required
def admin_item_delete(id):
    item = MenuItem.query.get_or_404(id)
    if item.image_path:
        old_path = os.path.join(app.root_path, item.image_path.lstrip('/'))
        if os.path.exists(old_path):
            os.remove(old_path)
    db.session.delete(item)
    db.session.commit()
    flash('Блюдо удалено', 'success')
    return redirect(url_for('admin_items'))

# ---------- Заказы (админ) ----------
@app.route('/admin/orders')
@admin_required
def admin_orders():
    orders = Order.query.order_by(Order.created_at.desc()).all()
    return render_template('admin/orders.html', orders=orders)

# ---------- Статистика игр (админ) ----------
@app.route('/admin/stats')
@admin_required
def admin_stats():
    sessions = GameSession.query.order_by(GameSession.start_time.desc()).limit(100).all()
    return render_template('admin/stats.html', sessions=sessions)

# ---------- API для статистики игр (из клиента) ----------
@app.route('/api/game/start', methods=['POST'])
def api_game_start():
    data = request.get_json()
    game_id = data.get('game_id')
    if not game_id:
        return jsonify({'error': 'game_id required'}), 400
    session = GameSession(game_id=game_id, start_time=datetime.utcnow())
    db.session.add(session)
    db.session.commit()
    return jsonify({'session_id': session.id})


@app.route('/admin/sales')
@admin_required
def admin_sales():
    return render_template('admin/dashboard_sales.html')

@app.route('/api/sales/data')
def api_sales_data():
    days = request.args.get('days', 30, type=int)
    since = datetime.utcnow() - timedelta(days=days)

    # Заказы за период (все статусы, кроме, возможно, отменённых)
    orders = Order.query.filter(Order.created_at >= since).order_by(Order.created_at.asc()).all()

    # Группировка по дням
    daily_revenue = {}
    for order in orders:
        day = order.created_at.strftime('%Y-%m-%d')
        daily_revenue[day] = daily_revenue.get(day, 0) + order.total_price

    # Топ‑10 блюд
    item_sales = {}
    for order in orders:
        for item in order.items:
            name = item.menu_item.name if item.menu_item else 'Удалённое блюдо'
            item_sales[name] = item_sales.get(name, 0) + item.quantity

    top_items = sorted(item_sales.items(), key=lambda x: x[1], reverse=True)[:10]

    # Общая статистика
    total_orders = len(orders)
    total_revenue = sum(o.total_price for o in orders)
    avg_check = total_revenue / total_orders if total_orders > 0 else 0

    # Среднее время приготовления (для заказов, которые были завершены)
    completed_orders = [o for o in orders if o.status in ('completed', 'ready')]
    total_cooking_time = 0
    count_cooking = 0
    for o in completed_orders:
        if o.updated_at and o.created_at:
            total_cooking_time += (o.updated_at - o.created_at).total_seconds()
            count_cooking += 1
    avg_cooking_time = total_cooking_time / count_cooking if count_cooking > 0 else 0

    return jsonify({
        'daily_revenue': daily_revenue,
        'top_items': top_items,
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'avg_check': avg_check,
        'avg_cooking_time': avg_cooking_time
    })

@app.route('/api/game/end', methods=['POST'])
def api_game_end():
    data = request.get_json()
    session_id = data.get('session_id')
    if not session_id:
        return jsonify({'error': 'session_id required'}), 400
    session = GameSession.query.get(session_id)
    if session and not session.end_time:
        session.end_time = datetime.utcnow()
        db.session.commit()
    return jsonify({'status': 'ok'})

@app.route('/api/stats/games')
def api_stats_games():
    from sqlalchemy import func
    sessions = db.session.query(
        GameSession.game_id,
        func.count(GameSession.id).label('count'),
        func.sum(
            (func.julianday(GameSession.end_time) - func.julianday(GameSession.start_time)) * 86400
        ).label('total_seconds')
    ).filter(GameSession.end_time != None).group_by(GameSession.game_id).all()

    data = {}
    for game_id, count, total_seconds in sessions:
        total_seconds = total_seconds or 0
        avg_seconds = total_seconds / count if count > 0 else 0
        data[game_id] = {
            'count': count,
            'total_seconds': round(total_seconds, 2),
            'avg_seconds': round(avg_seconds, 2)
        }
    return jsonify(data)

@app.route('/kitchen-admin')
def kitchen_admin():
    return render_template('kitchen.html')

@app.cli.command('init-db')
def init_db():
    db.create_all()
    print("Database initialized.")

@app.route('/api/help-request', methods=['POST'])
def api_help_request():
    data = request.get_json()
    table = data.get('table', '')
    req = HelpRequest(table_number=table)
    db.session.add(req)
    db.session.commit()
    return jsonify({'status': 'ok'})

@app.route('/api/help-requests/active')
def api_help_requests_active():
    requests = HelpRequest.query.filter_by(resolved=False).order_by(HelpRequest.created_at.desc()).all()
    return jsonify([{
        'id': r.id,
        'table_number': r.table_number,
        'created_at': r.created_at.isoformat()
    } for r in requests])

@app.route('/api/help-request/<int:id>/resolve', methods=['POST'])
def api_help_request_resolve(id):
    req = db.session.get(HelpRequest, id)
    if not req:
        abort(404)
    req.resolved = True
    db.session.commit()
    return jsonify({'status': 'ok'})

# --- Экспорт заказов ---
def get_orders_for_period(days):
    """Возвращает заказы за указанное количество дней (по дате создания)."""
    since = datetime.utcnow() - timedelta(days=days)
    return Order.query.filter(Order.created_at >= since).order_by(Order.created_at.desc()).all()

@app.route('/admin/orders/export/excel')
@admin_required
def admin_orders_export_excel():
    days = request.args.get('days', 30, type=int)
    orders = get_orders_for_period(days)

    wb = Workbook()
    ws = wb.active
    ws.title = f"Заказы за {days} дн."
    ws.append(["Номер заказа", "Дата", "Сумма", "Статус", "Блюда"])

    for order in orders:
        items = ', '.join(f"{item.menu_item.name} x{item.quantity}" for item in order.items)
        ws.append([
            order.order_number,
            order.created_at.strftime('%d.%m.%Y %H:%M'),
            order.total_price,
            order.status,
            items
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
@admin_required
def admin_orders_export_csv():
    days = request.args.get('days', 30, type=int)
    orders = get_orders_for_period(days)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Номер заказа", "Дата", "Сумма", "Статус", "Блюда"])
    for order in orders:
        items = ', '.join(f"{item.menu_item.name} x{item.quantity}" for item in order.items)
        writer.writerow([
            order.order_number,
            order.created_at.strftime('%d.%m.%Y %H:%M'),
            order.total_price,
            order.status,
            items
        ])

    output.seek(0)
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name=f'orders_{days}d.csv'
    )

@app.route('/admin/orders/export/print')
@admin_required
def admin_orders_export_print():
    days = request.args.get('days', 30, type=int)
    orders = get_orders_for_period(days)
    return render_template('admin/orders_print.html', orders=orders, days=days)

@app.route('/admin/order/<int:id>/print')
@admin_required
def admin_print_receipt(id):
    order = db.session.get(Order, id)
    if not order:
        abort(404)
    try:
        from printer import print_receipt
        print_receipt(order)
        flash('Чек отправлен на печать', 'success')
    except Exception as e:
        flash(f'Ошибка печати: {e}', 'danger')
    return redirect(url_for('admin_orders'))



#################################################
######-----для официантов------##################
#################################################
@app.route('/waiter')
def waiter_page():
    return render_template('waiter.html')

if __name__ == '__main__':
    app.run(host=os.getenv('BIND_HOST','127.0.0.1'),port=int(os.getenv('PORT','5000')),debug=False)