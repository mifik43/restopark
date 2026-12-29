from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone

db = SQLAlchemy()


def utc_iso(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat() if value.tzinfo is None else value.isoformat()


class KitchenStation(db.Model):
    __tablename__ = 'kitchen_stations'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(160), unique=True, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'active': self.active}


class Category(db.Model):
    __tablename__ = 'categories'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    slug = db.Column(db.String(100), unique=True, nullable=False)
    order = db.Column(db.Integer, default=0)
    parent_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=True)
    parent = db.relationship('Category', remote_side=[id], backref='subcategories')
    items = db.relationship('MenuItem', backref='category', lazy='dynamic', cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'slug': self.slug,
            'order': self.order,
            'parent_id': self.parent_id
        }

class MenuItem(db.Model):
    __tablename__ = 'menu_items'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Integer, nullable=False)
    weight = db.Column(db.String(50))
    volume = db.Column(db.String(50))
    calories = db.Column(db.String(50))
    proteins = db.Column(db.String(20))
    fats = db.Column(db.String(20))
    carbs = db.Column(db.String(20))
    image_path = db.Column(db.String(500))
    icon_class = db.Column(db.String(100), default='fa-utensils')
    alcohol_content = db.Column(db.String(20))
    is_available = db.Column(db.Boolean, default=True)
    stop_listed = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('false'))
    station_id = db.Column(db.Integer, db.ForeignKey('kitchen_stations.id'), index=True)
    station = db.relationship('KitchenStation')
    modifier_groups = db.relationship('ModifierGroup', primaryjoin='and_(MenuItem.id == ModifierGroup.menu_item_id, ModifierGroup.active == True)', order_by='ModifierGroup.id', viewonly=True, lazy='selectin')
    catalog_revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')

    @property
    def available_for_order(self):
        return bool(self.is_available) and not self.stop_listed

    order = db.Column(db.Integer, default=0)
    category_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False)
    estimated_time = db.Column(db.Integer, default=15)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'price': self.price,
            'weight': self.weight,
            'volume': self.volume,
            'calories': self.calories,
            'proteins': self.proteins,
            'fats': self.fats,
            'carbs': self.carbs,
            'image_path': self.image_path,
            'icon_class': self.icon_class,
            'alcohol_content': self.alcohol_content,
            'is_available': self.available_for_order,
            'published': bool(self.is_available),
            'stop_listed': self.stop_listed,
            'station_id': self.station_id,
            'station_name': self.station.name if self.station else None,
            'modifier_groups': [group.to_dict() for group in self.modifier_groups],
            'catalog_revision': self.catalog_revision,
            'order': self.order,
            'category_id': self.category_id,
            'estimated_time': self.estimated_time
        }

class ModifierGroup(db.Model):
    __tablename__ = 'modifier_groups'
    id = db.Column(db.Integer, primary_key=True)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_items.id'), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    min_select = db.Column(db.Integer, nullable=False)
    max_select = db.Column(db.Integer, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    options = db.relationship('ModifierOption', order_by='ModifierOption.id', lazy='selectin')
    __table_args__ = (db.CheckConstraint('min_select >= 0 AND max_select >= min_select AND max_select <= 24', name='ck_modifier_group_limits'),)

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'min_select': self.min_select,
                'max_select': self.max_select, 'options': [option.to_dict() for option in self.options]}


class ModifierOption(db.Model):
    __tablename__ = 'modifier_options'
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey('modifier_groups.id'), nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    price_delta = db.Column(db.Integer, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (db.CheckConstraint('price_delta BETWEEN 0 AND 1000000', name='ck_modifier_price'),)

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'price_delta': self.price_delta, 'active': self.active}


class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(20), unique=True, nullable=False)
    status = db.Column(db.String(20), default='confirmed')
    fulfillment_revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    paid = db.Column(db.Boolean, default=False)
    request_key = db.Column(db.String(36), unique=True)
    request_digest = db.Column(db.String(64))
    guest_scope = db.Column(db.String(64))
    payment_method = db.Column(db.String(30))
    paid_at = db.Column(db.DateTime)
    paid_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    cash_shift_id = db.Column(db.Integer, db.ForeignKey('cash_shifts.id'), index=True)
    visit_id = db.Column(db.Integer, db.ForeignKey('dining_visits.id'), index=True)
    source = db.Column(db.String(20))
    visit = db.relationship('DiningVisit')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    total_price = db.Column(db.Integer, nullable=False)
    original_total_price = db.Column(db.Integer)
    discount_amount = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    financial_revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    split_from_order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), index=True)
    course_group_key = db.Column(db.String(36), index=True)  # stable across financial splits
    __table_args__ = (db.CheckConstraint('discount_amount >= 0 AND financial_revision >= 0',name='ck_order_financial'),)

    @property
    def subtotal_price(self):
        return self.total_price + self.discount_amount

    @property
    def original_total(self):
        return self.original_total_price if self.original_total_price is not None else self.total_price
    customer_name = db.Column(db.String(100), default='Гость')
    serve_time = db.Column(db.String(20), default='now')
    is_main_order = db.Column(db.Boolean, default=True)

    items = db.relationship('OrderItem', backref='order', lazy='dynamic', cascade='all, delete-orphan')

    @property
    def fulfillment_status(self):
        return 'confirmed' if self.status == 'paid' else self.status

    @property
    def payment_status(self):
        if self.paid and self.payment_method and self.paid_at:
            return 'recorded'
        return 'legacy_unverified' if self.paid else 'unpaid'

    @property
    def table_label(self):
        return self.visit.table_label if self.visit else None

    @property
    def room_name(self):
        return self.visit.room_name if self.visit else None

    def to_dict(self,include_recipe_details=True):
        return {
            'id': self.id,
            'order_number': self.order_number,
            'visit_id': self.visit_id,
            'table_label': self.table_label,
            'room_name': self.room_name,
            'source': self.source or 'legacy',
            'status': self.fulfillment_status,
            'paid': bool(self.paid),
            'payment_status': self.payment_status,
            'payment_method': self.payment_method,
            'cash_shift_id': self.cash_shift_id,
            'created_at': utc_iso(self.created_at),
            'total_price': self.total_price,
            'subtotal_price': self.subtotal_price,
            'discount_amount': self.discount_amount,
            'original_total_price': self.original_total,
            'financial_revision': self.financial_revision,
            'split_from_order_id': self.split_from_order_id,
            'customer_name': self.customer_name,
            'serve_time': self.serve_time,
            'is_main_order': self.is_main_order,
            'items': [item.to_dict(include_recipe_details) for item in self.items]
        }

class OrderItem(db.Model):
    __tablename__ = 'order_items'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_items.id'), nullable=False)
    item_name = db.Column(db.String(200))
    quantity = db.Column(db.Integer, default=1)
    price = db.Column(db.Integer, nullable=False)
    estimated_time = db.Column(db.Integer, default=15)

    menu_item = db.relationship('MenuItem')
    base_price = db.Column(db.Integer)
    station_id = db.Column(db.Integer, db.ForeignKey('kitchen_stations.id'), index=True)
    station_name = db.Column(db.String(80))
    status = db.Column(db.String(20), nullable=False, default='confirmed', server_default='confirmed')
    course_number = db.Column(db.Integer, nullable=False, default=1, server_default='1')
    course_held = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    course_released_at = db.Column(db.DateTime)
    started_at = db.Column(db.DateTime)
    ready_at = db.Column(db.DateTime)
    served_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    cancelled_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    cancel_reason = db.Column(db.String(200))
    split_from_item_id = db.Column(db.Integer, db.ForeignKey('order_items.id'), index=True)
    modifiers = db.relationship('OrderItemModifier', order_by='OrderItemModifier.id', cascade='all, delete-orphan', lazy='selectin')
    recipe_version_id = db.Column(db.Integer, db.ForeignKey('recipe_versions.id'), index=True)
    recipe_state = db.Column(db.String(12), nullable=False, default='legacy', server_default='legacy')
    consumption_document_id = db.Column(db.Integer, db.ForeignKey('stock_documents.id'), index=True)
    actual_food_cost_kopecks = db.Column(db.BigInteger)
    known_food_cost_kopecks = db.Column(db.BigInteger)
    recipe_version = db.relationship('RecipeVersion', lazy='selectin')
    consumption_document = db.relationship('StockDocument', lazy='selectin')
    recipe_ingredients = db.relationship('OrderItemRecipeIngredient', order_by='OrderItemRecipeIngredient.id', cascade='all, delete-orphan', lazy='selectin')
    __table_args__ = (
        db.CheckConstraint("status IN ('confirmed','cooking','ready','completed','cancelled')", name='ck_order_item_status'),
        db.CheckConstraint('course_number BETWEEN 1 AND 6', name='ck_order_item_course_number'),
        db.CheckConstraint("NOT course_held OR (course_number > 1 AND status = 'confirmed' AND course_released_at IS NULL)",name='ck_order_item_course_hold'),
        db.CheckConstraint("course_number = 1 OR course_held OR course_released_at IS NOT NULL OR status = 'cancelled'",name='ck_order_item_course_release'),
        db.CheckConstraint("status <> 'cancelled' OR (cancelled_at IS NOT NULL AND cancelled_by_id IS NOT NULL AND cancel_reason IS NOT NULL)",name='ck_order_item_cancel_audit'),
        db.CheckConstraint("(recipe_state IN ('legacy','missing') AND recipe_version_id IS NULL AND consumption_document_id IS NULL) OR (recipe_state='planned' AND recipe_version_id IS NOT NULL AND consumption_document_id IS NULL) OR (recipe_state='consumed' AND recipe_version_id IS NOT NULL AND consumption_document_id IS NOT NULL)",name='ck_order_item_recipe_state'),
        db.CheckConstraint("(known_food_cost_kopecks IS NULL AND actual_food_cost_kopecks IS NULL) OR (recipe_state='consumed' AND known_food_cost_kopecks IS NOT NULL AND known_food_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_food_cost_kopecks IS NULL OR actual_food_cost_kopecks=known_food_cost_kopecks))",name='ck_order_item_food_cost'),
    )

    @property
    def configured_name(self):
        suffix = ', '.join(f'{m.group_name}: {m.name}' for m in self.modifiers)
        return f'{self.display_name} ({suffix})' if suffix else self.display_name


    @property
    def display_name(self):
        return self.item_name or (self.menu_item.name if self.menu_item else 'Удалённое блюдо')

    def to_dict(self,include_recipe_details=True):
        return {
            'id': self.id,
            'menu_item_id': self.menu_item_id,
            'name': self.display_name,
            'quantity': self.quantity,
            'price': self.price,
            'estimated_time': self.estimated_time,
            'base_price': self.base_price if self.base_price is not None else self.price,
            'station_id': self.station_id,
            'station_name': self.station_name,
            'status': self.status,
            'course_number': self.course_number,
            'course_held': bool(self.course_held),
            'course_released_at': utc_iso(self.course_released_at),
            'started_at': utc_iso(self.started_at),
            'ready_at': utc_iso(self.ready_at),
            'served_at': utc_iso(self.served_at),
            'cancelled_at': utc_iso(self.cancelled_at),
            'cancel_reason': self.cancel_reason,
            'split_from_item_id': self.split_from_item_id,
            'modifiers': [modifier.to_dict() for modifier in self.modifiers],
            'recipe_state': self.recipe_state,
            'recipe_version_id': self.recipe_version_id,
            'recipe_version_number': self.recipe_version.version_number if self.recipe_version else None,
            'recipe_output_label': self.recipe_version.output_label if self.recipe_version else None,
            'recipe_instructions': self.recipe_version.instructions if include_recipe_details and self.recipe_version else None,
            'recipe_warehouse_name': self.recipe_version.warehouse_name if self.recipe_version else None,
            'recipe_ingredients': [ingredient.to_dict() for ingredient in self.recipe_ingredients] if include_recipe_details else [],
            'consumption_document_id': self.consumption_document_id,
            'consumption_document_number': self.consumption_document.number if self.consumption_document else None,
        }


class OrderItemModifier(db.Model):
    __tablename__ = 'order_item_modifiers'
    id = db.Column(db.Integer, primary_key=True)
    order_item_id = db.Column(db.Integer, db.ForeignKey('order_items.id'), nullable=False, index=True)
    option_id = db.Column(db.Integer, db.ForeignKey('modifier_options.id'), nullable=False)
    group_name = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    price_delta = db.Column(db.Integer, nullable=False)
    __table_args__ = (db.UniqueConstraint('order_item_id', 'option_id', name='uq_order_item_modifier'),)

    def to_dict(self):
        return {'option_id': self.option_id, 'group_name': self.group_name, 'name': self.name, 'price_delta': self.price_delta}


class OrderItemEvent(db.Model):
    __tablename__ = 'order_item_events'
    id = db.Column(db.Integer, primary_key=True)
    order_item_id = db.Column(db.Integer, db.ForeignKey('order_items.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    status = db.Column(db.String(20), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False)
    __table_args__ = (db.UniqueConstraint('order_item_id', 'status', name='uq_item_event_status'),)


class CatalogEvent(db.Model):
    __tablename__ = 'catalog_events'
    id = db.Column(db.Integer, primary_key=True)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_items.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    event_type = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class GameSession(db.Model):
    __tablename__ = 'game_sessions'
    id = db.Column(db.Integer, primary_key=True)
    game_id = db.Column(db.String(50), nullable=False)
    start_time = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    end_time = db.Column(db.DateTime, nullable=True)
    guest_scope = db.Column(db.String(64))

class HelpRequest(db.Model):
    __tablename__ = 'help_requests'
    id = db.Column(db.Integer, primary_key=True)
    table_number = db.Column(db.String(20), nullable=True)
    visit_id = db.Column(db.Integer, db.ForeignKey('dining_visits.id'), index=True)
    visit = db.relationship('DiningVisit')
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    resolved = db.Column(db.Boolean, default=False)

class StaffUser(db.Model):
    __tablename__ = 'staff_users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    __table_args__ = (db.CheckConstraint("role IN ('admin','manager','cashier','kitchen','waiter','warehouse')", name='ck_staff_role'),)


class OrderEvent(db.Model):
    __tablename__ = 'order_events'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    event_type = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class LoginRateLimit(db.Model):
    __tablename__ = 'login_rate_limits'
    key = db.Column(db.String(64), primary_key=True)
    bucket = db.Column(db.Integer, primary_key=True)
    attempts = db.Column(db.Integer, nullable=False)
    __table_args__ = (db.Index('ix_login_rate_limits_bucket', 'bucket'),)


class DiningRoom(db.Model):
    __tablename__ = 'dining_rooms'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(160), unique=True, nullable=False)


class DiningTable(db.Model):
    __tablename__ = 'dining_tables'
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey('dining_rooms.id'), nullable=False, index=True)
    label = db.Column(db.String(20), nullable=False)
    label_key = db.Column(db.String(40), nullable=False)
    seats = db.Column(db.Integer, nullable=False, default=4)
    x = db.Column(db.Integer, nullable=False)
    y = db.Column(db.Integer, nullable=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    revision = db.Column(db.Integer, nullable=False, default=0)
    room = db.relationship('DiningRoom')
    __table_args__ = (
        db.UniqueConstraint('room_id', 'label_key', name='uq_dining_table_label'),
        db.UniqueConstraint('room_id', 'x','y', name='uq_dining_table_cell'),
        db.CheckConstraint('seats BETWEEN 1 AND 30', name='ck_dining_table_seats'),
        db.CheckConstraint('x BETWEEN 1 AND 12 AND y BETWEEN 1 AND 12', name='ck_dining_table_grid'),
    )


class DiningVisit(db.Model):
    __tablename__ = 'dining_visits'
    id = db.Column(db.Integer, primary_key=True)
    table_id = db.Column(db.Integer, db.ForeignKey('dining_tables.id'), nullable=False, index=True)
    table_label = db.Column(db.String(20), nullable=False)
    room_name = db.Column(db.String(80), nullable=False)
    opened_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    closed_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    opened_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    closed_at = db.Column(db.DateTime)
    guest_token_hash = db.Column(db.String(64), unique=True)
    guest_token_expires_at = db.Column(db.DateTime)
    revision = db.Column(db.Integer, nullable=False, default=0)
    table = db.relationship('DiningTable')
    __table_args__ = (
        db.Index('uq_dining_visits_open_table','table_id',unique=True,postgresql_where=db.text('closed_at IS NULL'),sqlite_where=db.text('closed_at IS NULL')),
    )


class VisitEvent(db.Model):
    __tablename__ = 'visit_events'
    id = db.Column(db.Integer, primary_key=True)
    visit_id = db.Column(db.Integer, db.ForeignKey('dining_visits.id'), nullable=False,index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    event_type = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


class BillOperation(db.Model):
    """Append-only audit + idempotency receipt for staff bill mutations."""
    __tablename__ = 'bill_operations'
    id = db.Column(db.Integer, primary_key=True)
    request_key = db.Column(db.String(36), nullable=False, unique=True)
    request_digest = db.Column(db.String(64), nullable=False)
    visit_id = db.Column(db.Integer, db.ForeignKey('dining_visits.id'), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    operation_type = db.Column(db.String(20), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    detail = db.Column(db.JSON, nullable=False)
    result = db.Column(db.JSON, nullable=False)
    __table_args__ = (db.CheckConstraint("operation_type IN ('transfer','split','cancel','discount')",name='ck_bill_operation_type'),
                      db.Index('ix_bill_operations_type_created','operation_type','created_at'))
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def to_dict(self):
        return {'id': self.id, 'type': self.operation_type, 'visit_id': self.visit_id, 'order_id': self.order_id,
                'actor': self.actor_name, 'reason': self.reason,
                'detail': self.detail, 'created_at': utc_iso(self.created_at)}


class CashRegister(db.Model):
    __tablename__ = 'cash_registers'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(160), nullable=False, unique=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    __table_args__ = (db.CheckConstraint('revision >= 0',name='ck_cash_register_revision'),)


class CashShift(db.Model):
    __tablename__ = 'cash_shifts'
    id = db.Column(db.Integer, primary_key=True)
    register_id = db.Column(db.Integer, db.ForeignKey('cash_registers.id'), nullable=False, index=True)
    register_name = db.Column(db.String(80), nullable=False)
    opened_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    opened_by_name = db.Column(db.String(80), nullable=False)
    opened_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    opening_cash = db.Column(db.Integer, nullable=False)
    opening_reason = db.Column(db.String(200))
    closed_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    closed_by_name = db.Column(db.String(80))
    closed_at = db.Column(db.DateTime)
    expected_at_close = db.Column(db.Integer)
    counted_cash = db.Column(db.Integer)
    difference = db.Column(db.Integer)
    close_reason = db.Column(db.String(200))
    revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    __table_args__ = (
        db.Index('uq_cash_shifts_open_register','register_id',unique=True,postgresql_where=db.text('closed_at IS NULL'),sqlite_where=db.text('closed_at IS NULL')),
        db.CheckConstraint('opening_cash >= 0 AND revision >= 0',name='ck_cash_shift_open'),
        db.CheckConstraint("(closed_at IS NULL AND closed_by_id IS NULL AND closed_by_name IS NULL AND expected_at_close IS NULL AND counted_cash IS NULL AND difference IS NULL AND close_reason IS NULL) OR (closed_at IS NOT NULL AND closed_by_id IS NOT NULL AND closed_by_name IS NOT NULL AND expected_at_close IS NOT NULL AND expected_at_close >= 0 AND counted_cash IS NOT NULL AND counted_cash >= 0 AND difference IS NOT NULL AND difference = counted_cash - expected_at_close AND close_reason IS NOT NULL)",name='ck_cash_shift_close'),
    )


class CashMovement(db.Model):
    __tablename__ = 'cash_movements'
    id = db.Column(db.Integer, primary_key=True)
    shift_id = db.Column(db.Integer, db.ForeignKey('cash_shifts.id'), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), unique=True)
    order_number = db.Column(db.String(20))
    kind = db.Column(db.String(20), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    __table_args__ = (
        db.CheckConstraint('amount > 0',name='ck_cash_movement_amount'),
        db.CheckConstraint("(kind = 'sale' AND order_id IS NOT NULL AND order_number IS NOT NULL) OR (kind IN ('deposit','withdrawal') AND order_id IS NULL AND order_number IS NULL)",name='ck_cash_movement_kind'),
    )

    def to_dict(self):
        return {'id':self.id,'kind':self.kind,'amount':self.amount,'actor':self.actor_name,
                'reason':self.reason,'order_id':self.order_id,'order_number':self.order_number,
                'created_at':utc_iso(self.created_at)}


class CashOperation(db.Model):
    """Immutable receipt for shift open, manual movements and reconciliation."""
    __tablename__ = 'cash_operations'
    id = db.Column(db.Integer, primary_key=True)
    request_key = db.Column(db.String(36), nullable=False, unique=True)
    request_digest = db.Column(db.String(64), nullable=False)
    shift_id = db.Column(db.Integer, db.ForeignKey('cash_shifts.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    operation_type = db.Column(db.String(20), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    detail = db.Column(db.JSON, nullable=False)
    result = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    __table_args__ = (db.CheckConstraint("operation_type IN ('open','deposit','withdrawal','close')",name='ck_cash_operation_type'),)

    def to_dict(self):
        return {'id':self.id,'type':self.operation_type,'actor':self.actor_name,'reason':self.reason,
                'detail':self.detail,'created_at':utc_iso(self.created_at)}
