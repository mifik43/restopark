"""Add supplier return links and explicit supplier financial journal (empty)."""
from alembic import op
import sqlalchemy as sa

revision='20261227_settlements'
down_revision='20261227_suppliers'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('supplier_returns',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False,unique=True),
        sa.Column('receipt_document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False),sa.Column('receipt_movement_id',sa.Integer(),sa.ForeignKey('stock_movements.id'),nullable=False),
        sa.Column('layer_id',sa.Integer(),sa.ForeignKey('stock_cost_layers.id'),nullable=False),sa.Column('supplier_id',sa.Integer(),sa.ForeignKey('stock_suppliers.id'),nullable=False),
        sa.Column('supplier_name',sa.String(120),nullable=False),sa.Column('reference',sa.String(120),nullable=False),sa.Column('reference_key',sa.String(360),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),sa.Column('quantity_base',sa.BigInteger(),nullable=False),sa.Column('cost_kopecks',sa.BigInteger()),
        sa.Column('created_at',sa.DateTime(),nullable=False),sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),
        sa.UniqueConstraint('supplier_id','layer_id','reference_key',name='uq_supplier_return_reference'),
        sa.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND (cost_kopecks IS NULL OR cost_kopecks BETWEEN 0 AND 9007199254740991)',name='ck_supplier_return_amount'),
        sa.CheckConstraint('document_id<>receipt_document_id',name='ck_supplier_return_docs'))
    for col in ('receipt_document_id','layer_id','supplier_id'):op.create_index('ix_supplier_returns_'+col,'supplier_returns',[col])
    op.create_table('supplier_entries',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('supplier_id',sa.Integer(),sa.ForeignKey('stock_suppliers.id'),nullable=False),sa.Column('supplier_name',sa.String(120),nullable=False),
        sa.Column('kind',sa.String(12),nullable=False),sa.Column('delta_kopecks',sa.BigInteger(),nullable=False),sa.Column('document_date',sa.Date(),nullable=False),
        sa.Column('reference',sa.String(120),nullable=False),sa.Column('reference_key',sa.String(360),nullable=False),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('receipt_document_id',sa.Integer(),sa.ForeignKey('stock_documents.id')),sa.Column('return_id',sa.Integer(),sa.ForeignKey('supplier_returns.id')),
        sa.Column('reverses_id',sa.Integer(),sa.ForeignKey('supplier_entries.id'),unique=True),
        sa.Column('created_at',sa.DateTime(),nullable=False),sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),
        sa.UniqueConstraint('supplier_id','kind','reference_key',name='uq_supplier_entry_reference'),
        sa.CheckConstraint("kind IN ('invoice','opening','payment','credit','reversal')",name='ck_supplier_entry_kind'),
        sa.CheckConstraint("delta_kopecks BETWEEN -1000000000000 AND 1000000000000 AND ((kind='invoice' AND delta_kopecks>0) OR (kind='opening' AND delta_kopecks<>0) OR (kind IN ('payment','credit') AND delta_kopecks<0) OR (kind='reversal' AND delta_kopecks<>0))",name='ck_supplier_entry_value'),
        sa.CheckConstraint("(receipt_document_id IS NULL OR kind='invoice') AND (return_id IS NULL OR kind='credit') AND ((kind='reversal' AND reverses_id IS NOT NULL) OR (kind<>'reversal' AND reverses_id IS NULL))",name='ck_supplier_entry_links'))
    for col in ('supplier_id','receipt_document_id','return_id'):op.create_index('ix_supplier_entries_'+col,'supplier_entries',[col])
    op.create_table('supplier_ledger_operations',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('return_id',sa.Integer(),sa.ForeignKey('supplier_returns.id'),unique=True),sa.Column('entry_id',sa.Integer(),sa.ForeignKey('supplier_entries.id'),unique=True),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint('(return_id IS NOT NULL AND entry_id IS NULL) OR (return_id IS NULL AND entry_id IS NOT NULL)',name='ck_supplier_operation_result'))


def downgrade():
    raise RuntimeError('Downgrade would remove irreversible supplier returns and settlement history. Restore a reviewed backup instead.')
