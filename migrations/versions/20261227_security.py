"""Revoke copied staff cookies; bound anonymous public write traffic."""
from alembic import op
import sqlalchemy as sa

revision='20261227_security'
down_revision='20261227_cashmix'
branch_labels=None
depends_on=None


def upgrade():
    op.create_table('staff_sessions',
        sa.Column('token_hash',sa.String(64),primary_key=True),
        sa.Column('staff_id',sa.Integer(),sa.ForeignKey('staff_users.id',ondelete='CASCADE'),nullable=False),
        sa.Column('session_version',sa.Integer(),nullable=False),
        sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.Column('expires_at',sa.DateTime(),nullable=False),
        sa.Column('revoked_at',sa.DateTime()),
        sa.CheckConstraint('session_version >= 1 AND expires_at > created_at AND (revoked_at IS NULL OR revoked_at >= created_at)',name='ck_staff_session_lifetime'))
    op.create_index('ix_staff_sessions_staff_id','staff_sessions',['staff_id'])
    op.create_index('ix_staff_sessions_expires_at','staff_sessions',['expires_at'])
    op.create_table('public_rate_limits',
        sa.Column('key',sa.String(64),primary_key=True),
        sa.Column('bucket',sa.BigInteger(),primary_key=True),
        sa.Column('attempts',sa.Integer(),nullable=False),
        sa.CheckConstraint('attempts BETWEEN 1 AND 1000001',name='ck_public_rate_limit_attempts'))
    op.create_index('ix_public_rate_limit_bucket','public_rate_limits',['bucket'])


def downgrade():
    raise RuntimeError('Downgrade would restore replayable staff cookies. Restore a reviewed backup instead.')
