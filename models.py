from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone

db = SQLAlchemy()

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
    order = db.Column(db.Integer, default=0)
    category_id = db.Column(db.Integer, db.ForeignKey('categories.id'), nullable=False)
    estimated_time = db.Column(db.Integer, default=15)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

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
            'is_available': self.is_available,
            'order': self.order,
            'category_id': self.category_id,
            'estimated_time': self.estimated_time
        }

class Order(db.Model):
    __tablename__ = 'orders'
    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(20), unique=True, nullable=False)
    status = db.Column(db.String(20), default='confirmed')
    paid = db.Column(db.Boolean, default=False)
    request_key = db.Column(db.String(36), unique=True)
    request_digest = db.Column(db.String(64))
    guest_scope = db.Column(db.String(64))
    payment_method = db.Column(db.String(30))
    paid_at = db.Column(db.DateTime)
    paid_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    total_price = db.Column(db.Integer, nullable=False)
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

    def to_dict(self):
        return {
            'id': self.id,
            'order_number': self.order_number,
            'status': self.fulfillment_status,
            'paid': bool(self.paid),
            'payment_status': self.payment_status,
            'created_at': self.created_at.replace(tzinfo=timezone.utc).isoformat() if self.created_at.tzinfo is None else self.created_at.isoformat(),
            'total_price': self.total_price,
            'customer_name': self.customer_name,
            'serve_time': self.serve_time,
            'is_main_order': self.is_main_order,
            'items': [item.to_dict() for item in self.items]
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

    @property
    def display_name(self):
        return self.item_name or (self.menu_item.name if self.menu_item else 'Удалённое блюдо')

    def to_dict(self):
        return {
            'id': self.id,
            'menu_item_id': self.menu_item_id,
            'name': self.display_name,
            'quantity': self.quantity,
            'price': self.price,
            'estimated_time': self.estimated_time
        }

class GameSession(db.Model):
    __tablename__ = 'game_sessions'
    id = db.Column(db.Integer, primary_key=True)
    game_id = db.Column(db.String(50), nullable=False)
    start_time = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    end_time = db.Column(db.DateTime, nullable=True)
    guest_scope = db.Column(db.String(64))

class HelpRequest(db.Model):
    __tablename__ = 'help_requests'
    id = db.Column(db.Integer, primary_key=True)
    table_number = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    resolved = db.Column(db.Boolean, default=False)

class StaffUser(db.Model):
    __tablename__ = 'staff_users'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=1)
    __table_args__ = (db.CheckConstraint("role IN ('admin','manager','cashier','kitchen','waiter')", name='ck_staff_role'),)


class OrderEvent(db.Model):
    __tablename__ = 'order_events'
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'))
    event_type = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


class LoginRateLimit(db.Model):
    __tablename__ = 'login_rate_limits'
    key = db.Column(db.String(64), primary_key=True)
    bucket = db.Column(db.Integer, primary_key=True)
    attempts = db.Column(db.Integer, nullable=False)
    __table_args__ = (db.Index('ix_login_rate_limits_bucket', 'bucket'),)
