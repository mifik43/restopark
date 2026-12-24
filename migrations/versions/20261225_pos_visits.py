"""Add dining rooms, tables, visits and per-visit access; preserve historical orders."""
from alembic import op
import sqlalchemy as sa

revision = '20261225_pos_visits'
down_revision = '20261224_foundation'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('dining_rooms',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('name',sa.String(80),nullable=False),
        sa.Column('name_key',sa.String(160),unique=True,nullable=False))
    op.create_table('dining_tables',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('room_id',sa.Integer(),sa.ForeignKey('dining_rooms.id'),nullable=False),
        sa.Column('label',sa.String(20),nullable=False),
        sa.Column('label_key',sa.String(40),nullable=False),
        sa.Column('seats',sa.Integer(),nullable=False),
        sa.Column('x',sa.Integer(),nullable=False),sa.Column('y',sa.Integer(),nullable=False),
        sa.Column('active',sa.Boolean(),nullable=False),
        sa.Column('revision',sa.Integer(),nullable=False),
        sa.UniqueConstraint('room_id','label_key',name='uq_dining_table_label'),
        sa.UniqueConstraint('room_id','x','y',name='uq_dining_table_cell'),
        sa.CheckConstraint('seats BETWEEN 1 AND 30',name='ck_dining_table_seats'),
        sa.CheckConstraint('x BETWEEN 1 AND 12 AND y BETWEEN 1 AND 12',name='ck_dining_table_grid'))
    op.create_index('ix_dining_tables_room_id','dining_tables',['room_id'])
    op.create_table('dining_visits',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('table_id',sa.Integer(),sa.ForeignKey('dining_tables.id'),nullable=False),
        sa.Column('table_label',sa.String(20),nullable=False),
        sa.Column('room_name',sa.String(80),nullable=False),
        sa.Column('opened_by_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('closed_by_id',sa.Integer(),sa.ForeignKey('staff_users.id')),
        sa.Column('opened_at',sa.DateTime(),nullable=False),
        sa.Column('closed_at',sa.DateTime()),
        sa.Column('guest_token_hash',sa.String(64),unique=True),
        sa.Column('guest_token_expires_at',sa.DateTime()),
        sa.Column('revision',sa.Integer(),nullable=False))
    op.create_index('ix_dining_visits_table_id','dining_visits',['table_id'])
    op.create_index('uq_dining_visits_open_table','dining_visits',['table_id'],unique=True,
                    postgresql_where=sa.text('closed_at IS NULL'),sqlite_where=sa.text('closed_at IS NULL'))
    op.create_table('visit_events',
        sa.Column('id',sa.Integer(),primary_key=True),
        sa.Column('visit_id',sa.Integer(),sa.ForeignKey('dining_visits.id'),nullable=False),
        sa.Column('actor_id',sa.Integer(),sa.ForeignKey('staff_users.id'),nullable=False),
        sa.Column('event_type',sa.String(30),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False))
    op.create_index('ix_visit_events_visit_id','visit_events',['visit_id'])
    # No historical order is reassigned to an invented table or visit.
    with op.batch_alter_table('orders') as b:
        b.add_column(sa.Column('visit_id',sa.Integer(),nullable=True))
        b.add_column(sa.Column('source',sa.String(20),nullable=True))
        b.create_foreign_key('fk_orders_visit','dining_visits',['visit_id'],['id'])
        b.create_index('ix_orders_visit_id',['visit_id'])
    with op.batch_alter_table('help_requests') as b:
        b.add_column(sa.Column('visit_id',sa.Integer(),nullable=True))
        b.create_foreign_key('fk_help_requests_visit','dining_visits',['visit_id'],['id'])
        b.create_index('ix_help_requests_visit_id',['visit_id'])


def downgrade():
    raise RuntimeError('Downgrade would remove visit/order history. Restore a reviewed backup instead.')
