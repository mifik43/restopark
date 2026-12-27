"""Trace incoming physical batches and shelf life without fabricating old data."""
from alembic import op
import sqlalchemy as sa

revision='20261227_batches'
down_revision='20261225_costs'
branch_labels=None
depends_on=None


def upgrade():
    with op.batch_alter_table('stock_products') as b:
        b.add_column(sa.Column('expiry_required',sa.Boolean(),nullable=False,server_default=sa.false()))
    with op.batch_alter_table('stock_document_lines') as b:
        b.add_column(sa.Column('batch_code',sa.String(80)))
        b.add_column(sa.Column('manufactured_on',sa.Date()))
        b.add_column(sa.Column('expires_on',sa.Date()))
        b.add_column(sa.Column('target_layer_id',sa.Integer()))
        b.add_column(sa.Column('target_layer_revision',sa.Integer()))
        b.drop_constraint('uq_stock_document_product',type_='unique')
        b.create_check_constraint('ck_stock_line_batch_dates','(manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on) AND ((manufactured_on IS NULL AND expires_on IS NULL) OR batch_code IS NOT NULL)')
        b.create_check_constraint('ck_stock_line_batch_target','(target_layer_id IS NULL AND target_layer_revision IS NULL) OR (target_layer_id IS NOT NULL AND target_layer_id > 0 AND target_layer_revision IS NOT NULL AND target_layer_revision >= 0 AND batch_code IS NULL AND manufactured_on IS NULL AND expires_on IS NULL)')
    op.create_index('uq_stock_document_product_batch','stock_document_lines',['document_id','product_id',sa.text("coalesce(batch_code,'')")],unique=True)
    with op.batch_alter_table('stock_cost_layers') as b:
        b.add_column(sa.Column('receipt_movement_id',sa.Integer()))
        b.add_column(sa.Column('batch_code',sa.String(80)))
        b.add_column(sa.Column('manufactured_on',sa.Date()))
        b.add_column(sa.Column('expires_on',sa.Date()))
        b.create_foreign_key('fk_stock_cost_layer_receipt','stock_movements',['receipt_movement_id'],['id'])
        b.create_check_constraint('ck_cost_layer_batch_dates','(manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on) AND ((manufactured_on IS NULL AND expires_on IS NULL) OR batch_code IS NOT NULL) AND (batch_code IS NULL OR receipt_movement_id IS NOT NULL)')
    op.create_index('ix_stock_cost_layers_receipt_movement_id','stock_cost_layers',['receipt_movement_id'])
    op.create_index('ix_stock_cost_layers_expiry','stock_cost_layers',['warehouse_id','product_id','expires_on','id'])


def downgrade():
    raise RuntimeError('Downgrade would remove physical batch traceability. Restore a reviewed backup instead.')
