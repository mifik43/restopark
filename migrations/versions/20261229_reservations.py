"""Staff reservation lifecycle tied to the existing restaurant visit."""
from alembic import op
import sqlalchemy as sa

revision = '20261229_reservations'
down_revision = '20261227_security'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('table_reservations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('table_id', sa.Integer(), sa.ForeignKey('dining_tables.id'), nullable=False),
        sa.Column('visit_id', sa.Integer(), sa.ForeignKey('dining_visits.id'), unique=True),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('party_size', sa.Integer(), nullable=False),
        sa.Column('guest_name', sa.String(80), nullable=False),
        sa.Column('phone', sa.String(32)),
        sa.Column('note', sa.String(240)),
        sa.Column('status', sa.String(16), nullable=False, server_default='booked'),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('request_key', sa.String(36), nullable=False, unique=True),
        sa.Column('request_digest', sa.String(64), nullable=False),
        sa.CheckConstraint('starts_at < ends_at', name='ck_reservation_period'),
        sa.CheckConstraint('party_size BETWEEN 1 AND 30', name='ck_reservation_party'),
        sa.CheckConstraint('revision >= 0', name='ck_reservation_revision'),
        sa.CheckConstraint("status IN ('booked','arrived','seated','cancelled','no_show')", name='ck_reservation_status'),
        sa.CheckConstraint("(status = 'seated' AND visit_id IS NOT NULL) OR (status <> 'seated' AND visit_id IS NULL)", name='ck_reservation_visit'))
    op.create_index('ix_table_reservations_table_id', 'table_reservations', ['table_id'])
    op.create_index('ix_reservation_table_period', 'table_reservations', ['table_id', 'status', 'starts_at', 'ends_at'])
    op.create_index('ix_reservation_day', 'table_reservations', ['starts_at', 'id'])
    op.create_table('reservation_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('reservation_id', sa.Integer(), sa.ForeignKey('table_reservations.id'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('action', sa.String(16), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('table_id', sa.Integer(), nullable=False),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('party_size', sa.Integer(), nullable=False),
        sa.CheckConstraint("action IN ('created','edited','arrived','seated','cancelled','no_show')", name='ck_reservation_event_action'))
    op.create_index('ix_reservation_events_reservation_id', 'reservation_events', ['reservation_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove reservation history. Restore a reviewed backup instead.')
