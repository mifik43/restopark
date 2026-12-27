"""Supplier purchase orders: planned purchasing never changes physical stock."""
from models import db
from stock_models import now


class PurchaseOrder(db.Model):
    __tablename__='purchase_orders'
    id=db.Column(db.Integer,primary_key=True)
    number=db.Column(db.String(20),nullable=False,unique=True)
    supplier_id=db.Column(db.Integer,db.ForeignKey('stock_suppliers.id'),nullable=False,index=True)
    supplier_name=db.Column(db.String(120),nullable=False)
    warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),nullable=False,index=True)
    warehouse_name=db.Column(db.String(80),nullable=False)
    due_on=db.Column(db.Date,nullable=False)
    status=db.Column(db.String(12),nullable=False,default='draft')
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    reason=db.Column(db.String(200),nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    created_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_by_name=db.Column(db.String(80),nullable=False)
    approved_at=db.Column(db.DateTime)
    approved_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    approved_by_name=db.Column(db.String(80))
    closed_at=db.Column(db.DateTime)
    closed_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    closed_by_name=db.Column(db.String(80))
    closed_reason=db.Column(db.String(200))
    lines=db.relationship('PurchaseLine',cascade='all, delete-orphan',order_by='PurchaseLine.id',lazy='selectin')
    __table_args__=(
        db.Index('ix_purchase_open_warehouse','warehouse_id','status','due_on'),
        db.CheckConstraint('revision>=0',name='ck_purchase_revision'),
        db.CheckConstraint("status IN ('draft','approved','partial','received','closed','cancelled')",name='ck_purchase_state'),
        db.CheckConstraint("(approved_at IS NULL AND approved_by_id IS NULL AND approved_by_name IS NULL) OR (approved_at IS NOT NULL AND approved_by_id IS NOT NULL AND approved_by_name IS NOT NULL)",name='ck_purchase_approval'),
        db.CheckConstraint("(status NOT IN ('draft','cancelled') OR (status='cancelled' OR approved_at IS NULL)) AND (status NOT IN ('approved','partial','received','closed') OR approved_at IS NOT NULL)",name='ck_purchase_approval_status'),
        db.CheckConstraint("(status IN ('received','closed','cancelled') AND closed_at IS NOT NULL AND closed_by_id IS NOT NULL AND closed_by_name IS NOT NULL AND closed_reason IS NOT NULL) OR (status IN ('draft','approved','partial') AND closed_at IS NULL AND closed_by_id IS NULL AND closed_by_name IS NULL AND closed_reason IS NULL)",name='ck_purchase_closed'))


class PurchaseLine(db.Model):
    __tablename__='purchase_lines'
    id=db.Column(db.Integer,primary_key=True)
    order_id=db.Column(db.Integer,db.ForeignKey('purchase_orders.id'),nullable=False,index=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False,index=True)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    ordered_base=db.Column(db.BigInteger,nullable=False)
    received_base=db.Column(db.BigInteger,nullable=False,default=0,server_default='0')
    planned_cost_kopecks=db.Column(db.BigInteger)
    __table_args__=(db.UniqueConstraint('order_id','product_id',name='uq_purchase_line_product'),
        db.CheckConstraint("base_unit IN ('kg','l','pcs') AND ordered_base BETWEEN 1 AND 1000000000000 AND received_base BETWEEN 0 AND ordered_base AND (planned_cost_kopecks IS NULL OR planned_cost_kopecks BETWEEN 0 AND 1000000000000)",name='ck_purchase_line_values'))


class PurchaseReceipt(db.Model):
    __tablename__='purchase_receipts'
    id=db.Column(db.Integer,primary_key=True)
    order_id=db.Column(db.Integer,db.ForeignKey('purchase_orders.id'),nullable=False,index=True)
    document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,unique=True)
    invoice_key=db.Column(db.String(360),nullable=False)
    document=db.relationship('StockDocument',lazy='selectin')
    __table_args__=(db.UniqueConstraint('order_id','invoice_key',name='uq_purchase_invoice_order'),)


class PurchaseOperation(db.Model):
    __tablename__='purchase_operations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    order_id=db.Column(db.Integer,db.ForeignKey('purchase_orders.id'),nullable=False,index=True)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    operation_type=db.Column(db.String(12),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    detail=db.Column(db.JSON,nullable=False)
    result=db.Column(db.JSON,nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint("operation_type IN ('create','edit','approve','receive','close','cancel')",name='ck_purchase_operation'),)
