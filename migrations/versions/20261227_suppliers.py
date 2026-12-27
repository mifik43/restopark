"""Independent authored supplier offers and withdrawal audit. No inferred quotes."""
from alembic import op
import sqlalchemy as sa

revision='20261227_suppliers'
down_revision='20261227_purchases'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('supplier_offers',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('supplier_id',sa.Integer(),sa.ForeignKey('stock_suppliers.id'),nullable=False),
        sa.Column('supplier_name',sa.String(120),nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),
        sa.Column('product_name',sa.String(120),nullable=False),sa.Column('sku',sa.String(40),nullable=False),
        sa.Column('base_unit',sa.String(8),nullable=False),
        sa.Column('quantity_base',sa.BigInteger(),nullable=False),sa.Column('total_kopecks',sa.BigInteger(),nullable=False),
        sa.Column('valid_from',sa.Date(),nullable=False),sa.Column('valid_until',sa.Date(),nullable=False),
        sa.Column('lead_days',sa.Integer()),sa.Column('reference',sa.String(120),nullable=False),sa.Column('terms',sa.String(200),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('created_at',sa.DateTime(),nullable=False),sa.Column('created_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('created_by_name',sa.String(80),nullable=False),
        sa.Column('withdrawn_at',sa.DateTime()),sa.Column('withdrawn_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),
        sa.Column('withdrawn_by_name',sa.String(80)),sa.Column('withdrawn_reason',sa.String(200)),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs') AND quantity_base BETWEEN 1 AND 1000000000000 AND total_kopecks BETWEEN 0 AND 1000000000000",name='ck_supplier_offer_values'),
        sa.CheckConstraint("valid_from<=valid_until AND (lead_days IS NULL OR lead_days BETWEEN 0 AND 365)",name='ck_supplier_offer_terms'),
        sa.CheckConstraint("(revision=0 AND withdrawn_at IS NULL AND withdrawn_by_id IS NULL AND withdrawn_by_name IS NULL AND withdrawn_reason IS NULL) OR (revision=1 AND withdrawn_at IS NOT NULL AND withdrawn_by_id IS NOT NULL AND withdrawn_by_name IS NOT NULL AND withdrawn_reason IS NOT NULL)",name='ck_supplier_offer_withdrawal'))
    op.create_index('ix_supplier_offers_supplier_id','supplier_offers',['supplier_id'])
    op.create_index('ix_supplier_offers_product_id','supplier_offers',['product_id'])
    op.create_index('ix_supplier_offer_product_validity','supplier_offers',['product_id','valid_from','valid_until'])
    op.create_table('supplier_offer_operations',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('offer_id',sa.Integer(),sa.ForeignKey('supplier_offers.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('operation_type',sa.String(12),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('create','withdraw')",name='ck_supplier_offer_operation'))
    op.create_index('ix_supplier_offer_operations_offer_id','supplier_offer_operations',['offer_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove authored supplier offer history. Restore a reviewed backup instead.')
