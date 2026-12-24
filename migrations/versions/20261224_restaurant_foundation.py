"""Add staff, traceable order events, idempotency and separate payment metadata."""
from alembic import op
import sqlalchemy as sa

revision = '20261224_foundation'
down_revision = '0a7bd64e2ff6'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('staff_users',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('username', sa.String(80), nullable=False, unique=True),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('role', sa.String(20), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('session_version', sa.Integer(), nullable=False),
        sa.CheckConstraint("role IN ('admin','manager','cashier','kitchen','waiter')", name='ck_staff_role'))
    op.create_table('login_rate_limits',
        sa.Column('key',sa.String(64),primary_key=True),
        sa.Column('bucket',sa.Integer(),primary_key=True),
        sa.Column('attempts',sa.Integer(),nullable=False))
    op.create_index('ix_login_rate_limits_bucket','login_rate_limits',['bucket'])
    # Nullable additive columns deliberately do not invent facts about legacy payments.
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('request_key', sa.String(36), nullable=True))
        b.add_column(sa.Column('request_digest', sa.String(64), nullable=True))
        b.add_column(sa.Column('guest_scope', sa.String(64), nullable=True))
        b.add_column(sa.Column('payment_method', sa.String(30), nullable=True))
        b.add_column(sa.Column('paid_at', sa.DateTime(), nullable=True))
        b.add_column(sa.Column('paid_by_id', sa.Integer(), nullable=True))
        b.create_unique_constraint('uq_orders_request_key', ['request_key'])
        b.create_foreign_key('fk_orders_paid_by', 'staff_users', ['paid_by_id'], ['id'])
    op.add_column('order_items', sa.Column('item_name', sa.String(200), nullable=True))
    op.execute(sa.text('UPDATE order_items SET item_name = (SELECT name FROM menu_items WHERE menu_items.id = order_items.menu_item_id) WHERE item_name IS NULL'))
    op.add_column('game_sessions', sa.Column('guest_scope', sa.String(64), nullable=True))
    op.create_table('order_events',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('orders.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id')),
        sa.Column('event_type',sa.String(30),nullable=False),
        sa.Column('detail',sa.String(100),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False))
    op.create_index('ix_order_events_order_id','order_events',['order_id'])


def downgrade():
    # Removing payment/audit metadata would destroy the new history. Keep a
    # backup and use a separate, reviewed restoration procedure instead.
    raise RuntimeError('Downgrade would destroy order audit and payment records; restore a reviewed backup instead.')
