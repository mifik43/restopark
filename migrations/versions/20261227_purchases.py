"""Add supplier orders and explicit receipt links; no historical stock changes."""
from alembic import op
import sqlalchemy as sa

revision='20261227_purchases'
down_revision='20261227_production'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('purchase_orders',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('number',sa.String(20),nullable=False,unique=True),
        sa.Column('supplier_id',sa.Integer(),sa.ForeignKey('stock_suppliers.id'),nullable=False),sa.Column('supplier_name',sa.String(120),nullable=False),
        sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id'),nullable=False),sa.Column('warehouse_name',sa.String(80),nullable=False),
        sa.Column('due_on',sa.Date(),nullable=False),sa.Column('status',sa.String(12),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),sa.Column('created_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('created_by_name',sa.String(80),nullable=False),
        sa.Column('approved_at',sa.DateTime()),sa.Column('approved_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('approved_by_name',sa.String(80)),
        sa.Column('closed_at',sa.DateTime()),sa.Column('closed_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('closed_by_name',sa.String(80)),sa.Column('closed_reason',sa.String(200)),
        sa.CheckConstraint('revision>=0',name='ck_purchase_revision'),sa.CheckConstraint("status IN ('draft','approved','partial','received','closed','cancelled')",name='ck_purchase_state'),
        sa.CheckConstraint("(approved_at IS NULL AND approved_by_id IS NULL AND approved_by_name IS NULL) OR (approved_at IS NOT NULL AND approved_by_id IS NOT NULL AND approved_by_name IS NOT NULL)",name='ck_purchase_approval'),
        sa.CheckConstraint("(status NOT IN ('draft','cancelled') OR (status='cancelled' OR approved_at IS NULL)) AND (status NOT IN ('approved','partial','received','closed') OR approved_at IS NOT NULL)",name='ck_purchase_approval_status'),
        sa.CheckConstraint("(status IN ('received','closed','cancelled') AND closed_at IS NOT NULL AND closed_by_id IS NOT NULL AND closed_by_name IS NOT NULL AND closed_reason IS NOT NULL) OR (status IN ('draft','approved','partial') AND closed_at IS NULL AND closed_by_id IS NULL AND closed_by_name IS NULL AND closed_reason IS NULL)",name='ck_purchase_closed'))
    op.create_index('ix_purchase_orders_supplier_id','purchase_orders',['supplier_id'])
    op.create_index('ix_purchase_orders_warehouse_id','purchase_orders',['warehouse_id'])
    op.create_index('ix_purchase_open_warehouse','purchase_orders',['warehouse_id','status','due_on'])
    op.create_table('purchase_lines',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('order_id',sa.Integer(),sa.ForeignKey('purchase_orders.id'),nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),
        sa.Column('sku',sa.String(40),nullable=False),sa.Column('name',sa.String(120),nullable=False),sa.Column('base_unit',sa.String(8),nullable=False),
        sa.Column('ordered_base',sa.BigInteger(),nullable=False),sa.Column('received_base',sa.BigInteger(),nullable=False,server_default='0'),
        sa.Column('planned_cost_kopecks',sa.BigInteger()),sa.UniqueConstraint('order_id','product_id',name='uq_purchase_line_product'),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs') AND ordered_base BETWEEN 1 AND 1000000000000 AND received_base BETWEEN 0 AND ordered_base AND (planned_cost_kopecks IS NULL OR planned_cost_kopecks BETWEEN 0 AND 1000000000000)",name='ck_purchase_line_values'))
    op.create_index('ix_purchase_lines_order_id','purchase_lines',['order_id'])
    op.create_index('ix_purchase_lines_product_id','purchase_lines',['product_id'])
    op.create_table('purchase_receipts',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('purchase_orders.id'),nullable=False),
        sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False,unique=True),
        sa.Column('invoice_key',sa.String(360),nullable=False),sa.UniqueConstraint('order_id','invoice_key',name='uq_purchase_invoice_order'))
    op.create_index('ix_purchase_receipts_order_id','purchase_receipts',['order_id'])
    op.create_table('purchase_operations',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('purchase_orders.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('operation_type',sa.String(12),nullable=False),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('detail',sa.JSON(),nullable=False),sa.Column('result',sa.JSON(),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('create','edit','approve','receive','close','cancel')",name='ck_purchase_operation'))
    op.create_index('ix_purchase_operations_order_id','purchase_operations',['order_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove supplier order and receipt history. Restore a reviewed backup instead.')
