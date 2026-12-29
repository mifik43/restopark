"""Restaurant-only reservation and arrival records; no guest-facing access."""
from models import db


class TableReservation(db.Model):
    __tablename__ = 'table_reservations'
    id = db.Column(db.Integer, primary_key=True)
    table_id = db.Column(db.Integer, db.ForeignKey('dining_tables.id'), nullable=False, index=True)
    visit_id = db.Column(db.Integer, db.ForeignKey('dining_visits.id'), unique=True)
    starts_at = db.Column(db.DateTime, nullable=False)
    ends_at = db.Column(db.DateTime, nullable=False)
    party_size = db.Column(db.Integer, nullable=False)
    guest_name = db.Column(db.String(80), nullable=False)
    phone = db.Column(db.String(32))
    note = db.Column(db.String(240))
    status = db.Column(db.String(16), nullable=False, default='booked', server_default='booked')
    revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    request_key = db.Column(db.String(36), nullable=False, unique=True)
    request_digest = db.Column(db.String(64), nullable=False)
    table = db.relationship('DiningTable')
    visit = db.relationship('DiningVisit')
    __table_args__ = (
        db.CheckConstraint('starts_at < ends_at', name='ck_reservation_period'),
        db.CheckConstraint('party_size BETWEEN 1 AND 30', name='ck_reservation_party'),
        db.CheckConstraint('revision >= 0', name='ck_reservation_revision'),
        db.CheckConstraint("status IN ('booked','arrived','seated','cancelled','no_show')", name='ck_reservation_status'),
        db.CheckConstraint("(status = 'seated' AND visit_id IS NOT NULL) OR (status <> 'seated' AND visit_id IS NULL)",
                           name='ck_reservation_visit'),
        db.Index('ix_reservation_table_period', 'table_id', 'status', 'starts_at', 'ends_at'),
        db.Index('ix_reservation_day', 'starts_at', 'id'),
    )


class ReservationEvent(db.Model):
    """Audits operational changes without replicating names/phones/notes."""
    __tablename__ = 'reservation_events'
    id = db.Column(db.Integer, primary_key=True)
    reservation_id = db.Column(db.Integer, db.ForeignKey('table_reservations.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    action = db.Column(db.String(16), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False)
    table_id = db.Column(db.Integer, nullable=False)
    starts_at = db.Column(db.DateTime, nullable=False)
    ends_at = db.Column(db.DateTime, nullable=False)
    party_size = db.Column(db.Integer, nullable=False)
    __table_args__ = (db.CheckConstraint("action IN ('created','edited','arrived','seated','cancelled','no_show')",
                                         name='ck_reservation_event_action'),)
