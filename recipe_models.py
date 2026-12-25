"""Versioned per-portion recipes and immutable order/consumption snapshots."""
from models import db, utc_iso
from stock_models import now


class RecipeVersion(db.Model):
    __tablename__='recipe_versions'
    id=db.Column(db.Integer,primary_key=True)
    menu_item_id=db.Column(db.Integer,db.ForeignKey('menu_items.id'),nullable=False,index=True)
    menu_item_name=db.Column(db.String(200),nullable=False)
    version_number=db.Column(db.Integer,nullable=False)
    status=db.Column(db.String(12),nullable=False,default='draft')
    warehouse_id=db.Column(db.Integer,db.ForeignKey('stock_warehouses.id'),nullable=False)
    warehouse_name=db.Column(db.String(80),nullable=False)
    output_label=db.Column(db.String(120),nullable=False,default='')
    instructions=db.Column(db.Text,nullable=False,default='')
    revision=db.Column(db.Integer,nullable=False,default=0,server_default='0')
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    created_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_by_name=db.Column(db.String(80),nullable=False)
    published_at=db.Column(db.DateTime)
    published_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    published_by_name=db.Column(db.String(80))
    retired_at=db.Column(db.DateTime)
    retired_by_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'))
    retired_by_name=db.Column(db.String(80))
    retired_reason=db.Column(db.String(200))
    ingredients=db.relationship('RecipeIngredient',order_by='RecipeIngredient.id',cascade='all, delete-orphan',lazy='selectin')
    covered_options=db.relationship('RecipeCoveredOption',order_by='RecipeCoveredOption.id',cascade='all, delete-orphan',lazy='selectin')
    __table_args__=(db.UniqueConstraint('menu_item_id','version_number',name='uq_recipe_dish_version'),
        db.Index('uq_recipe_published_dish','menu_item_id',unique=True,postgresql_where=db.text("status = 'published'"),sqlite_where=db.text("status = 'published'")),
        db.CheckConstraint("version_number > 0 AND revision >= 0 AND status IN ('draft','published','retired','void')",name='ck_recipe_version'),
        db.CheckConstraint("(status='draft' AND published_at IS NULL AND published_by_id IS NULL AND retired_at IS NULL AND retired_by_id IS NULL) OR (status='published' AND published_at IS NOT NULL AND published_by_id IS NOT NULL AND retired_at IS NULL AND retired_by_id IS NULL) OR (status='retired' AND published_at IS NOT NULL AND published_by_id IS NOT NULL AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL) OR (status='void' AND published_at IS NULL AND published_by_id IS NULL AND retired_at IS NOT NULL AND retired_by_id IS NOT NULL)",name='ck_recipe_lifecycle'))


class RecipeCoveredOption(db.Model):
    __tablename__='recipe_covered_options'
    id=db.Column(db.Integer,primary_key=True)
    version_id=db.Column(db.Integer,db.ForeignKey('recipe_versions.id'),nullable=False,index=True)
    option_id=db.Column(db.Integer,db.ForeignKey('modifier_options.id'),nullable=False)
    name=db.Column(db.String(80),nullable=False)
    group_name=db.Column(db.String(80),nullable=False)
    __table_args__=(db.UniqueConstraint('version_id','option_id',name='uq_recipe_covered_option'),)


class RecipeIngredient(db.Model):
    __tablename__='recipe_ingredients'
    id=db.Column(db.Integer,primary_key=True)
    version_id=db.Column(db.Integer,db.ForeignKey('recipe_versions.id'),nullable=False,index=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    input_unit=db.Column(db.String(8),nullable=False)
    gross_input=db.Column(db.String(24),nullable=False)
    net_input=db.Column(db.String(24),nullable=False)
    gross_base=db.Column(db.BigInteger,nullable=False)
    net_base=db.Column(db.BigInteger,nullable=False)
    modifier_option_id=db.Column(db.Integer,db.ForeignKey('modifier_options.id'))
    scope_key=db.Column(db.Integer,nullable=False,default=0)
    __table_args__=(db.UniqueConstraint('version_id','scope_key','product_id',name='uq_recipe_scope_product'),
        db.CheckConstraint('gross_base BETWEEN 1 AND 1000000000000 AND net_base BETWEEN 0 AND gross_base',name='ck_recipe_norm'),
        db.CheckConstraint('(modifier_option_id IS NULL AND scope_key=0) OR (modifier_option_id IS NOT NULL AND scope_key=modifier_option_id)',name='ck_recipe_scope'))


class OrderItemRecipeIngredient(db.Model):
    __tablename__='order_item_recipe_ingredients'
    id=db.Column(db.Integer,primary_key=True)
    order_item_id=db.Column(db.Integer,db.ForeignKey('order_items.id'),nullable=False,index=True)
    product_id=db.Column(db.Integer,db.ForeignKey('stock_products.id'),nullable=False)
    sku=db.Column(db.String(40),nullable=False)
    name=db.Column(db.String(120),nullable=False)
    base_unit=db.Column(db.String(8),nullable=False)
    gross_base=db.Column(db.BigInteger,nullable=False)
    net_base=db.Column(db.BigInteger,nullable=False)
    __table_args__=(db.UniqueConstraint('order_item_id','product_id',name='uq_order_recipe_product'),
        db.CheckConstraint('gross_base BETWEEN 1 AND 1000000000000 AND net_base BETWEEN 0 AND gross_base',name='ck_order_recipe_norm'),)

    def to_dict(self):
        from stock import display
        return dict(product_id=self.product_id,sku=self.sku,name=self.name,base_unit=self.base_unit,
            gross_base=display(self.base_unit,self.gross_base),net_base=display(self.base_unit,self.net_base))


class RecipeConsumption(db.Model):
    __tablename__='recipe_consumptions'
    id=db.Column(db.Integer,primary_key=True)
    origin_item_id=db.Column(db.Integer,db.ForeignKey('order_items.id'),nullable=False,unique=True)
    order_id=db.Column(db.Integer,db.ForeignKey('orders.id'),nullable=False,index=True)
    recipe_version_id=db.Column(db.Integer,db.ForeignKey('recipe_versions.id'),nullable=False)
    stock_document_id=db.Column(db.Integer,db.ForeignKey('stock_documents.id'),nullable=False,unique=True)
    portion_count=db.Column(db.Integer,nullable=False)
    actual_cost_kopecks=db.Column(db.BigInteger)
    known_cost_kopecks=db.Column(db.BigInteger)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint('portion_count > 0',name='ck_recipe_consumption_portions'),
        db.CheckConstraint("(known_cost_kopecks IS NULL AND actual_cost_kopecks IS NULL) OR (known_cost_kopecks IS NOT NULL AND known_cost_kopecks BETWEEN 0 AND 9007199254740991 AND (actual_cost_kopecks IS NULL OR actual_cost_kopecks=known_cost_kopecks))",name='ck_recipe_consumption_cost'))


class RecipeOperation(db.Model):
    __tablename__='recipe_operations'
    id=db.Column(db.Integer,primary_key=True)
    request_key=db.Column(db.String(36),nullable=False,unique=True)
    request_digest=db.Column(db.String(64),nullable=False)
    version_id=db.Column(db.Integer,db.ForeignKey('recipe_versions.id'),nullable=False,index=True)
    related_version_id=db.Column(db.Integer,db.ForeignKey('recipe_versions.id'),index=True)
    actor_id=db.Column(db.Integer,db.ForeignKey('staff_users.id'),nullable=False)
    actor_name=db.Column(db.String(80),nullable=False)
    operation_type=db.Column(db.String(20),nullable=False)
    reason=db.Column(db.String(200),nullable=False)
    detail=db.Column(db.JSON,nullable=False)
    result=db.Column(db.JSON,nullable=False)
    created_at=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint("operation_type IN ('create','edit','publish','retire','void')",name='ck_recipe_operation_type'),)

    def to_dict(self):return dict(id=self.id,type=self.operation_type,actor=self.actor_name,reason=self.reason,detail=self.detail,created_at=utc_iso(self.created_at))
