"""Work schedules and explicit attendance. All timestamps are naive UTC."""
from models import db
from pos import now_utc


class PersonnelShift(db.Model):
    __tablename__ = 'personnel_shifts'
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    employee_name = db.Column(db.String(80), nullable=False)
    employee_role = db.Column(db.String(20), nullable=False)
    planned_start = db.Column(db.DateTime, nullable=False)
    planned_end = db.Column(db.DateTime, nullable=False)
    cancelled_at = db.Column(db.DateTime)
    actual_start = db.Column(db.DateTime)
    actual_end = db.Column(db.DateTime)
    end_source = db.Column(db.String(12))
    revision = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    created_at = db.Column(db.DateTime, nullable=False, default=now_utc)
    __table_args__ = (
        db.Index('ix_personnel_schedule_employee_start', 'employee_id', 'planned_start'),
        db.Index('ix_personnel_schedule_start', 'planned_start'),
        db.Index('uq_personnel_open_attendance', 'employee_id', unique=True,
                 postgresql_where=db.text('actual_start IS NOT NULL AND actual_end IS NULL'),
                 sqlite_where=db.text('actual_start IS NOT NULL AND actual_end IS NULL')),
        db.CheckConstraint('planned_end > planned_start AND revision >= 0', name='ck_personnel_schedule_time'),
        db.CheckConstraint('actual_end IS NULL OR (actual_start IS NOT NULL AND actual_end > actual_start)', name='ck_personnel_actual_time'),
        db.CheckConstraint("(actual_end IS NULL AND end_source IS NULL) OR (actual_end IS NOT NULL AND end_source IS NOT NULL AND end_source IN ('employee','supervisor'))", name='ck_personnel_end_source'),
        db.CheckConstraint('cancelled_at IS NULL OR (actual_start IS NULL AND actual_end IS NULL)', name='ck_personnel_cancelled'),
    )


class PersonnelOperation(db.Model):
    __tablename__ = 'personnel_operations'
    id = db.Column(db.Integer, primary_key=True)
    shift_id = db.Column(db.Integer, db.ForeignKey('personnel_shifts.id'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('staff_users.id'), nullable=False)
    actor_name = db.Column(db.String(80), nullable=False)
    request_key = db.Column(db.String(36), nullable=False, unique=True)
    request_digest = db.Column(db.String(64), nullable=False)
    operation_type = db.Column(db.String(24), nullable=False)
    reason = db.Column(db.String(200), nullable=False)
    detail = db.Column(db.JSON, nullable=False)
    result = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=now_utc)
    __table_args__ = (db.CheckConstraint("operation_type IN ('create','edit','cancel','clock_in','clock_out','supervisor_out')", name='ck_personnel_operation_type'),)
