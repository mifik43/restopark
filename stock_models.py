"""Warehouse identities, documents and immutable movements; integer base units.
A kilogram/litre is 1000 base ticks (gram/ml), a piece is one tick.
Receipt prices are optional invoice line costs in kopecks, not stock valuation.
"""
from datetime import datetime, timezone
from models import db, utc_iso


def now():return datetime.now(timezone.utc).replace(tzinfo=None)


class StockProduct(db.Model):
    __tablename__='stock_products'
    id=db.Column(db.Integer,primary_key=True)
    sku=db.Column(db.String(40),nullable=False)
    sku_key=db.Column(db.String(80),nullable=False,unique=True)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    minimum_base=db.Column(db.BigInteger,nullable=False,default=0,server_default='0')
    expiry_required=db.Column(db.Boolean,nullable=False,default=False,server_default=db.false())
    active=db.Column(db.Boolean,nullable=False,default=True)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    __table_args__=(db.CheckConstraint("base_unit IN ('kg','l','pcs')",name='ck_stock_product_unit'),
        db.CheckConstraint('minimum_base BETWEEN 0 AND 1000000000000 AND revision >= 0',name='ck_stock_product_limits'))


class StockWarehouse(db.Model):
    __tablename__='stock_warehouses'
    id=db.Column(db.Integer,primary_key=True)
    name=db.Column(db.String(80),nullable=False)
    name_key=db.Column(db.String(160),nullable=False,unique=True)
    active=db.Column(db.Boolean,nullable=False,default=True)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    __table_args__=(db.CheckConstraint('revision >= 0',name='ck_stock_warehouse_revision'),)


class StockSupplier(db.Model):
    __tablename__='stock_suppliers'
    id=db.Column(db.Integer,primary_key=True)
    name=db.Column(db.String(120),nullable=False)
    name_key=db.Column(db.String(240),nullable=False,unique=True)
    active=db.Column(db.Boolean,nullable=False,default=True)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    __table_args__=(db.CheckConstraint('revision >= 0',name='ck_stock_supplier_revision'),)


class StockBalance(db.Model):
    __tablename__='stock_balances'
    warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),primary_key=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),primary_key=True)
    quantity_base=db.Column(db.BigInteger,nullable=False,default=0)
    revision=db.Column(db.Integer,nullable=False,default=0)
    __table_args__=(db.CheckConstraint('quantity_base BETWEEN 0 AND 1000000000000 AND revision >= 0',name='ck_stock_balance_limits'),
        db.Index('ix_stock_balances_product_id','product_id'))


class StockDocument(db.Model):
    __tablename__='stock_documents'
    id=db.Column(db.Integer,primary_key=True)
    number=db.Column(db.String(20),nullable=False,unique=True)
    doc_type=db.Column(db.String(20),nullable=False)
    origin=db.Column(db.String(12),nullable=False,default='manual',server_default='manual')
    status=db.Column(db.String(12),nullable=False,default='draft')
    from_warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),index=True)
    from_warehouse_name=db.Column(db.String(80))
    to_warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),index=True)
    to_warehouse_name=db.Column(db.String(80))
    supplier_id=db.Column(db.Integer,db.ForeignKey('stock_suppliers.id'),index=True)
    supplier_name=db.Column(db.String(120))
    reference=db.Column(db.String(120))
    reason=db.Column(db.String(200),nullable=False)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    created_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_by_name=db.Column(db.String(80),nullable=False)
    posted_at=db.Column(db.DateTime)
    posted_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    posted_by_name=db.Column(db.String(80))
    voided_at=db.Column(db.DateTime)
    voided_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    voided_by_name=db.Column(db.String(80))
    lines=db.relationship('StockDocumentLine',order_by='StockDocumentLine.id',cascade='all, delete-orphan',lazy='selectin')
    __table_args__=(db.CheckConstraint('revision >= 0',name='ck_stock_doc_revision'),
        db.CheckConstraint("(origin='manual' AND doc_type<>'production') OR (origin='recipe' AND doc_type='writeoff' AND status='posted') OR (origin='production' AND doc_type='production' AND status='posted')",name='ck_stock_document_origin'),
        db.CheckConstraint("(doc_type='receipt' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NOT NULL) OR (doc_type='transfer' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NOT NULL AND from_warehouse_id<>to_warehouse_id AND supplier_id IS NULL) OR (doc_type='writeoff' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NULL AND supplier_id IS NULL) OR (doc_type='inventory' AND from_warehouse_id IS NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NULL) OR (doc_type='production' AND from_warehouse_id IS NOT NULL AND to_warehouse_id IS NOT NULL AND supplier_id IS NULL)",name='ck_stock_document_type'),
        db.CheckConstraint("(status='draft' AND posted_at IS NULL AND posted_by_id IS NULL AND posted_by_name IS NULL AND voided_at IS NULL AND voided_by_id IS NULL AND voided_by_name IS NULL) OR (status='posted' AND posted_at IS NOT NULL AND posted_by_id IS NOT NULL AND posted_by_name IS NOT NULL AND voided_at IS NULL AND voided_by_id IS NULL AND voided_by_name IS NULL) OR (status='void' AND posted_at IS NULL AND posted_by_id IS NULL AND posted_by_name IS NULL AND voided_at IS NOT NULL AND voided_by_id IS NOT NULL AND voided_by_name IS NOT NULL)",name='ck_stock_document_status'))


class StockDocumentLine(db.Model):
    __tablename__='stock_document_lines'
    id=db.Column(db.Integer,primary_key=True)
    document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,index=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False,index=True)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    input_unit=db.Column(db.String(8),nullable=False)
    input_quantity=db.Column(db.String(24),nullable=False)
    quantity_base=db.Column(db.BigInteger,nullable=False)
    expected_base=db.Column(db.BigInteger)
    expected_revision=db.Column(db.Integer)
    delta_base=db.Column(db.BigInteger)
    receipt_cost_kopecks=db.Column(db.BigInteger)
    batch_code=db.Column(db.String(80))
    manufactured_on=db.Column(db.Date)
    expires_on=db.Column(db.Date)
    # An explicit draft selection; the immutable actual allocation has its FK.
    target_layer_id=db.Column(db.Integer)
    target_layer_revision=db.Column(db.Integer)
    __table_args__=(db.Index('uq_stock_document_product_batch','document_id','product_id',db.func.coalesce(batch_code,''),unique=True),
        db.CheckConstraint('(manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on) AND ((manufactured_on IS NULL AND expires_on IS NULL) OR batch_code IS NOT NULL)',name='ck_stock_line_batch_dates'),
        db.CheckConstraint('(target_layer_id IS NULL AND target_layer_revision IS NULL) OR (target_layer_id IS NOT NULL AND target_layer_id > 0 AND target_layer_revision IS NOT NULL AND target_layer_revision >= 0 AND batch_code IS NULL AND manufactured_on IS NULL AND expires_on IS NULL)',name='ck_stock_line_batch_target'),
        db.CheckConstraint("base_unit IN ('kg','l','pcs') AND input_unit IN ('kg','g','l','ml','pcs')",name='ck_stock_line_unit'),
        db.CheckConstraint('quantity_base BETWEEN 0 AND 1000000000000 AND (expected_base IS NULL OR expected_base BETWEEN 0 AND 1000000000000) AND (expected_revision IS NULL OR expected_revision >= 0) AND (receipt_cost_kopecks IS NULL OR receipt_cost_kopecks BETWEEN 0 AND 1000000000000)',name='ck_stock_line_limits'),
        db.CheckConstraint('(expected_base IS NULL AND expected_revision IS NULL) OR (expected_base IS NOT NULL AND expected_revision IS NOT NULL)',name='ck_stock_line_baseline'),
        db.CheckConstraint('delta_base IS NULL OR delta_base BETWEEN -1000000000000 AND 1000000000000',name='ck_stock_line_delta'))


class StockMovement(db.Model):
    __tablename__='stock_movements'
    id=db.Column(db.Integer,primary_key=True)
    document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,index=True)
    line_id=db.Column(db.Integer,db.ForeignKey('stock_document_lines.id'),nullable=False)
    document_number=db.Column(db.String(20),nullable=False)
    document_type=db.Column(db.String(20),nullable=False)
    origin=db.Column(db.String(12),nullable=False,default='manual',server_default='manual')
    warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),nullable=False,index=True)
    warehouse_name=db.Column(db.String(80),nullable=False)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False,index=True)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    delta_base=db.Column(db.BigInteger,nullable=False)
    balance_after=db.Column(db.BigInteger,nullable=False)
    cost_kopecks=db.Column(db.BigInteger)
    known_cost_kopecks=db.Column(db.BigInteger)
    unpriced_quantity_base=db.Column(db.BigInteger)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    __table_args__=(db.UniqueConstraint('line_id','warehouse_id',name='uq_stock_movement_line_warehouse'),
        db.CheckConstraint('delta_base <> 0 AND delta_base BETWEEN -1000000000000 AND 1000000000000 AND balance_after BETWEEN 0 AND 1000000000000',name='ck_stock_movement_limits'),
        db.CheckConstraint("base_unit IN ('kg','l','pcs') AND document_type IN ('receipt','transfer','writeoff','inventory','production')",name='ck_stock_movement_type'),
        db.CheckConstraint("(origin='manual' AND document_type<>'production') OR (origin='recipe' AND document_type='writeoff') OR (origin='production' AND document_type='production')",name='ck_stock_movement_origin'),
        db.CheckConstraint("(known_cost_kopecks IS NULL AND unpriced_quantity_base IS NULL AND cost_kopecks IS NULL) OR (known_cost_kopecks IS NOT NULL AND known_cost_kopecks BETWEEN 0 AND 9007199254740991 AND unpriced_quantity_base IS NOT NULL AND unpriced_quantity_base BETWEEN 0 AND abs(delta_base) AND ((unpriced_quantity_base=0 AND cost_kopecks IS NOT NULL AND cost_kopecks=known_cost_kopecks) OR (unpriced_quantity_base>0 AND cost_kopecks IS NULL)))",name='ck_stock_movement_cost'))


class StockOperation(db.Model):
    __tablename__='stock_operations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,index=True)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    operation_type=db.Column(db.String(20),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    detail=db.Column(db.JSON,nullable=False)
    result=db.Column(db.JSON,nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint("operation_type IN ('create','edit','post','void')",name='ck_stock_operation_type'),)

    def to_dict(self):
        return {'id':self.id,'type':self.operation_type,'actor':self.actor_name,'reason':self.reason,
                'detail':self.detail,'created_at':utc_iso(self.created_at)}
