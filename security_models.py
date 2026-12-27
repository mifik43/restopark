"""Small server-side session registry and bounded public request throttles."""
from models import db


class StaffSession(db.Model):
    __tablename__='staff_sessions'
    token_hash=db.Column(db.String(64),primary_key=True)
    staff_id=db.Column(db.Integer,db.ForeignKey('staff_users.id',ondelete='CASCADE'),nullable=False,index=True)
    session_version=db.Column(db.Integer,nullable=False)
    created_at=db.Column(db.DateTime,nullable=False)
    expires_at=db.Column(db.DateTime,nullable=False,index=True)
    revoked_at=db.Column(db.DateTime)
    __table_args__=(db.CheckConstraint('session_version >= 1 AND expires_at > created_at AND (revoked_at IS NULL OR revoked_at >= created_at)',name='ck_staff_session_lifetime'),)


class PublicRateLimit(db.Model):
    __tablename__='public_rate_limits'
    key=db.Column(db.String(64),primary_key=True)
    bucket=db.Column(db.BigInteger,primary_key=True)
    attempts=db.Column(db.Integer,nullable=False)
    __table_args__=(db.CheckConstraint('attempts BETWEEN 1 AND 1000001',name='ck_public_rate_limit_attempts'),
                    db.Index('ix_public_rate_limit_bucket','bucket'))
