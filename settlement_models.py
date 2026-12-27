"""Supplier returns and an explicitly documented, append-only settlement journal."""
from models import db
from stock_models import now


class SupplierReturn(db.Model):
    __tablename__ = 'supplier_returns'
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('stock_documents.id'), nullable=False, unique=True)
    receipt_document_id = db.Column(db.Integer, db.ForeignKey('stock_documents.id'), nullable=False, index=True)
    receipt_movement_id = db.Column(db.Integer, db.ForeignKey('stock_movements.id'), nullable=False)
    layer_id = db.Column(db.Integer, db.ForeignKey('stock_cost_layers.id'), nullable=False, index=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey('stock_suppliers.id'), nullable=False, index=True)
    supplier_name = db.Column(db.String(120), nullable=False)
    reference = db.Column(db.String(120), nullable=False)
    reference_key = db.Column(db.String(360), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    quantity_base = db.Column(db.BigInteger, nullable=False)
    cost_kopecks = db.Column(db.BigInteger)
    created_at = db.Column(db.DateTime, nullable=False, default=now)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    __table_args__ = (
        db.UniqueConstraint('supplier_id','layer_id','reference_key',name='uq_supplier_return_reference'),
        db.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND (cost_kopecks IS NULL OR cost_kopecks BETWEEN 0 AND 9007199254740991)',name='ck_supplier_return_amount'),
        db.CheckConstraint('document_id<>receipt_document_id',name='ck_supplier_return_docs'),
    )


class SupplierEntry(db.Model):
    __tablename__ = 'supplier_entries'
    id = db.Column(db.Integer,primary_key=True)
    supplier_id = db.Column(db.Integer,db.ForeignKey('stock_suppliers.id'),nullable=False,index=True)
    supplier_name = db.Column(db.String(120),nullable=False)
    kind = db.Column(db.String(12),nullable=False)
    delta_kopecks = db.Column(db.BigInteger,nullable=False)
    document_date = db.Column(db.Date,nullable=False)
    reference = db.Column(db.String(120),nullable=False)
    reference_key = db.Column(db.String(360),nullable=False)
    reason = db.Column(db.String(200),nullable=False)
    receipt_document_id = db.Column(db.Integer,db.ForeignKey('stock_documents.id'),index=True)
    return_id = db.Column(db.Integer,db.ForeignKey('supplier_returns.id'),index=True)
    reverses_id = db.Column(db.Integer,db.ForeignKey('supplier_entries.id'),unique=True)
    created_at = db.Column(db.DateTime,nullable=False,default=now)
    actor_id = db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name = db.Column(db.String(80),nullable=False)
    __table_args__ = (
        db.UniqueConstraint('supplier_id','kind','reference_key',name='uq_supplier_entry_reference'),
        db.CheckConstraint("kind IN ('invoice','opening','payment','credit','reversal')",name='ck_supplier_entry_kind'),
        db.CheckConstraint("delta_kopecks BETWEEN -1000000000000 AND 1000000000000 AND ((kind='invoice' AND delta_kopecks>0) OR (kind='opening' AND delta_kopecks<>0) OR (kind IN ('payment','credit') AND delta_kopecks<0) OR (kind='reversal' AND delta_kopecks<>0))",name='ck_supplier_entry_value'),
        db.CheckConstraint("(receipt_document_id IS NULL OR kind='invoice') AND (return_id IS NULL OR kind='credit') AND ((kind='reversal' AND reverses_id IS NOT NULL) OR (kind<>'reversal' AND reverses_id IS NULL))",name='ck_supplier_entry_links'),
    )


class SupplierLedgerOperation(db.Model):
    __tablename__ = 'supplier_ledger_operations'
    id = db.Column(db.Integer,primary_key=True)
    request_key = db.Column(db.String(36),nullable=False,unique=True)
    request_digest = db.Column(db.String(64),nullable=False)
    return_id = db.Column(db.Integer,db.ForeignKey('supplier_returns.id'),unique=True)
    entry_id = db.Column(db.Integer,db.ForeignKey('supplier_entries.id'),unique=True)
    actor_id = db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_at = db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint('(return_id IS NOT NULL AND entry_id IS NULL) OR (return_id IS NULL AND entry_id IS NOT NULL)',name='ck_supplier_operation_result'),)
