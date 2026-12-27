"""Add auditable staff schedules and attendance; no fabricated historical shifts."""
from alembic import op
import sqlalchemy as sa

revision = '20261227_personnel'
down_revision = '20261227_settlements'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('personnel_shifts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('employee_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('employee_name', sa.String(80), nullable=False),
        sa.Column('employee_role', sa.String(20), nullable=False),
        sa.Column('planned_start', sa.DateTime(), nullable=False),
        sa.Column('planned_end', sa.DateTime(), nullable=False),
        sa.Column('cancelled_at', sa.DateTime()),
        sa.Column('actual_start', sa.DateTime()),
        sa.Column('actual_end', sa.DateTime()),
        sa.Column('end_source', sa.String(12)),
        sa.Column('revision', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint('planned_end > planned_start AND revision >= 0', name='ck_personnel_schedule_time'),
        sa.CheckConstraint('actual_end IS NULL OR (actual_start IS NOT NULL AND actual_end > actual_start)', name='ck_personnel_actual_time'),
        sa.CheckConstraint("(actual_end IS NULL AND end_source IS NULL) OR (actual_end IS NOT NULL AND end_source IS NOT NULL AND end_source IN ('employee','supervisor'))", name='ck_personnel_end_source'),
        sa.CheckConstraint('cancelled_at IS NULL OR (actual_start IS NULL AND actual_end IS NULL)', name='ck_personnel_cancelled'))
    op.create_index('ix_personnel_schedule_employee_start', 'personnel_shifts', ['employee_id','planned_start'])
    op.create_index('ix_personnel_schedule_start', 'personnel_shifts', ['planned_start'])
    predicate = sa.text('actual_start IS NOT NULL AND actual_end IS NULL')
    op.create_index('uq_personnel_open_attendance', 'personnel_shifts', ['employee_id'], unique=True,
                    sqlite_where=predicate, postgresql_where=predicate)
    op.create_table('personnel_operations',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('shift_id', sa.Integer(), sa.ForeignKey('personnel_shifts.id'), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('staff_users.id'), nullable=False),
        sa.Column('actor_name', sa.String(80), nullable=False),
        sa.Column('request_key', sa.String(36), nullable=False, unique=True),
        sa.Column('request_digest', sa.String(64), nullable=False),
        sa.Column('operation_type', sa.String(24), nullable=False),
        sa.Column('reason', sa.String(200), nullable=False),
        sa.Column('detail', sa.JSON(), nullable=False),
        sa.Column('result', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("operation_type IN ('create','edit','cancel','clock_in','clock_out','supervisor_out')", name='ck_personnel_operation_type'))
    op.create_index('ix_personnel_operations_shift_id', 'personnel_operations', ['shift_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove staff schedule and attendance history. Restore a reviewed backup instead.')
