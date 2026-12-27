"""Supplier quotations, kept separately from physical stock and invoice history."""
from models import db
from stock_models import now


class SupplierOffer(db.Model):
    __tablename__='supplier_offers'
    id=db.Column(db.Integer,primary_key=True)
    supplier_id=db.Column(db.Integer,db.ForeignKey('stock_suppliers.id'),nullable=False,index=True)
    supplier_name=db.Column(db.String(120),nullable=False)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False,index=True)
    product_name=db.Column(db.String(120),nullable=False)
    sku=db.Column(db.String(40),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    quantity_base=db.Column(db.BigInteger,nullable=False)
    total_kopecks=db.Column(db.BigInteger,nullable=False)
    valid_from=db.Column(db.Date,nullable=False)
    valid_until=db.Column(db.Date,nullable=False)
    lead_days=db.Column(db.Integer)
    reference=db.Column(db.String(120),nullable=False)
    terms=db.Column(db.String(200),nullable=False)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    created_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_by_name=db.Column(db.String(80),nullable=False)
    withdrawn_at=db.Column(db.DateTime)
    withdrawn_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    withdrawn_by_name=db.Column(db.String(80))
    withdrawn_reason=db.Column(db.String(200))
    __table_args__=(
        db.CheckConstraint("base_unit IN ('kg','l','pcs') AND quantity_base BETWEEN 1 AND 1000000000000 AND total_kopecks BETWEEN 0 AND 1000000000000",name='ck_supplier_offer_values'),
        db.CheckConstraint("valid_from<=valid_until AND (lead_days IS NULL OR lead_days BETWEEN 0 AND 365)",name='ck_supplier_offer_terms'),
        db.CheckConstraint("(revision=0 AND withdrawn_at IS NULL AND withdrawn_by_id IS NULL AND withdrawn_by_name IS NULL AND withdrawn_reason IS NULL) OR (revision=1 AND withdrawn_at IS NOT NULL AND withdrawn_by_id IS NOT NULL AND withdrawn_by_name IS NOT NULL AND withdrawn_reason IS NOT NULL)",name='ck_supplier_offer_withdrawal'),
        db.Index('ix_supplier_offer_product_validity','product_id','valid_from','valid_until'),
    )


class SupplierOfferOperation(db.Model):
    __tablename__='supplier_offer_operations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    offer_id=db.Column(db.Integer,db.ForeignKey('supplier_offers.id'),nullable=False,index=True)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    operation_type=db.Column(db.String(12),nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint("operation_type IN ('create','withdraw')",name='ck_supplier_offer_operation'),)
