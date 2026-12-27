"""Versioned semi-finished production and dedicated lot roots."""
from alembic import op
import sqlalchemy as sa

revision='20261227_production'
down_revision='20261227_batches'
branch_labels=None
depends_on=None


def upgrade():
    with op.batch_alter_table('stock_documents') as b:
        b.drop_constraint('ck_stock_document_origin',type_='check')
        b.drop_constraint('ck_stock_document_type',type_='check')
        b.create_check_constraint('ck_stock_document_origin',"(origin='manual' AND doc_type<>'production') OR (origin='recipe' AND doc_type='writeoff' AND status='posted') OR (origin='production' AND doc_type='production' AND status='posted')")
        b.create_check_constraint('ck_stock_document_type',"(doc_type='receipt' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NOT NULL) OR (doc_type='transfer' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NOT NULL AND from_warehouse_id<>to_warehouse_id AND supplier_id IS NULL) OR (doc_type='writeoff' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NULL AND supplier_id IS NULL) OR (doc_type='inventory' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NULL) OR (doc_type='production' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NULL)")
    with op.batch_alter_table('stock_movements') as b:
        b.drop_constraint('ck_stock_movement_type',type_='check')
        b.drop_constraint('ck_stock_movement_origin',type_='check')
        b.create_check_constraint('ck_stock_movement_type',"base_unit IN ('kg','l','pcs') AND document_type IN ('receipt','transfer','writeoff','inventory','production')")
        b.create_check_constraint('ck_stock_movement_origin',"(origin='manual' AND document_type<>'production') OR (origin='recipe' AND document_type='writeoff') OR (origin='production' AND document_type='production')")
    with op.batch_alter_table('stock_cost_layers') as b:
        b.add_column(sa.Column('production_movement_id',sa.Integer()))
        b.create_foreign_key('fk_stock_cost_layer_production','stock_movements',['production_movement_id'],['id'])
        b.drop_constraint('ck_cost_layer_batch_dates',type_='check')
        b.drop_constraint('ck_cost_layer_origin',type_='check')
        b.create_check_constraint('ck_cost_layer_batch_dates','(manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on) AND ((manufactured_on IS NULL AND expires_on IS NULL) OR batch_code IS NOT NULL) AND (batch_code IS NULL OR receipt_movement_id IS NOT NULL OR production_movement_id IS NOT NULL) AND (receipt_movement_id IS NULL OR production_movement_id IS NULL)')
        b.create_check_constraint('ck_cost_layer_origin',"(origin='opening' AND source_movement_id IS NULL AND source_layer_id IS NULL) OR (origin IN ('receipt','inventory','production') AND source_movement_id IS NOT NULL AND source_layer_id IS NULL) OR (origin='transfer' AND source_movement_id IS NOT NULL AND source_layer_id IS NOT NULL)")
        b.create_check_constraint('ck_cost_layer_production_root',"(origin<>'production' OR (production_movement_id IS NOT NULL AND production_movement_id=source_movement_id AND batch_code IS NOT NULL AND manufactured_on IS NOT NULL AND expires_on IS NOT NULL)) AND (production_movement_id IS NULL OR origin IN ('production','transfer'))")
    op.create_index('ix_stock_cost_layers_production_movement_id','stock_cost_layers',['production_movement_id'])
    lock=op.create_table('production_catalog_lock',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.CheckConstraint('id=1',name='ck_production_catalog_singleton'))
    op.bulk_insert(lock,[{'id':1,'revision':0}])
    op.create_table('production_cards',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('output_product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),
        sa.Column('output_sku',sa.String(40),nullable=False),sa.Column('output_name',sa.String(120),nullable=False),
        sa.Column('output_unit',sa.String(8),nullable=False),sa.Column('output_base',sa.BigInteger(),nullable=False),
        sa.Column('version',sa.Integer(),nullable=False),sa.Column('status',sa.String(12),nullable=False),
        sa.Column('instructions',sa.Text(),nullable=False),sa.Column('published_at',sa.DateTime(),nullable=False),
        sa.Column('published_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('published_by_name',sa.String(80),nullable=False),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('retired_at',sa.DateTime()),sa.Column('retired_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),
        sa.Column('retired_by_name',sa.String(80)),sa.Column('retired_reason',sa.String(200)),
        sa.UniqueConstraint('output_product_id','version',name='uq_production_card_version'),
        sa.CheckConstraint("output_unit IN ('kg','l','pcs') AND output_base BETWEEN 1 AND 1000000000000 AND version>=1",name='ck_production_card_output'),
        sa.CheckConstraint("(status='published' AND retired_at IS NULL AND retired_by_id IS NULL AND retired_by_name IS NULL AND retired_reason IS NULL) OR (status='retired' AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL AND retired_by_name IS NOT NULL AND retired_reason IS NOT NULL)",name='ck_production_card_state'))
    op.create_index('ix_production_cards_output_product_id','production_cards',['output_product_id'])
    op.create_index('uq_production_active_card','production_cards',['output_product_id'],unique=True,
        sqlite_where=sa.text("status='published'"),postgresql_where=sa.text("status='published'"))
    op.create_table('production_ingredients',
        sa.Column('card_id',sa.Integer(),sa.ForeignKey('production_cards.id'),primary_key=True),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),primary_key=True),
        sa.Column('sku',sa.String(40),nullable=False),sa.Column('name',sa.String(120),nullable=False),
        sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('quantity_base',sa.BigInteger(),nullable=False),
        sa.CheckConstraint("base_unit IN ('kg','l','pcs') AND quantity_base BETWEEN 1 AND 1000000000000",name='ck_production_ingredient_quantity'))
    op.create_table('production_runs',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('card_id',sa.Integer(),sa.ForeignKey('production_cards.id'),nullable=False),
        sa.Column('document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False,unique=True),
        sa.Column('batch_count',sa.Integer(),nullable=False),sa.Column('planned_output_base',sa.BigInteger(),nullable=False),
        sa.Column('actual_output_base',sa.BigInteger(),nullable=False),sa.Column('known_input_cost_kopecks',sa.BigInteger(),nullable=False),
        sa.Column('actual_cost_kopecks',sa.BigInteger()),
        sa.CheckConstraint('batch_count BETWEEN 1 AND 1000 AND planned_output_base BETWEEN 1 AND 1000000000000 AND actual_output_base BETWEEN 1 AND 1000000000000',name='ck_production_run_quantity'),
        sa.CheckConstraint('known_input_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_cost_kopecks IS NULL OR actual_cost_kopecks=known_input_cost_kopecks)',name='ck_production_run_cost'))
    op.create_index('ix_production_runs_card_id','production_runs',['card_id'])
    op.create_table('production_operations',sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('card_id',sa.Integer(),sa.ForeignKey('production_cards.id'),nullable=False),
        sa.Column('run_id',sa.Integer(),sa.ForeignKey('production_runs.id'),unique=True),
        sa.Column('operation_type',sa.String(12),nullable=False),sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('result',sa.JSON(),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("(operation_type IN ('publish','retire') AND run_id IS NULL) OR (operation_type='post' AND run_id IS NOT NULL)",name='ck_production_operation_type'))
    op.create_index('ix_production_operations_card_id','production_operations',['card_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove immutable production traceability. Restore a reviewed backup instead.')
