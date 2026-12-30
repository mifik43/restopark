"""Synthetic staff scheduling and attendance; no live data."""
from test_foundation import app, database, login, uri  # noqa:F401
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest
from models import db, StaffUser, Order, OrderItem, OrderItemEvent
from personnel import parse_local, ShiftError
from personnel_models import PersonnelShift, PersonnelOperation


def call(client, csrf, path, payload, key=None):
    return client.post(path,json=payload,headers={'X-CSRFToken':csrf,'Idempotency-Key':key or str(uuid4())})


def create(client, t, employee, start='2026-12-27T09:00', end='2026-12-27T18:00', reason='План по графику', key=None):
    return call(client,t,'/api/personnel/shifts',dict(employee_id=employee,planned_start=start,planned_end=end,reason=reason),key)


def change(client,t,shift,action,payload,key=None):
    return call(client,t,f'/api/personnel/shifts/{shift}/{action}',payload,key)


def staff_id(username):
    with app.app_context():return StaffUser.query.filter_by(username=username).one().id


def test_acl_schedule_overlap_past_audit_and_replay(monkeypatch):
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Moscow')
    monkeypatch.setattr('personnel.now_utc',lambda: datetime(2026,12,27,6,0))
    guest=app.test_client()
    a,at=login('admin');m,mt=login('manager');w,wt=login('waiter');k,kt=login('kitchen')
    waiter=staff_id('waiter')
    assert guest.get('/api/personnel/schedule').status_code==401
    assert w.get('/api/personnel/schedule?employee_id='+str(staff_id('kitchen'))).status_code==403
    assert w.get('/api/personnel/report.csv').status_code==403
    assert create(w,wt,waiter).status_code==403
    key=str(uuid4());r=create(m,mt,waiter,key=key);assert r.status_code==200,r.json
    shift=r.json['shift_id']
    assert r.json['request_key']==key
    assert create(m,mt,waiter,key=key).json==dict(r.json,replayed=True)
    assert create(a,at,waiter,key=key).status_code==409
    assert create(m,mt,waiter,reason='other',key=key).status_code==409
    assert create(m,mt,waiter,start='2026-12-27T17:59',end='2026-12-27T20:00').status_code==409
    assert create(m,mt,waiter,start='2026-12-27T18:00',end='2026-12-27T20:00').status_code==200
    assert create(m,mt,staff_id('kitchen')).status_code==200
    assert change(k,kt,shift,'clock_in',{'revision':0}).status_code==404
    assert k.get(f'/api/personnel/shifts/{shift}/audit').status_code==404
    assert change(w,wt,shift,'edit',{'revision':0,'planned_start':'2026-12-27T09:00','planned_end':'2026-12-27T17:00','reason':'bad'}).status_code==403
    old=create(m,mt,waiter,start='2026-12-25T09:00',end='2026-12-25T17:00').json['shift_id']
    edit=dict(revision=0,planned_start='2026-12-25T10:00',planned_end='2026-12-25T17:00',reason='Уточнили старый план')
    assert change(m,mt,old,'edit',edit).status_code==200
    assert change(m,mt,old,'edit',edit).status_code==409
    assert change(m,mt,old,'cancel',dict(revision=1,reason='Отмена')).status_code==200
    audit=w.get(f'/api/personnel/shifts/{old}/audit').json['operations']
    assert [v['action'] for v in audit]==['cancel','edit','create']
    assert audit[1]['detail']['before']['planned_start']=='2026-12-25T06:00:00+00:00'
    assert audit[1]['detail']['after']['planned_start']=='2026-12-25T07:00:00+00:00'
    report=w.get('/api/personnel/schedule?start=2026-12-27&end=2026-12-27').json
    assert len(report['shifts'])==2 and all(x['employee_id']==waiter for x in report['shifts'])
    assert report['summary'][0]['actual_minutes'] is None
    r=w.get('/personnel');assert r.status_code==200 and r.headers['Cache-Control']=='no-store'
    assert b'worker' not in r.data
    assert m.get('/personnel?start=2026-12-27&end=2026-12-27').status_code==200
    assert m.get('/api/personnel/schedule?start=2026-12-01&end=2027-01-01').status_code==400


def test_actual_marks_immutable_report_and_supervisor(monkeypatch):
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Moscow')
    moment=[datetime(2026,12,27,4,0)]
    monkeypatch.setattr('personnel.now_utc',lambda:moment[0])
    m,mt=login('manager');w,wt=login('waiter');k,kt=login('kitchen')
    waiter=staff_id('waiter')
    shift=create(m,mt,waiter).json['shift_id']
    next_shift=create(m,mt,waiter,start='2026-12-27T18:00',end='2026-12-28T02:00').json['shift_id']
    assert change(w,wt,shift,'clock_in',{'revision':0}).status_code==409
    moment[0]=datetime(2026,12,27,5,45)
    key=str(uuid4());r=change(w,wt,shift,'clock_in',{'revision':0},key)
    assert r.status_code==200,r.json
    assert r.json['request_key']==key and r.json['revision']==1 and r.json['status']=='working'
    assert change(w,wt,shift,'clock_in',{'revision':0},key).json==dict(r.json,replayed=True)
    assert change(w,wt,shift,'clock_in',{'revision':0}).status_code==409
    assert change(m,mt,shift,'cancel',{'revision':1,'reason':'Нельзя'}).status_code==409
    assert change(m,mt,shift,'edit',{'revision':1,'planned_start':'2026-12-27T09:00','planned_end':'2026-12-27T17:00','reason':'Нельзя'}).status_code==409
    moment[0]=datetime(2026,12,27,15,0)
    assert change(w,wt,next_shift,'clock_in',{'revision':0}).status_code==409
    own=w.get('/api/personnel/schedule?start=2026-12-28&end=2026-12-29').json
    assert own['open_own']['id']==shift and not own['shifts']
    assert change(w,wt,shift,'clock_out',{'revision':1,'actual_end':'2026-12-27T18:00'}).status_code==400
    assert change(w,wt,shift,'clock_out',{'revision':1}).status_code==200
    assert change(w,wt,next_shift,'clock_in',{'revision':0}).status_code==200
    moment[0]=datetime(2026,12,28,2,0)
    assert change(m,mt,next_shift,'supervisor_out',{'revision':1,'actual_end':'2026-12-28T07:00','reason':'Недопустимое будущее'}).status_code==400
    assert change(w,wt,next_shift,'supervisor_out',{'revision':1,'actual_end':'2026-12-28T01:00','reason':'Сам себе'}).status_code==403
    assert change(m,mt,next_shift,'supervisor_out',{'revision':1,'actual_end':'2026-12-28T02:00','reason':'Подтверждённое окончание'}).status_code==200
    report=m.get('/api/personnel/schedule?start=2026-12-27&end=2026-12-27').json
    assert len(report['shifts'])==2
    assert report['shifts'][0]['actual_minutes']==555 and report['shifts'][0]['difference_minutes']==15
    assert report['shifts'][1]['actual_minutes']==480 and report['shifts'][1]['end_source']=='supervisor'
    tot=report['summary'][0]
    assert tot['planned_minutes']==1020 and tot['actual_minutes']==1035 and tot['difference_minutes']==15
    assert m.get('/api/personnel/schedule?start=2026-12-28&end=2026-12-28').json['shifts']==[]
    with app.app_context():
        order=Order(order_number='WORK',status='completed',paid=False,total_price=250);db.session.add(order);db.session.flush()
        item=OrderItem(order_id=order.id,menu_item_id=1,quantity=3,price=250,status='completed');db.session.add(item);db.session.flush()
        db.session.add(OrderItemEvent(order_item_id=item.id,actor_id=waiter,status='completed',created_at=datetime(2026,12,27,6)))
        db.session.commit()
    assert m.get('/api/personnel/schedule?start=2026-12-27&end=2026-12-27').json['summary'][0]['activity_completed']==1
    assert w.get('/api/personnel/schedule?start=2026-12-27&end=2026-12-27').json['summary'][0]['activity_completed']==0
    assert m.get('/api/personnel/report.csv?start=2026-12-27&end=2026-12-27').status_code==200


def test_dst_and_explicit_duration_limits(monkeypatch):
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Berlin')
    with app.app_context():
        with pytest.raises(ShiftError):parse_local('2026-03-29T02:30')
        with pytest.raises(ShiftError):parse_local('2026-10-25T02:30')
        assert parse_local('2026-03-29T03:30')==datetime(2026,3,29,1,30)
    a,at=login('admin');employee=staff_id('cashier')
    assert create(a,at,employee,start='2026-03-29T00:00',end='2026-03-29T05:00').status_code==200
    assert create(a,at,employee,start='2026-03-29T02:30',end='2026-03-29T03:00').status_code==400
    assert create(a,at,employee,start='2026-04-02T00:00',end='2026-04-03T00:01').status_code==400
    row=a.get('/api/personnel/schedule?start=2026-03-29&end=2026-03-29').json['shifts'][0]
    assert row['planned_minutes']==240


@pytest.mark.skipif(uri=='sqlite://',reason='PostgreSQL concurrent locks')
def test_competing_overlapping_schedules_serialized(monkeypatch):
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Moscow')
    employee=staff_id('cashier')
    a,at=login('admin');m,mt=login('manager')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=[f.result() for f in (pool.submit(create,a,at,employee),pool.submit(create,m,mt,employee))]
    assert sorted(r.status_code for r in results)==[200,409]
    with app.app_context():assert PersonnelShift.query.count()==1 and PersonnelOperation.query.count()==1


def test_personnel_migration_preserves_existing_staff():
    from pathlib import Path
    from flask_migrate import upgrade
    from werkzeug.security import generate_password_hash
    from sqlalchemy import text
    root=Path(__file__).resolve().parents[1]
    with app.app_context():
        db.drop_all()
        db.session.execute(text('DROP TABLE IF EXISTS alembic_version'))
        db.session.commit()
        upgrade(directory=str(root/'migrations'),revision='20261227_settlements')
        db.session.add(StaffUser(username='existing_chef',role='kitchen',password_hash=generate_password_hash('synthetic-existing-account')))
        db.session.commit()
        upgrade(directory=str(root/'migrations'),revision='20261227_personnel')
        assert StaffUser.query.filter_by(username='existing_chef').count()==1
        assert PersonnelShift.query.count()==0 and PersonnelOperation.query.count()==0


def test_legacy_personnel_journal_replay_acknowledges_original_request_key(monkeypatch):
    monkeypatch.setitem(app.config,'RESTAURANT_TIMEZONE','Europe/Moscow')
    monkeypatch.setattr('personnel.now_utc',lambda: datetime(2026,12,27,6,0))
    manager,t=login('manager');waiter=staff_id('waiter')
    key=str(uuid4());result=create(manager,t,waiter,key=key).json
    assert result['request_key']==key and result['revision']==0
    with app.app_context():
        # The stored journal result intentionally retains its original shape.
        event=PersonnelOperation.query.filter_by(request_key=key).one()
        assert event.result=={k:v for k,v in result.items() if k not in ('request_key','replayed')}
    assert create(manager,t,waiter,key=key).json==dict(result,replayed=True)
    with app.app_context():
        assert PersonnelShift.query.count()==1 and PersonnelOperation.query.count()==1
