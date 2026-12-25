"""FIFO inventory valuation; historical movements remain unpriced, not zero."""
from alembic import op
import sqlalchemy as sa

revision='20261225_costs'
down_revision='20261225_recipes'
branch_labels=None
depends_on=None


def upgrade():
    with op.batch_alter_table('stock_movements') as b:
        b.add_column(sa.Column('cost_kopecks',sa.BigInteger()))
        b.add_column(sa.Column('known_cost_kopecks',sa.BigInteger()))
        b.add_column(sa.Column('unpriced_quantity_base',sa.BigInteger()))
        b.create_check_constraint('ck_stock_movement_cost',"(known_cost_kopecks IS NULL AND unpriced_quantity_base IS NULL AND cost_kopecks IS NULL) OR (known_cost_kopecks IS NOT NULL AND known_cost_kopecks BETWEEN 0 AND 9007199254740991 AND unpriced_quantity_base IS NOT NULL AND unpriced_quantity_base BETWEEN 0 AND abs(delta_base) AND ((unpriced_quantity_base=0 AND cost_kopecks IS NOT NULL AND cost_kopecks=known_cost_kopecks) OR (unpriced_quantity_base>0 AND cost_kopecks IS NULL)))")
    with op.batch_alter_table('recipe_consumptions') as b:
        b.add_column(sa.Column('actual_cost_kopecks',sa.BigInteger()))
        b.add_column(sa.Column('known_cost_kopecks',sa.BigInteger()))
        b.create_check_constraint('ck_recipe_consumption_cost',"(known_cost_kopecks IS NULL AND actual_cost_kopecks IS NULL) OR (known_cost_kopecks IS NOT NULL AND known_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_cost_kopecks IS NULL OR actual_cost_kopecks=known_cost_kopecks))")
    with op.batch_alter_table('order_items') as b:
        b.add_column(sa.Column('actual_food_cost_kopecks',sa.BigInteger()))
        b.add_column(sa.Column('known_food_cost_kopecks',sa.BigInteger()))
        b.create_check_constraint('ck_order_item_food_cost',"(known_food_cost_kopecks IS NULL AND actual_food_cost_kopecks IS NULL) OR (recipe_state='consumed' AND known_food_cost_kopecks IS NOT NULL AND known_food_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_food_cost_kopecks IS NULL OR actual_food_cost_kopecks=known_food_cost_kopecks))")
    op.create_table('stock_cost_layers',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id'),nullable=False),sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),
        sa.Column('origin',sa.String(12),nullable=False),sa.Column('source_movement_id',sa.Integer(),sa.ForeignKey('stock_movements.id')),sa.Column('source_layer_id',sa.Integer(),sa.ForeignKey('stock_cost_layers.id')),
        sa.Column('original_quantity_base',sa.BigInteger(),nullable=False),sa.Column('remaining_quantity_base',sa.BigInteger(),nullable=False),sa.Column('original_cost_kopecks',sa.BigInteger()),sa.Column('remaining_cost_kopecks',sa.BigInteger()),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("(origin='opening' AND source_movement_id IS NULL AND source_layer_id IS NULL) OR (origin IN ('receipt','inventory') AND source_movement_id IS NOT NULL AND source_layer_id IS NULL) OR (origin='transfer' AND source_movement_id IS NOT NULL AND source_layer_id IS NOT NULL)",name='ck_cost_layer_origin'),
        sa.CheckConstraint('original_quantity_base BETWEEN 1 AND 1000000000000 AND remaining_quantity_base BETWEEN 0 AND original_quantity_base AND revision>=0',name='ck_cost_layer_quantity'),
        sa.CheckConstraint('original_cost_kopecks IS NULL OR (original_cost_kopecks BETWEEN 0 AND 9007199254740991 AND remaining_cost_kopecks IS NOT NULL AND remaining_cost_kopecks<=original_cost_kopecks)',name='ck_cost_layer_original'),
        sa.CheckConstraint('remaining_cost_kopecks IS NULL OR (remaining_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (remaining_quantity_base>0 OR remaining_cost_kopecks=0))',name='ck_cost_layer_remaining'))
    op.create_index('ix_stock_cost_layers_fifo','stock_cost_layers',['warehouse_id','product_id','id'])
    for column in ('source_movement_id','source_layer_id'):op.create_index('ix_stock_cost_layers_'+column,'stock_cost_layers',[column])
    # Quantity is taken from the existing projection; cost and acquisition date
    # are not inferred. No stock movement, purchase or cash entry is fabricated.
    op.execute("INSERT INTO stock_cost_layers (warehouse_id,product_id,origin,original_quantity_base,remaining_quantity_base,revision,created_at) SELECT warehouse_id,product_id,'opening',quantity_base,quantity_base,0,CURRENT_TIMESTAMP FROM stock_balances WHERE quantity_base>0 ORDER BY warehouse_id,product_id")
    op.create_table('stock_cost_allocations',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('movement_id',sa.Integer(),sa.ForeignKey('stock_movements.id'),nullable=False),sa.Column('layer_id',sa.Integer(),sa.ForeignKey('stock_cost_layers.id'),nullable=False),
        sa.Column('quantity_base',sa.BigInteger(),nullable=False),sa.Column('cost_kopecks',sa.BigInteger()),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.UniqueConstraint('movement_id','layer_id',name='uq_cost_movement_layer'),sa.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND (cost_kopecks IS NULL OR cost_kopecks BETWEEN 0 AND 9007199254740991)',name='ck_cost_allocation_values'))
    for column in ('movement_id','layer_id'):op.create_index('ix_stock_cost_allocations_'+column,'stock_cost_allocations',[column])
    op.create_table('stock_cost_valuations',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('layer_id',sa.Integer(),sa.ForeignKey('stock_cost_layers.id'),nullable=False,unique=True),sa.Column('warehouse_name',sa.String(80),nullable=False),sa.Column('sku',sa.String(40),nullable=False),
        sa.Column('name',sa.String(120),nullable=False),sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('quantity_base',sa.BigInteger(),nullable=False),sa.Column('cost_kopecks',sa.BigInteger(),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),sa.Column('reason',sa.String(200),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND cost_kopecks BETWEEN 0 AND 1000000000000',name='ck_cost_valuation_values'))


def downgrade():
    raise RuntimeError('Downgrade would remove inventory valuation and cost history. Restore a reviewed backup instead.')
