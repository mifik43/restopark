"""Append-only external payment/refund records and unverified fiscal evidence."""
from alembic import op
import sqlalchemy as sa

revision='20261227_cashmix'
down_revision='20261227_personnel'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('payment_events',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('order_id',sa.Integer(),sa.ForeignKey('orders.id'),nullable=False),
        sa.Column('order_number',sa.String(20),nullable=False),
        sa.Column('shift_id',sa.Integer(),sa.ForeignKey('cash_shifts.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('kind',sa.String(12),nullable=False),
        sa.Column('cash_amount',sa.Integer(),nullable=False),
        sa.Column('card_amount',sa.Integer(),nullable=False),
        sa.Column('card_reference',sa.String(48)),
        sa.Column('card_reference_key',sa.String(48),unique=True),
        sa.Column('reason',sa.String(200),nullable=False),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),
        sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('financial_revision',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.CheckConstraint("kind IN ('sale','refund')",name='ck_payment_event_kind'),
        sa.CheckConstraint("cash_amount >= 0 AND card_amount >= 0 AND CAST(cash_amount AS BIGINT) + CAST(card_amount AS BIGINT) BETWEEN 1 AND 2147483647",name='ck_payment_event_amount'),
        sa.CheckConstraint("(card_amount = 0 AND card_reference IS NULL AND card_reference_key IS NULL) OR (card_amount > 0 AND card_reference IS NOT NULL AND card_reference_key IS NOT NULL)",name='ck_payment_event_card_reference'),
        sa.CheckConstraint("financial_revision >= 0",name='ck_payment_event_revision'))
    op.create_index('uq_payment_events_sale','payment_events',['order_id'],unique=True,
        postgresql_where=sa.text("kind = 'sale'"),sqlite_where=sa.text("kind = 'sale'"))
    op.create_index('ix_payment_events_order_id','payment_events',['order_id'])
    op.create_index('ix_payment_events_shift_id','payment_events',['shift_id'])
    op.create_index('ix_payment_events_kind_created','payment_events',['kind','created_at'])
    op.create_table('external_fiscal_evidence',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('event_id',sa.Integer(),sa.ForeignKey('payment_events.id'),nullable=False,unique=True),
        sa.Column('fiscal_drive',sa.String(16),nullable=False),
        sa.Column('document_number',sa.String(10),nullable=False),
        sa.Column('fiscal_sign',sa.String(10),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('actor_name',sa.String(80),nullable=False),
        sa.Column('request_key',sa.String(36),nullable=False,unique=True),
        sa.Column('request_digest',sa.String(64),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.UniqueConstraint('fiscal_drive','document_number',name='uq_external_fiscal_fn_fd'))


def downgrade():
    raise RuntimeError('Downgrade would remove actual payment and refund history. Restore a reviewed backup instead.')
