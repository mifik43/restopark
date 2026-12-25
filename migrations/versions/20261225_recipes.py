"""Versioned recipes and order ingredient/production snapshots."""
from alembic import op
import sqlalchemy as sa

revision='20261225_recipes'
down_revision='20261225_stock'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('recipe_versions',
        sa.Column('id',sa.Integer(),primary_key=True),sa.Column('menu_item_id',sa.Integer(),sa.ForeignKey('menu_items.id'),nullable=False),
        sa.Column('menu_item_name',sa.String(200),nullable=False),sa.Column('version_number',sa.Integer(),nullable=False),sa.Column('status',sa.String(12),nullable=False),
        sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('stock_warehouses.id'),nullable=False),sa.Column('warehouse_name',sa.String(80),nullable=False),
        sa.Column('output_label',sa.String(120),nullable=False),sa.Column('instructions',sa.Text(),nullable=False),sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('created_at',sa.DateTime(),nullable=False),sa.Column('created_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('created_by_name',sa.String(80),nullable=False),
        sa.Column('published_at',sa.DateTime()),sa.Column('published_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('published_by_name',sa.String(80)),
        sa.Column('retired_at',sa.DateTime()),sa.Column('retired_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),sa.Column('retired_by_name',sa.String(80)),sa.Column('retired_reason',sa.String(200)),
        sa.UniqueConstraint('menu_item_id','version_number',name='uq_recipe_dish_version'),
        sa.CheckConstraint("version_number > 0 AND revision >= 0 AND status IN ('draft','published','retired','void')",name='ck_recipe_version'),
        sa.CheckConstraint("(status='draft' AND published_at IS NULL AND published_by_id IS NULL AND retired_at IS NULL AND retired_by_id IS NULL) OR (status='published' AND published_at IS NOT NULL AND published_by_id IS NOT NULL AND retired_at IS NULL AND retired_by_id IS NULL) OR (status='retired' AND published_at IS NOT NULL AND published_by_id IS NOT NULL AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL) OR (status='void' AND published_at IS NULL AND published_by_id IS NULL AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL)",name='ck_recipe_lifecycle'))
    op.create_index('ix_recipe_versions_menu_item_id','recipe_versions',['menu_item_id'])
    op.create_index('uq_recipe_published_dish','recipe_versions',['menu_item_id'],unique=True,postgresql_where=sa.text("status = 'published'"),sqlite_where=sa.text("status = 'published'"))
    op.create_table('recipe_covered_options',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('version_id',sa.Integer(),sa.ForeignKey('recipe_versions.id'),nullable=False),
        sa.Column('option_id',sa.Integer(),sa.ForeignKey('modifier_options.id'),nullable=False),sa.Column('name',sa.String(80),nullable=False),sa.Column('group_name',sa.String(80),nullable=False),
        sa.UniqueConstraint('version_id','option_id',name='uq_recipe_covered_option'))
    op.create_index('ix_recipe_covered_options_version_id','recipe_covered_options',['version_id'])
    op.create_table('recipe_ingredients',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('version_id',sa.Integer(),sa.ForeignKey('recipe_versions.id'),nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),sa.Column('sku',sa.String(40),nullable=False),sa.Column('name',sa.String(120),nullable=False),
        sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('input_unit',sa.String(8),nullable=False),sa.Column('gross_input',sa.String(24),nullable=False),sa.Column('net_input',sa.String(24),nullable=False),
        sa.Column('gross_base',sa.BigInteger(),nullable=False),sa.Column('net_base',sa.BigInteger(),nullable=False),sa.Column('modifier_option_id',sa.Integer(),sa.ForeignKey('modifier_options.id')),sa.Column('scope_key',sa.Integer(),nullable=False),
        sa.UniqueConstraint('version_id','scope_key','product_id',name='uq_recipe_scope_product'),
        sa.CheckConstraint('gross_base BETWEEN 1 AND 1000000000000 AND net_base BETWEEN 0 AND gross_base',name='ck_recipe_norm'),
        sa.CheckConstraint('(modifier_option_id IS NULL AND scope_key=0) OR (modifier_option_id IS NOT NULL AND scope_key=modifier_option_id)',name='ck_recipe_scope'))
    op.create_index('ix_recipe_ingredients_version_id','recipe_ingredients',['version_id'])
    with op.batch_alter_table('stock_documents') as b:
        b.add_column(sa.Column('origin',sa.String(12),nullable=False,server_default='manual'))
        b.create_check_constraint('ck_stock_document_origin',"origin='manual' OR (origin='recipe' AND doc_type='writeoff' AND status='posted')")
    with op.batch_alter_table('stock_movements') as b:
        b.add_column(sa.Column('origin',sa.String(12),nullable=False,server_default='manual'))
        b.create_check_constraint('ck_stock_movement_origin',"origin='manual' OR (origin='recipe' AND document_type='writeoff')")
    with op.batch_alter_table('order_items') as b:
        b.add_column(sa.Column('recipe_version_id',sa.Integer()))
        b.add_column(sa.Column('recipe_state',sa.String(12),nullable=False,server_default='legacy'))
        b.add_column(sa.Column('consumption_document_id',sa.Integer()))
        b.create_foreign_key('fk_order_recipe_version','recipe_versions',['recipe_version_id'],['id'])
        b.create_foreign_key('fk_order_consumption_document','stock_documents',['consumption_document_id'],['id'])
        b.create_index('ix_order_items_recipe_version_id',['recipe_version_id'])
        b.create_index('ix_order_items_consumption_document_id',['consumption_document_id'])
        b.create_check_constraint('ck_order_item_recipe_state',"(recipe_state IN ('legacy','missing') AND recipe_version_id IS NULL AND consumption_document_id IS NULL) OR (recipe_state='planned' AND recipe_version_id IS NOT NULL AND consumption_document_id IS NULL) OR (recipe_state='consumed' AND recipe_version_id IS NOT NULL AND consumption_document_id IS NOT NULL)")
    op.create_table('order_item_recipe_ingredients',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('order_item_id',sa.Integer(),sa.ForeignKey('order_items.id'),nullable=False),
        sa.Column('product_id',sa.Integer(),sa.ForeignKey('stock_products.id'),nullable=False),sa.Column('sku',sa.String(40),nullable=False),sa.Column('name',sa.String(120),nullable=False),
        sa.Column('base_unit',sa.String(8),nullable=False),sa.Column('gross_base',sa.BigInteger(),nullable=False),sa.Column('net_base',sa.BigInteger(),nullable=False),
        sa.UniqueConstraint('order_item_id','product_id',name='uq_order_recipe_product'),sa.CheckConstraint('gross_base BETWEEN 1 AND 1000000000000 AND net_base BETWEEN 0 AND gross_base',name='ck_order_recipe_norm'))
    op.create_index('ix_order_item_recipe_ingredients_order_item_id','order_item_recipe_ingredients',['order_item_id'])
    op.create_table('recipe_consumptions',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('origin_item_id',sa.Integer(),sa.ForeignKey('order_items.id'),nullable=False,unique=True),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('orders.id'),nullable=False),sa.Column('recipe_version_id',sa.Integer(),sa.ForeignKey('recipe_versions.id'),nullable=False),
        sa.Column('stock_document_id',sa.Integer(),sa.ForeignKey('stock_documents.id'),nullable=False,unique=True),sa.Column('portion_count',sa.Integer(),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),sa.CheckConstraint('portion_count > 0',name='ck_recipe_consumption_portions'))
    op.create_index('ix_recipe_consumptions_order_id','recipe_consumptions',['order_id'])
    op.create_table('recipe_operations',sa.Column('id',sa.Integer(),primary_key=True),sa.Column('request_key',sa.String(36),nullable=False,unique=True),sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('version_id',sa.Integer(),sa.ForeignKey('recipe_versions.id'),nullable=False),sa.Column('related_version_id',sa.Integer(),sa.ForeignKey('recipe_versions.id')),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),sa.Column('actor_name',sa.String(80),nullable=False),sa.Column('operation_type',sa.String(20),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),sa.Column('detail',sa.JSON(),nullable=False),sa.Column('result',sa.JSON(),nullable=False),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('create','edit','publish','retire','void')",name='ck_recipe_operation_type'))
    op.create_index('ix_recipe_operations_version_id','recipe_operations',['version_id'])
    op.create_index('ix_recipe_operations_related_version_id','recipe_operations',['related_version_id'])
    # Old orders and stock documents remain legacy/manual; no synthetic recipes or deductions.


def downgrade():
    raise RuntimeError('Downgrade would remove recipe and production history. Restore a reviewed backup instead.')
