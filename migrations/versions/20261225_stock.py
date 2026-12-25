"""Warehouse catalog, exact quantities, document audit and movement ledger."""
from alembic import op
import sqlalchemy as sa

revision='20261225_stock'
down_revision='20261225_cash_shifts'
branch_labels=None
depends_on=None


def upgrade():
    with op.batch_alter_table('staff_users') as b:
        b.drop_constraint('ck_staff_role',type_='check')
        b.create_check_constraint('ck_staff_role',"role IN ('admin','manager','cashier','kitchen','waiter','warehouse')")
    op.create_table('stock_products',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('sku',sa.String(40),nullable=False),
        sa.Column('sku_key',sa.String(80),nullable=False,unique=True),sa.Column('name',sa.String(120),nullable=False),
        sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('minimum_base',sa.BigInteger(),nullable=False,server_default='0'),
        sa.Column('active',sa.Boolean(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs')",name='ck_stock_product_unit'),
        sa.CheckConstraint('minimum_base BETWEEN 0 AND 1000000000000 AND revision >= 0',name='ck_stock_product_limits'))
    for table,limit,check in [('stock_warehouses',80,'ck_stock_warehouse_revision'),('stock_suppliers',120,'ck_stock_supplier_revision')]:
        op.create_table(table,sa.Column('id',sa.Integer(),primary_key=True),sa.Column('name',sa.String(limit),nullable=False),
            sa.Column('name_key',sa.String(limit*2),nullable=False,unique=True),sa.Column('active',sa.Boolean(),nullable=False),
            sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),sa.CheckConstraint('revision >= 0',name=check))
    op.create_table('stock_balances',
        sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id'),primary_key=True),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),primary_key=True),
        sa.Column('quantity_base',sa.BigInteger(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False),
        sa.CheckConstraint('quantity_base BETWEEN 0 AND 1000000000000 AND revision >= 0',name='ck_stock_balance_limits'))
    op.create_index('ix_stock_balances_product_id','stock_balances',['product_id'])
    op.create_table('stock_documents',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('number',sa.String(20),nullable=False,unique=True),
        sa.Column('doc_type',sa.String(20),nullable=False),sa.Column('status',sa.String(12),nullable=False),
        sa.Column('from_warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id')),sa.Column('from_warehouse_name',sa.String(80)),
        sa.Column('to_warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id')),sa.Column('to_warehouse_name',sa.String(80)),
        sa.Column('supplier_id',sa.Integer(),sa.ForeignKey('stock_suppliers.id')),sa.Column('supplier_name',sa.String(120)),
        sa.Column('reference',sa.String(120)),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.Column('created_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('created_by_name',sa.String(80),nullable=False),
        sa.Column('posted_at',sa.DateTime()),sa.Column('posted_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('posted_by_name',sa.String(80)),
        sa.Column('voided_at',sa.DateTime()),sa.Column('voided_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('voided_by_name',sa.String(80)),
        sa.CheckConstraint('revision >= 0',name='ck_stock_doc_revision'),
        sa.CheckConstraint("(doc_type='receipt' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NOT NULL) OR (doc_type='transfer' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NOT NULL AND from_warehouse_id<>to_warehouse_id AND supplier_id IS NULL) OR (doc_type='writeoff' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NULL AND supplier_id IS NULL) OR (doc_type='inventory' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NULL)",name='ck_stock_document_type'),
        sa.CheckConstraint("(status='draft' AND posted_at IS NULL AND posted_by_id IS NULL AND posted_by_name IS NULL AND voided_at IS NULL AND voided_by_id IS NULL AND voided_by_name IS NULL) OR (status='posted' AND posted_at IS NOT NULL AND posted_by_id IS NOT NULL AND posted_by_name IS NOT NULL AND voided_at IS NULL AND voided_by_id IS NULL AND voided_by_name IS NULL) OR (status='void' AND posted_at IS NULL AND posted_by_id IS NULL AND posted_by_name IS NULL AND voided_at IS NOT NULL AND voided_by_id IS NOT NULL AND voided_by_name IS NOT NULL)",name='ck_stock_document_status'))
    for column in ('from_warehouse_id','to_warehouse_id','supplier_id'):
        op.create_index('ix_stock_documents_'+column,'stock_documents',[column])
    op.create_table('stock_document_lines',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),sa.Column('sku',sa.String(40),nullable=False),
        sa.Column('name',sa.String(120),nullable=False),sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('input_unit',sa.String(8),nullable=False),
        sa.Column('input_quantity',sa.String(24),nullable=False),sa.Column('quantity_base',sa.BigInteger(),nullable=False),
        sa.Column('expected_base',sa.BigInteger()),sa.Column('expected_revision',sa.Integer()),sa.Column('delta_base',sa.BigInteger()),
        sa.Column('receipt_cost_kopecks',sa.BigInteger()),sa.UniqueConstraint('document_id','product_id',name='uq_stock_document_product'),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs') AND input_unit IN ('kg','g','l','ml','pcs')",name='ck_stock_line_unit'),
        sa.CheckConstraint('quantity_base BETWEEN 0 AND 1000000000000 AND (expected_base IS NULL OR expected_base BETWEEN 0 AND 1000000000000) AND (expected_revision IS NULL OR expected_revision >= 0) AND (receipt_cost_kopecks IS NULL OR receipt_cost_kopecks BETWEEN 0 AND 1000000000000)',name='ck_stock_line_limits'),
        sa.CheckConstraint('(expected_base IS NULL AND expected_revision IS NULL) OR (expected_base IS NOT NULL AND expected_revision IS NOT NULL)',name='ck_stock_line_baseline'),
        sa.CheckConstraint('delta_base IS NULL OR delta_base BETWEEN -1000000000000 AND 1000000000000',name='ck_stock_line_delta'))
    for column in ('document_id','product_id'):op.create_index('ix_stock_document_lines_'+column,'stock_document_lines',[column])
    op.create_table('stock_movements',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False),
        sa.Column('line_id',sa.Integer(),sa.ForeignKey('stock_document_lines.id'),nullable=False),sa.Column('document_number',sa.String(20),nullable=False),
        sa.Column('document_type',sa.String(20),nullable=False),sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id'),nullable=False),
        sa.Column('warehouse_name',sa.String(80),nullable=False),sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),
        sa.Column('sku',sa.String(40),nullable=False),sa.Column('name',sa.String(120),nullable=False),sa.Column('base_unit',sa.String(8),nullable=False),
        sa.Column('delta_base',sa.BigInteger(),nullable=False),sa.Column('balance_after',sa.BigInteger(),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.UniqueConstraint('line_id','warehouse_id',name='uq_stock_movement_line_warehouse'),
        sa.CheckConstraint('delta_base <> 0 AND delta_base BETWEEN -1000000000000 AND 1000000000000 AND balance_after BETWEEN 0 AND 1000000000000',name='ck_stock_movement_limits'),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs') AND document_type IN ('receipt','transfer','writeoff','inventory')",name='ck_stock_movement_type'))
    for column in ('document_id','warehouse_id','product_id'):op.create_index('ix_stock_movements_'+column,'stock_movements',[column])
    op.create_table('stock_operations',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False),sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),sa.Column('operation_type',sa.String(20),nullable=False),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('detail',sa.JSON(),nullable=False),sa.Column('result',sa.JSON(),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('create','edit','post','void')",name='ck_stock_operation_type'))
    op.create_index('ix_stock_operations_document_id','stock_operations',['document_id'])
    # No stock quantities are inferred from the existing restaurant menu.


def downgrade():
    raise RuntimeError('Downgrade would remove inventory history. Restore a reviewed backup instead.')
