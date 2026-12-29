"""Booking -> real visit -> order and concurrent table protection, synthetic DB only."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import text
from flask_migrate import upgrade

from test_foundation import app, database, token, login, staff_post, uri, ROOT
from test_pos import setup_hall, open_table, staff_order, finish, post
from models import db, DiningVisit, DiningTable, Order, VisitEvent
from reservation_models import TableReservation, ReservationEvent
from personnel import local_input
import reservations

BASE='/api/pos/reservations'
AT=datetime(2026,12,30,12,0)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(reservations,'now_utc',lambda:AT)
    app.config.update(RESTAURANT_TIMEZONE='Europe/Moscow')


def payload(tid,start=AT,end=None,**extra):
    with app.app_context():
        data=dict(table_id=tid,party_size=3,starts_at=local_input(start),ends_at=local_input(end or start+timedelta(hours=2)),guest_name='Synthetic guest',phone='+7 000 000-00-00',note='Synthetic note')
    return {**data,**extra}


def reserve(client,t,data,key=None):
    return post(client,t,BASE,data,**{'Idempotency-Key':key or str(uuid.uuid4())})


def mutate(client,t,ident,action,revision=0,**data):
    return post(client,t,f'{BASE}/{ident}/{action}',dict(revision=revision,**data))


def booking_list(client):
    response=client.get(BASE+'?day=2026-12-30');assert response.status_code==200,response.json
    assert response.headers['Cache-Control']=='no-store'
    return response.json['reservations']


def test_booking_arrive_seat_orders_and_privacy():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen');cashier,c=login('cashier')
    guest=app.test_client();g=token(guest)
    assert guest.get('/pos/reservations').status_code==302
    assert guest.get(BASE).status_code==401 and kitchen.get(BASE).status_code==403
    assert reserve(guest,g,payload(tables[0])).status_code==401
    assert reserve(kitchen,k,payload(tables[0])).status_code==403
    assert waiter.get('/pos/reservations').status_code==200
    assert waiter.post(BASE,json=payload(tables[0])).status_code==400
    key=str(uuid.uuid4()); data=payload(tables[0])
    response=reserve(waiter,w,data,key);assert response.status_code==201,response.json
    ident=response.json['reservation_id']
    replay=reserve(waiter,w,data,key);assert replay.status_code==200 and replay.json['reservation_id']==ident
    assert reserve(waiter,w,{**data,'guest_name':'Changed'},key).status_code==409
    assert reserve(admin,a,data,key).status_code==409
    row=booking_list(waiter)[0];assert row['status']=='booked' and row['can_seat'] and row['guest_name']=='Synthetic guest'
    hall=waiter.get('/api/pos/hall');assert 'Synthetic guest' not in hall.text and 'Synthetic note' not in hall.text and '000-00-00' not in hall.text
    assert hall.json['rooms'][0]['tables'][0]['reservation']['party_size']==3
    assert post(waiter,w,f'/api/pos/tables/{tables[0]}/open').status_code==409
    assert mutate(waiter,w,ident,'arrived').status_code==200
    assert booking_list(waiter)[0]['status']=='arrived'
    assert mutate(waiter,w,ident,'seat').status_code==409 # stale revision
    response=mutate(waiter,w,ident,'seat',1);assert response.status_code==200,response.json
    visit=response.json['visit_id'];assert mutate(waiter,w,ident,'seat',1).json['visit_id']==visit
    # Existing real POS order and kitchen/cash workflows work unchanged.
    order=staff_order(waiter,w,visit);assert order.status_code in (200,201),order.json
    with app.app_context():
        oid=Order.query.filter_by(visit_id=visit).one().id
        assert DiningVisit.query.count()==1 and TableReservation.query.one().visit_id==visit
    finish(kitchen,k,waiter,w,cashier,c,oid)
    assert post(waiter,w,f'/api/pos/visits/{visit}/close').status_code==200
    assert booking_list(waiter)[0]['status']=='completed'
    assert mutate(waiter,w,ident,'seat',2).status_code==409
    history=waiter.get(f'{BASE}/{ident}/history');assert history.status_code==200
    assert [event['action'] for event in history.json['events']]==['seated','arrived','created']
    assert all(value not in history.text for value in ('Synthetic guest','Synthetic note','000-00-00'))
    with app.app_context():assert ReservationEvent.query.count()==3 and VisitEvent.query.count()==2


def test_overlaps_capacity_transfer_and_stale_edits():
    admin,a,room,tables=setup_hall(); waiter,w=login('waiter')
    # Adjacent appointments can coexist; early seating of the first should
    # not be blocked by the following appointment's 15-minute protection.
    first=reserve(waiter,w,payload(tables[0],AT-timedelta(minutes=10),AT+timedelta(minutes=10)))
    assert first.status_code==201,first.json
    f=first.json['reservation_id']
    second=reserve(waiter,w,payload(tables[0],AT+timedelta(minutes=10),AT+timedelta(hours=2)))
    assert second.status_code==201,second.json
    s=second.json['reservation_id']
    assert reserve(waiter,w,payload(tables[0],AT,AT+timedelta(hours=1))).status_code==409
    assert reserve(waiter,w,payload(tables[1],party_size=5)).status_code==409
    blocked=next(r for r in booking_list(waiter) if r['id']==s)
    assert blocked['earlier_hold'] and not blocked['can_seat']
    assert mutate(waiter,w,s,'seat').status_code==409 # preceding hold still active
    visit=mutate(waiter,w,f,'seat');assert visit.status_code==200,visit.json
    assert mutate(waiter,w,s,'seat').status_code==409 # actual open bill
    assert post(waiter,w,f'/api/pos/visits/{visit.json["visit_id"]}/close').status_code==200
    # Reschedule on another table and reject stale edit/oversized table change.
    future=payload(tables[1],AT+timedelta(minutes=10),AT+timedelta(hours=2))
    assert mutate(waiter,w,s,'edit',0,**future).status_code==200
    assert mutate(waiter,w,s,'edit',0,**future).status_code==409
    table=dict(room_id=room,label='Стол 2',seats=2,x=2,y=1,active=True)
    assert post(admin,a,f'/api/pos/tables/{tables[1]}',table).status_code==409
    assert post(admin,a,f'/api/pos/tables/{tables[1]}',{**table,'seats':4,'active':False}).status_code==409
    assert post(admin,a,f'/api/pos/tables/{tables[1]}',{**table,'seats':4,'label':'Renamed'}).status_code==409
    # Ordinary open and transfer cannot bypass a protected booking.
    ordinary=open_table(waiter,w,tables[0]);assert ordinary
    move=dict(expected_table_id=tables[0],target_table_id=tables[1],reason='Synthetic move')
    assert post(waiter,w,f'/api/pos/visits/{ordinary}/transfer',move,**{'Idempotency-Key':str(uuid.uuid4())}).status_code==409
    assert mutate(waiter,w,s,'cancelled',1).status_code==200
    assert post(waiter,w,f'/api/pos/visits/{ordinary}/transfer',move,**{'Idempotency-Key':str(uuid.uuid4())}).status_code==200
    assert booking_list(waiter)[1]['status']=='cancelled'


def test_validation_and_no_show(monkeypatch):
    admin,a,room,tables=setup_hall()
    for bad in [dict(table_id=True),dict(party_size=True),dict(phone='<script>'),dict(note='x'*241),dict(guest_name=''),dict(starts_at='2026-99-99T12:00'),dict(ends_at='2026-12-30T15:05')]:
        assert reserve(admin,a,payload(tables[0],**bad)).status_code==400
    assert reserve(admin,a,payload(tables[0],AT+timedelta(days=181))).status_code==400
    open_table(admin,a,tables[1])
    assert reserve(admin,a,payload(tables[1])).status_code==409
    assert reserve(admin,a,payload(tables[1],AT+timedelta(hours=1))).status_code==201
    future=reserve(admin,a,payload(tables[0],AT+timedelta(hours=2)));assert future.status_code==201
    ident=future.json['reservation_id']
    assert mutate(admin,a,ident,'seat').status_code==409
    assert mutate(admin,a,ident,'arrived').status_code==409
    assert mutate(admin,a,ident,'no_show').status_code==409
    monkeypatch.setattr(reservations,'now_utc',lambda:AT+timedelta(hours=2,minutes=16))
    assert mutate(admin,a,ident,'no_show').status_code==200
    assert mutate(admin,a,ident,'seat',1).status_code==409
    assert any(r['id']==ident and r['status']=='no_show' for r in booking_list(admin))
    assert post(admin,a,f'/api/pos/tables/{tables[0]}/open').status_code==201
    assert admin.get(BASE+'?day=not-date').status_code==400
    assert admin.get(BASE+'?state=unknown').status_code==400
    assert admin.get(BASE+'?page=10001').status_code==400
    assert admin.get(BASE+'?table_id=1x').status_code==400
    # Reject nonexistent and ambiguous wall times in venue timezone.
    app.config['RESTAURANT_TIMEZONE']='Europe/Berlin'
    for start in ('2026-03-29T02:30','2026-10-25T02:30'):
        assert reserve(admin,a,{**payload(tables[1]),'starts_at':start}).status_code==400


def test_capacity_when_transferring_seated_reservation():
    admin,a,room,tables=setup_hall()
    assert post(admin,a,f'/api/pos/tables/{tables[1]}',dict(room_id=room,label='Стол 2',seats=2,x=2,y=1,active=True)).status_code==200
    ident=reserve(admin,a,payload(tables[0])).json['reservation_id']
    visit=mutate(admin,a,ident,'seat').json['visit_id']
    assert post(admin,a,f'/api/pos/tables/{tables[0]}',dict(room_id=room,label='Стол 1',seats=2,x=1,y=1,active=True)).status_code==409
    assert post(admin,a,f'/api/pos/visits/{visit}/transfer',dict(expected_table_id=tables[0],target_table_id=tables[1],reason='Synthetic'),**{'Idempotency-Key':str(uuid.uuid4())}).status_code==409


@pytest.mark.skipif(uri=='sqlite://',reason='Concurrent locking requires independent PostgreSQL connections')
def test_concurrent_book_and_seat():
    admin,a,room,tables=setup_hall();w1,t1=login('waiter');w2,t2=login('cashier')
    data=payload(tables[0]);barrier=Barrier(2)
    def race(c,t):barrier.wait(timeout=8);return reserve(c,t,data)
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(race,w1,t1);two=pool.submit(race,w2,t2);responses=[one.result(timeout=15),two.result(timeout=15)]
    assert sorted(x.status_code for x in responses)==[201,409]
    ident=next(x.json['reservation_id'] for x in responses if x.status_code==201)
    barrier=Barrier(2)
    def seat(c,t):barrier.wait(timeout=8);return mutate(c,t,ident,'seat')
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(seat,w1,t1);two=pool.submit(seat,w2,t2);results=[one.result(timeout=15),two.result(timeout=15)]
    assert all(x.status_code==200 for x in results) and results[0].json['visit_id']==results[1].json['visit_id']
    with app.app_context():assert DiningVisit.query.count()==1 and ReservationEvent.query.filter_by(action='seated').count()==1
    # Ordinary walk-in versus an immediate booking on the second table: only
    # one obtains the table under the common row lock, irrespective of order.
    barrier=Barrier(2)
    def walkin():barrier.wait(timeout=8);return post(w1,t1,f'/api/pos/tables/{tables[1]}/open')
    def new_booking():barrier.wait(timeout=8);return reserve(w2,t2,payload(tables[1]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        one=pool.submit(walkin);two=pool.submit(new_booking);competing=[one.result(timeout=15),two.result(timeout=15)]
    assert sorted(x.status_code for x in competing)==[201,409]


def test_additive_migration_preserves_existing_visit():
    with app.app_context():
        db.drop_all();db.session.execute(text('DROP TABLE IF EXISTS alembic_version'));db.session.commit()
        upgrade(directory=str(ROOT/'migrations'),revision='20261227_security')
        db.session.execute(text("INSERT INTO staff_users(id,username,password_hash,role,is_active,session_version) VALUES(500,'legacy-staff','unused','admin',true,1)"))
        db.session.execute(text("INSERT INTO dining_rooms(id,name,name_key) VALUES(500,'Legacy hall','legacy hall')"))
        db.session.execute(text("INSERT INTO dining_tables(id,room_id,label,label_key,seats,x,y,active,revision) VALUES(500,500,'Table','table',4,1,1,true,0)"))
        db.session.execute(text("INSERT INTO dining_visits(id,table_id,table_label,room_name,opened_by_id,opened_at,revision) VALUES(500,500,'Table','Legacy hall',500,CURRENT_TIMESTAMP,0)"));db.session.commit()
        upgrade(directory=str(ROOT/'migrations'));upgrade(directory=str(ROOT/'migrations'))
        assert db.session.get(DiningVisit,500).room_name=='Legacy hall'
        assert TableReservation.query.count()==ReservationEvent.query.count()==0


def lookup(client,start=AT,end=None,party=3,**params):
    with app.app_context():
        query=dict(starts_at=local_input(start),ends_at=local_input(end or start+timedelta(hours=1)),party_size=party,**params)
    return client.get(BASE+'/availability',query_string=query)


def test_availability_permissions_capacity_conflicts_and_nonmutation():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter');kitchen,k=login('kitchen')
    guest=app.test_client()
    assert lookup(guest).status_code==401 and lookup(kitchen).status_code==403
    assert post(admin,a,f'/api/pos/tables/{tables[1]}',dict(room_id=room,label='Стол 2',seats=2,x=2,y=1,active=True)).status_code==200
    ident=reserve(waiter,w,payload(tables[0],AT,AT+timedelta(hours=1))).json['reservation_id']
    with app.app_context():
        before=[(t.id,t.revision) for t in DiningTable.query.order_by(DiningTable.id)]
    result=lookup(waiter)
    assert result.status_code==200 and result.headers['Cache-Control']=='no-store'
    assert result.json['available_count']==0 and len(result.json['tables'])==1
    assert result.json['tables'][0]['state']=='reserved'
    assert not result.json['tables'][0]['selectable']
    assert all(value not in result.text for value in ('Synthetic guest','Synthetic note','000-00-00','guest_name','visit_id'))
    adjacent=lookup(waiter,AT+timedelta(hours=1))
    assert adjacent.json['tables'][0]['state']=='available'
    own=lookup(waiter,reservation_id=ident,revision=0)
    assert own.json['tables'][0]['state']=='available'
    assert lookup(waiter,reservation_id=ident,revision=1).status_code==409
    assert lookup(waiter,reservation_id=ident).status_code==400
    assert lookup(waiter,reservation_id=2147483647,revision=0).status_code==404
    assert lookup(waiter,party=31).status_code==400
    assert lookup(waiter,party='3.0').status_code==400
    assert lookup(waiter,AT-timedelta(hours=1)).status_code==400
    assert lookup(waiter,end=AT+timedelta(minutes=5)).status_code==400
    assert lookup(waiter,AT+timedelta(days=181)).status_code==400
    assert lookup(waiter,party=5).json['tables']==[]
    with app.app_context():
        assert before==[(t.id,t.revision) for t in DiningTable.query.order_by(DiningTable.id)]
        assert TableReservation.query.count()==ReservationEvent.query.count()==1
        assert DiningVisit.query.count()==0
    assert mutate(waiter,w,ident,'cancelled').status_code==200
    assert lookup(waiter,reservation_id=ident,revision=1).status_code==409
    assert lookup(waiter).json['available_count']==1


def test_availability_future_occupancy_same_slot_and_write_recheck():
    admin,a,room,tables=setup_hall();waiter,w=login('waiter')
    # A reservation created before a walk-in enters its protected interval can
    # retain its own slot while staff correct its guest data. Moving it cannot
    # bypass the actual open bill.
    future=AT+timedelta(hours=1)
    ident=reserve(waiter,w,payload(tables[0],future,future+timedelta(hours=1))).json['reservation_id']
    v=open_table(waiter,w,tables[0])
    rows={r['id']:r for r in lookup(waiter).json['tables']}
    assert rows[tables[0]]['state']=='occupied' and rows[tables[1]]['state']=='available'
    rows={r['id']:r for r in lookup(waiter,future+timedelta(hours=1)).json['tables']}
    assert rows[tables[0]]['state']=='occupied_future' and rows[tables[0]]['selectable']
    with app.app_context():
        before=DiningVisit.query.count()
    assert lookup(waiter,future,party=3,reservation_id=ident,revision=0).json['available_count']==2
    # An availability result is never a reservation, and cannot override a
    # competing write between preview and selection/submit.
    candidate=lookup(waiter).json['tables'][0]
    assert candidate['id']==tables[1] and candidate['selectable']
    other=reserve(admin,a,payload(tables[1],AT,AT+timedelta(hours=1)))
    assert other.status_code==201
    assert reserve(waiter,w,payload(tables[1],AT,AT+timedelta(hours=1))).status_code==409
    with app.app_context():
        assert DiningVisit.query.count()==before and db.session.get(DiningVisit,v).closed_at is None
        assert TableReservation.query.count()==2


def test_availability_current_slot_and_seated_transfer(monkeypatch):
    admin,a,room,tables=setup_hall()
    future=AT+timedelta(hours=1);end=future+timedelta(hours=1)
    ident=reserve(admin,a,payload(tables[0],future,end)).json['reservation_id']
    visit=open_table(admin,a,tables[0])
    monkeypatch.setattr(reservations,'now_utc',lambda:future)
    data=lookup(admin,future,end,reservation_id=ident,revision=0).json
    row=next(x for x in data['tables'] if x['id']==tables[0])
    assert row['state']=='current_slot' and row['selectable']
    assert mutate(admin,a,ident,'edit',0,**payload(tables[0],future,end,note='Updated')).status_code==200
    assert mutate(admin,a,ident,'seat',1).status_code==409
    assert post(admin,a,f'/api/pos/visits/{visit}/close').status_code==200
    seated=mutate(admin,a,ident,'seat',1).json['visit_id']
    rows={r['id']:r for r in lookup(admin,future,end).json['tables']}
    assert rows[tables[0]]['state']=='reserved'
    moved=post(admin,a,f'/api/pos/visits/{seated}/transfer',dict(expected_table_id=tables[0],target_table_id=tables[1],reason='Synthetic'),**{'Idempotency-Key':str(uuid.uuid4())})
    assert moved.status_code==200,moved.json
    rows={r['id']:r for r in lookup(admin,future,end).json['tables']}
    assert rows[tables[0]]['state']=='available' and rows[tables[1]]['state']=='occupied'
