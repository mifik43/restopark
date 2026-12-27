"""Append-only records of payments performed outside RESTOPARK.

These rows are neither acquiring requests nor fiscal documents. One full
settlement per order, optional partial refunds, precise whole ruble amounts
consistent with the existing POS. Legacy payments are not backfilled.
"""
from datetime import datetime, timezone
from models import db, utc_iso

MAX_RUB = 2147483647


class PaymentEvent(db.Model):
    __tablename__ = 'payment_events'

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), nullable=False, index=True)
    order_number = db.Column(db.String(20), nullable=False)
    shift_id = db.Column(db.Integer, db.ForeignKey('cash_shifts.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    kind = db.Column(db.String(12), nullable=False)
    cash_amount = db.Column(db.Integer, nullable=False)
    card_amount = db.Column(db.Integer, nullable=False)
    # Opaque internal terminal/document reference, explicitly NOT a card
    # number, CVV, magnetic track, customer identifier or bank credentials.
    card_reference = db.Column(db.String(48))
    card_reference_key = db.Column(db.String(48), unique=True)
    reason = db.Column(db.String(200), nullable=False)
    request_key = db.Column(db.String(36), nullable=False, unique=True)
    request_digest = db.Column(db.String(64), nullable=False)
    financial_revision = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    __table_args__ = (
        db.Index('uq_payment_events_sale','order_id',unique=True,
            postgresql_where=db.text("kind = 'sale'"),sqlite_where=db.text("kind = 'sale'")),
        db.Index('ix_payment_events_kind_created','kind','created_at'),
        db.CheckConstraint("kind IN ('sale','refund')",name='ck_payment_event_kind'),
        db.CheckConstraint("cash_amount >= 0 AND card_amount >= 0 AND CAST(cash_amount AS BIGINT) + CAST(card_amount AS BIGINT) BETWEEN 1 AND 2147483647",name='ck_payment_event_amount'),
        db.CheckConstraint("(card_amount = 0 AND card_reference IS NULL AND card_reference_key IS NULL) OR (card_amount > 0 AND card_reference IS NOT NULL AND card_reference_key IS NOT NULL)",name='ck_payment_event_card_reference'),
        db.CheckConstraint("financial_revision >= 0",name='ck_payment_event_revision'),
    )

    @property
    def total(self): return self.cash_amount + self.card_amount

    def to_dict(self):
        return dict(id=self.id,order_id=self.order_id,order_number=self.order_number,
                    kind=self.kind,shift_id=self.shift_id,cash_amount=self.cash_amount,
                    card_amount=self.card_amount,card_reference=self.card_reference,
                    total=self.total,actor=self.actor_name,reason=self.reason,
                    financial_revision=self.financial_revision,created_at=utc_iso(self.created_at))


class ExternalFiscalEvidence(db.Model):
    """Manual transcription from an external receipt, not OFD validation.

    No transport, driver, signing, or alleged fiscalization is performed.
    The immutable evidence belongs to a specific monetary event.
    """
    __tablename__ = 'external_fiscal_evidence'

    id = db.Column(db.Integer,primary_key=True)
    event_id = db.Column(db.Integer,db.ForeignKey('payment_events.id'),nullable=False,unique=True)
    fiscal_drive = db.Column(db.String(16),nullable=False)
    document_number = db.Column(db.String(10),nullable=False)
    fiscal_sign = db.Column(db.String(10),nullable=False)
    actor_id = db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name = db.Column(db.String(80),nullable=False)
    request_key = db.Column(db.String(36),nullable=False,unique=True)
    request_digest = db.Column(db.String(64),nullable=False)
    created_at = db.Column(db.DateTime,nullable=False,default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    __table_args__=(
        db.UniqueConstraint('fiscal_drive','document_number',name='uq_external_fiscal_fn_fd'),
    )

    def to_dict(self):
        return dict(id=self.id,event_id=self.event_id,fiscal_drive=self.fiscal_drive,
                    document_number=self.document_number,fiscal_sign=self.fiscal_sign,
                    actor=self.actor_name,created_at=utc_iso(self.created_at),
                    status='external_document_recorded_unverified')
