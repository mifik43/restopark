"""Cash registers, shift ledger and reconciliation. No fabricated historical movements."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_cash_shifts'
down_revision = '20261225_bill_operations'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('cash_registers',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('name',sa.String(80),nullable=False),
        sa.Column('name_key',sa.String(160),nullable=False,unique=True),
        sa.Column('active',sa.Boolean(),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.CheckConstraint('revision >= 0',name='ck_cash_register_revision'))
    op.create_table('cash_shifts',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('register_id',sa.Integer(),sa.ForeignKey('cash_registers.id'),nullable=False),
        sa.Column('register_name',sa.String(80),nullable=False),
        sa.Column('opened_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('opened_by_name',sa.String(80),nullable=False),
        sa.Column('opened_at',sa.DateTime(),nullable=False),
        sa.Column('opening_cash',sa.Integer(),nullable=False),
        sa.Column('opening_reason',sa.String(200)),
        sa.Column('closed_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),
        sa.Column('closed_by_name',sa.String(80)),
        sa.Column('closed_at',sa.DateTime()),
        sa.Column('expected_at_close',sa.Integer()),
        sa.Column('counted_cash',sa.Integer()),
        sa.Column('difference',sa.Integer()),
        sa.Column('close_reason',sa.String(200)),
        sa.Column('revision',sa.Integer(),nullable=False,server_default='0'),
        sa.CheckConstraint('opening_cash >= 0 AND revision >= 0',name='ck_cash_shift_open'),
        sa.CheckConstraint("(closed_at IS NULL AND closed_by_id IS NULL AND closed_by_name IS NULL AND expected_at_close IS NULL AND counted_cash IS NULL AND difference IS NULL AND close_reason IS NULL) OR (closed_at IS NOT NULL AND closed_by_id IS NOT NULL AND closed_by_name IS NOT NULL AND expected_at_close IS NOT NULL AND expected_at_close >= 0 AND counted_cash IS NOT NULL AND counted_cash >= 0 AND difference IS NOT NULL AND difference = counted_cash - expected_at_close AND close_reason IS NOT NULL)",name='ck_cash_shift_close'))
    op.create_index('ix_cash_shifts_register_id','cash_shifts',['register_id'])
    op.create_index('uq_cash_shifts_open_register','cash_shifts',['register_id'],unique=True,
                    postgresql_where=sa.text('closed_at IS NULL'),sqlite_where=sa.text('closed_at IS NULL'))
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('cash_shift_id',sa.Integer()))
        b.create_foreign_key('fk_order_cash_shift','cash_shifts',['cash_shift_id'],['id'])
        b.create_index('ix_orders_cash_shift_id',['cash_shift_id'])
    # Existing recorded cash remains unallocated; do not make up shift balances.
    op.create_table('cash_movements',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('shift_id',sa.Integer(),sa.ForeignKey('cash_shifts.id'),nullable=False),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('orders.id'),unique=True),
        sa.Column('order_number',sa.String(20)),
        sa.Column('kind',sa.String(20),nullable=False),
        sa.Column('amount',sa.Integer(),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint('amount > 0',name='ck_cash_movement_amount'),
        sa.CheckConstraint("(kind = 'sale' AND order_id IS NOT NULL AND order_number IS NOT NULL) OR (kind IN ('deposit','withdrawal') AND order_id IS NULL AND order_number IS NULL)",name='ck_cash_movement_kind'))
    op.create_index('ix_cash_movements_shift_id','cash_movements',['shift_id'])
    op.create_table('cash_operations',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),
        sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('shift_id',sa.Integer(),sa.ForeignKey('cash_shifts.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('operation_type',sa.String(20),nullable=False),
        sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('detail',sa.JSON(),nullable=False),
        sa.Column('result',sa.JSON(),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("operation_type IN ('open','deposit','withdrawal','close')",name='ck_cash_operation_type'))
    op.create_index('ix_cash_operations_shift_id','cash_operations',['shift_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove the cash ledger and reconciliation history. Restore a reviewed backup instead.')
