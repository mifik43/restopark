"""Kitchen stations, fulfillment per line, modifier snapshots and stop-list."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_kds'
down_revision = '20261225_pos_visits'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('kitchen_stations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('name_key', sa.String(160), nullable=False, unique=True),
        sa.Column('active', sa.Boolean(), nullable=False))
    with op.batch_alter_table('menu_items') as b:
        b.add_column(sa.Column('stop_listed', sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column('catalog_revision', sa.Integer(), nullable=False, server_default='0'))
        b.add_column(sa.Column('station_id', sa.Integer()))
        b.create_foreign_key('fk_menu_station','kitchen_stations',['station_id'],['id'])
        b.create_index('ix_menu_items_station_id',['station_id'])
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('fulfillment_revision', sa.Integer(), nullable=False, server_default='0'))
    with op.batch_alter_table('order_items') as b:
        b.add_column(sa.Column('base_price', sa.Integer()))
        b.add_column(sa.Column('station_id', sa.Integer()))
        b.add_column(sa.Column('station_name', sa.String(80)))
        b.add_column(sa.Column('status', sa.String(20), nullable=False, server_default='confirmed'))
        b.add_column(sa.Column('started_at', sa.DateTime()))
        b.add_column(sa.Column('ready_at', sa.DateTime()))
        b.add_column(sa.Column('served_at', sa.DateTime()))
        b.create_foreign_key('fk_order_item_station','kitchen_stations',['station_id'],['id'])
        b.create_index('ix_order_items_station_id',['station_id'])
        b.create_check_constraint('ck_order_item_status',"status IN ('confirmed','cooking','ready','completed')")
    # Preserve pre-KDS order status and price, without inventing timestamps or stations.
    op.execute("""UPDATE order_items SET base_price=price, status=COALESCE((SELECT CASE
        WHEN orders.status IN ('cooking','ready','completed') THEN orders.status ELSE 'confirmed' END
        FROM orders WHERE orders.id=order_items.order_id),'confirmed')""")
    op.create_table('modifier_groups',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('menu_item_id', sa.Integer(), sa.ForeignKey('menu_items.id'), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('min_select', sa.Integer(), nullable=False),
        sa.Column('max_select', sa.Integer(), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.CheckConstraint('min_select >= 0 AND max_select >= min_select AND max_select <= 24', name='ck_modifier_group_limits'))
    op.create_index('ix_modifier_groups_menu_item_id','modifier_groups',['menu_item_id'])
    op.create_table('modifier_options',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('group_id', sa.Integer(), sa.ForeignKey('modifier_groups.id'), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('price_delta', sa.Integer(), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=False),
        sa.CheckConstraint('price_delta BETWEEN 0 AND 1000000',name='ck_modifier_price'))
    op.create_index('ix_modifier_options_group_id','modifier_options',['group_id'])
    op.create_table('order_item_modifiers',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_item_id', sa.Integer(), sa.ForeignKey('order_items.id'), nullable=False),
        sa.Column('option_id', sa.Integer(), sa.ForeignKey('modifier_options.id'), nullable=False),
        sa.Column('group_name', sa.String(80), nullable=False),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('price_delta', sa.Integer(), nullable=False),
        sa.UniqueConstraint('order_item_id','option_id',name='uq_order_item_modifier'))
    op.create_index('ix_order_item_modifiers_order_item_id','order_item_modifiers',['order_item_id'])
    op.create_table('order_item_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_item_id', sa.Integer(), sa.ForeignKey('order_items.id'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('order_item_id','status',name='uq_item_event_status'))
    op.create_index('ix_order_item_events_order_item_id','order_item_events',['order_item_id'])
    op.create_table('catalog_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('menu_item_id', sa.Integer(), sa.ForeignKey('menu_items.id'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('event_type', sa.String(30), nullable=False),
        sa.Column('detail', sa.String(100), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False))
    op.create_index('ix_catalog_events_menu_item_id','catalog_events',['menu_item_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove kitchen and modifier history. Restore a reviewed backup instead.')
