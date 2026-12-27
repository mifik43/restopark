"""FIFO valuation by warehouse arrival, exact kopecks, explicit unknown costs."""
from models import db
from stock_models import now

MAX_SAFE=9007199254740991


class StockCostLayer(db.Model):
    __tablename__='stock_cost_layers'
    id=db.Column(db.Integer,primary_key=True)
    warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),nullable=False)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False)
    origin=db.Column(db.String(12),nullable=False)
    source_movement_id=db.Column(db.Integer,db.ForeignKey('stock_movements.id'),index=True)
    source_layer_id=db.Column(db.Integer,db.ForeignKey('stock_cost_layers.id'),index=True)
    # Receipt origin is copied along transfer chains, never synthesized for
    # historical layers created before batch tracking.
    receipt_movement_id=db.Column(db.Integer,db.ForeignKey('stock_movements.id',name='fk_stock_cost_layer_receipt'),index=True)
    production_movement_id=db.Column(db.Integer,db.ForeignKey('stock_movements.id',name='fk_stock_cost_layer_production'),index=True)
    batch_code=db.Column(db.String(80))
    manufactured_on=db.Column(db.Date)
    expires_on=db.Column(db.Date)
    original_quantity_base=db.Column(db.BigInteger,nullable=False)
    remaining_quantity_base=db.Column(db.BigInteger,nullable=False)
    original_cost_kopecks=db.Column(db.BigInteger)
    remaining_cost_kopecks=db.Column(db.BigInteger)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(
        db.Index('ix_stock_cost_layers_fifo','warehouse_id','product_id','id'),
        db.Index('ix_stock_cost_layers_expiry','warehouse_id','product_id','expires_on','id'),
        db.CheckConstraint('(manufactured_on IS NULL OR expires_on IS NULL OR manufactured_on <= expires_on) AND ((manufactured_on IS NULL AND expires_on IS NULL) OR batch_code IS NOT NULL) AND (batch_code IS NULL OR receipt_movement_id IS NOT NULL OR production_movement_id IS NOT NULL) AND (receipt_movement_id IS NULL OR production_movement_id IS NULL)',name='ck_cost_layer_batch_dates'),
        db.CheckConstraint("(origin='opening' AND source_movement_id IS NULL AND source_layer_id IS NULL) OR (origin IN ('receipt','inventory','production') AND source_movement_id IS NOT NULL AND source_layer_id IS NULL) OR (origin='transfer' AND source_movement_id IS NOT NULL AND source_layer_id IS NOT NULL)",name='ck_cost_layer_origin'),
        db.CheckConstraint("(origin<>'production' OR (production_movement_id IS NOT NULL AND production_movement_id=source_movement_id AND batch_code IS NOT NULL AND manufactured_on IS NOT NULL AND expires_on IS NOT NULL)) AND (production_movement_id IS NULL OR origin IN ('production','transfer'))",name='ck_cost_layer_production_root'),
        db.CheckConstraint('original_quantity_base BETWEEN 1 AND 1000000000000 AND remaining_quantity_base BETWEEN 0 AND original_quantity_base AND revision>=0',name='ck_cost_layer_quantity'),
        db.CheckConstraint('original_cost_kopecks IS NULL OR (original_cost_kopecks BETWEEN 0 AND 9007199254740991 AND remaining_cost_kopecks IS NOT NULL AND remaining_cost_kopecks<=original_cost_kopecks)',name='ck_cost_layer_original'),
        db.CheckConstraint('remaining_cost_kopecks IS NULL OR (remaining_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (remaining_quantity_base>0 OR remaining_cost_kopecks=0))',name='ck_cost_layer_remaining'),
    )


class StockCostAllocation(db.Model):
    __tablename__='stock_cost_allocations'
    id=db.Column(db.Integer,primary_key=True)
    movement_id=db.Column(db.Integer,db.ForeignKey('stock_movements.id'),nullable=False,index=True)
    layer_id=db.Column(db.Integer,db.ForeignKey('stock_cost_layers.id'),nullable=False,index=True)
    quantity_base=db.Column(db.BigInteger,nullable=False)
    cost_kopecks=db.Column(db.BigInteger)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.UniqueConstraint('movement_id','layer_id',name='uq_cost_movement_layer'),
        db.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND (cost_kopecks IS NULL OR cost_kopecks BETWEEN 0 AND 9007199254740991)',name='ck_cost_allocation_values'))


class StockCostValuation(db.Model):
    """One audited valuation of a remaining previously unpriced layer; past
    allocations and original invoice costs are never rewritten."""
    __tablename__='stock_cost_valuations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    layer_id=db.Column(db.Integer,db.ForeignKey('stock_cost_layers.id'),nullable=False,unique=True)
    warehouse_name=db.Column(db.String(80),nullable=False)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    quantity_base=db.Column(db.BigInteger,nullable=False)
    cost_kopecks=db.Column(db.BigInteger,nullable=False)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint('quantity_base BETWEEN 1 AND 1000000000000 AND cost_kopecks BETWEEN 0 AND 1000000000000',name='ck_cost_valuation_values'),)
