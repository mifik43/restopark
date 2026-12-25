"""Audited transfers, split checks, cancellations and non-fiscal discounts."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_bill_operations'
down_revision = '20261225_kds'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('original_total_price',sa.Integer()))
        b.add_column(sa.Column('discount_amount',sa.Integer(),nullable=False,server_default='0'))
        b.add_column(sa.Column('financial_revision',sa.Integer(),nullable=False,server_default='0'))
        b.add_column(sa.Column('split_from_order_id',sa.Integer()))
        b.create_foreign_key('fk_order_split_parent','orders',['split_from_order_id'],['id'])
        b.create_index('ix_orders_split_from_order_id',['split_from_order_id'])
        b.create_check_constraint('ck_order_financial','discount_amount >= 0 AND financial_revision >= 0')
    op.execute('UPDATE orders SET original_total_price=total_price')
    with op.batch_alter_table('order_items') as b:
        b.add_column(sa.Column('cancelled_at',sa.DateTime()))
        b.add_column(sa.Column('cancelled_by_id',sa.Integer()))
        b.add_column(sa.Column('cancel_reason',sa.String(200)))
        b.add_column(sa.Column('split_from_item_id',sa.Integer()))
        b.create_foreign_key('fk_line_cancel_actor','staff_users',['cancelled_by_id'],['id'])
        b.create_foreign_key('fk_line_split_parent','order_items',['split_from_item_id'],['id'])
        b.create_index('ix_order_items_split_from_item_id',['split_from_item_id'])
        b.drop_constraint('ck_order_item_status',type_='check')
        b.create_check_constraint('ck_order_item_status',"status IN ('confirmed','cooking','ready','completed','cancelled')")
        b.create_check_constraint('ck_order_item_cancel_audit',"status <> 'cancelled' OR (cancelled_at IS NOT NULL AND cancelled_by_id IS NOT NULL AND cancel_reason IS NOT NULL)")
    op.create_table('bill_operations',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),
        sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('visit_id',sa.Integer(),sa.ForeignKey('dining_visits.id'),nullable=False),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('orders.id')),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('operation_type',sa.String(20),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('detail',sa.JSON(),nullable=False),
        sa.Column('result',sa.JSON(),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('transfer','split','cancel','discount')",name='ck_bill_operation_type'))
    op.create_index('ix_bill_operations_visit_id','bill_operations',['visit_id'])
    op.create_index('ix_bill_operations_order_id','bill_operations',['order_id'])
    op.create_index('ix_bill_operations_type_created','bill_operations',['operation_type','created_at'])


def downgrade():
    raise RuntimeError('Downgrade would remove bill audit history. Restore a reviewed backup instead.')
