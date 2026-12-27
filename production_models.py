"""Immutable production recipes, runs, and idempotent audit events."""
from models import db
from stock_models import now


class ProductionCatalogLock(db.Model):
    __tablename__='production_catalog_lock'
    id=db.Column(db.Integer,primary_key=True)
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    __table_args__=(db.CheckConstraint('id=1',name='ck_production_catalog_singleton'),)


class ProductionCard(db.Model):
    __tablename__='production_cards'
    id=db.Column(db.Integer,primary_key=True)
    output_product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False,index=True)
    output_sku=db.Column(db.String(40),nullable=False)
    output_name=db.Column(db.String(120),nullable=False)
    output_unit=db.Column(db.String(8),nullable=False)
    output_base=db.Column(db.BigInteger,nullable=False)
    version=db.Column(db.Integer,nullable=False)
    status=db.Column(db.String(12),nullable=False,default='published')
    instructions=db.Column(db.Text,nullable=False,default='')
    published_at=db.Column(db.DateTime,nullable=False,default=now)
    published_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    published_by_name=db.Column(db.String(80),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    retired_at=db.Column(db.DateTime)
    retired_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    retired_by_name=db.Column(db.String(80))
    retired_reason=db.Column(db.String(200))
    ingredients=db.relationship('ProductionIngredient',order_by='ProductionIngredient.product_id',lazy='selectin')
    __table_args__=(
        db.UniqueConstraint('output_product_id','version',name='uq_production_card_version'),
        db.Index('uq_production_active_card','output_product_id',unique=True,
            sqlite_where=db.text("status='published'"),postgresql_where=db.text("status='published'")),
        db.CheckConstraint("output_unit IN ('kg','l','pcs') AND output_base BETWEEN 1 AND 1000000000000 AND version>=1",name='ck_production_card_output'),
        db.CheckConstraint("(status='published' AND retired_at IS NULL AND retired_by_id IS NULL AND retired_by_name IS NULL AND retired_reason IS NULL) OR (status='retired' AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL AND retired_by_name IS NOT NULL AND retired_reason IS NOT NULL)",name='ck_production_card_state'))


class ProductionIngredient(db.Model):
    __tablename__='production_ingredients'
    card_id=db.Column(db.Integer,db.ForeignKey('production_cards.id'),primary_key=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),primary_key=True)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    quantity_base=db.Column(db.BigInteger,nullable=False)
    __table_args__=(db.CheckConstraint("base_unit IN ('kg','l','pcs') AND quantity_base BETWEEN 1 AND 1000000000000",name='ck_production_ingredient_quantity'),)


class ProductionRun(db.Model):
    __tablename__='production_runs'
    id=db.Column(db.Integer,primary_key=True)
    card_id=db.Column(db.Integer,db.ForeignKey('production_cards.id'),nullable=False,index=True)
    document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,unique=True)
    batch_count=db.Column(db.Integer,nullable=False)
    planned_output_base=db.Column(db.BigInteger,nullable=False)
    actual_output_base=db.Column(db.BigInteger,nullable=False)
    known_input_cost_kopecks=db.Column(db.BigInteger,nullable=False)
    actual_cost_kopecks=db.Column(db.BigInteger)
    card=db.relationship('ProductionCard',lazy='selectin')
    document=db.relationship('StockDocument',lazy='selectin')
    __table_args__=(db.CheckConstraint('batch_count BETWEEN 1 AND 1000 AND planned_output_base BETWEEN 1 AND 1000000000000 AND actual_output_base BETWEEN 1 AND 1000000000000',name='ck_production_run_quantity'),
        db.CheckConstraint('known_input_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_cost_kopecks IS NULL OR actual_cost_kopecks=known_input_cost_kopecks)',name='ck_production_run_cost'))


class ProductionOperation(db.Model):
    __tablename__='production_operations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    card_id=db.Column(db.Integer,db.ForeignKey('production_cards.id'),nullable=False,index=True)
    run_id=db.Column(db.Integer,db.ForeignKey('production_runs.id'),unique=True)
    operation_type=db.Column(db.String(12),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    result=db.Column(db.JSON,nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint("(operation_type IN ('publish','retire') AND run_id IS NULL) OR (operation_type='post' AND run_id IS NOT NULL)",name='ck_production_operation_type'),)
