"""Ordered staff course releases; historical orders remain immediately active."""
from alembic import op
import sqlalchemy as sa

revision='20261229_courses'
down_revision='20261229_reservations'
branch_labels=None
depends_on=None


def upgrade():
    op.add_column('orders',sa.Column('course_group_key',sa.String(36)))
    op.create_index('ix_orders_course_group_key','orders',['course_group_key'])
    with op.batch_alter_table('order_items') as b:
        b.add_column(sa.Column('course_number',sa.Integer(),nullable=False,server_default='1'))
        b.add_column(sa.Column('course_held',sa.Boolean(),nullable=False,server_default=sa.false()))
        b.add_column(sa.Column('course_released_at',sa.DateTime()))
        b.create_check_constraint('ck_order_item_course_number','course_number BETWEEN 1 AND 6')
        b.create_check_constraint('ck_order_item_course_hold',"NOT course_held OR (course_number > 1 AND status = 'confirmed' AND course_released_at IS NULL)")
        b.create_check_constraint('ck_order_item_course_release',"course_number = 1 OR course_held OR course_released_at IS NOT NULL OR status = 'cancelled'")


def downgrade():
    raise RuntimeError('Downgrade would discard course history and may release held dishes. Restore a reviewed backup instead.')
