"""A reservation draft is independent of browsing the calendar (synthetic data)."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
with tempfile.TemporaryDirectory(prefix='rp-reservation-draft-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='reservation-draft-browser-test-only',
        SESSION_COOKIE_SECURE='false',ALLOW_UNASSIGNED_GUEST_ORDERS='false',PUBLIC_BASE_URL='',UPLOAD_FOLDER=tmp,
        ADMIN_USERNAME='',ADMIN_PASSWORD='',DISABLE_CAMERAS='1',PRINTER_TYPE='file',
        PRINTER_FILE_PATH=tmp+'/fixture-receipt.bin',PRINTER_USB_VENDOR='0',PRINTER_USB_PRODUCT='0',PRINTER_NETWORK_PORT='9100',
        RESTAURANT_TIMEZONE='Europe/Moscow')
    from app import app
    from models import db,DiningRoom,DiningTable,StaffUser
    from reservation_models import TableReservation,ReservationEvent
    from reservations import local_input
    pwd='synthetic-reservation-password'
    with app.app_context():
        db.create_all();room=DiningRoom(name='Main room',name_key='main room')
        db.session.add(room);db.session.flush()
        db.session.add_all([DiningTable(room_id=room.id,label=f'Table {i}',label_key=f'table {i}',seats=4,x=i,y=1,active=True) for i in (1,2)])
        db.session.add(StaffUser(username='waiter',role='waiter',password_hash=generate_password_hash(pwd)))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as p:
            kwargs={'headless':True,'args':['--no-sandbox']}
            if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
            browser=p.chromium.launch(**kwargs)
            for index,width in enumerate((320,390,1100)):
                ctx=browser.new_context(viewport={'width':width,'height':844})
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill('waiter');page.locator('[name=password]').fill(pwd)
                page.locator('button[type=submit]').click();page.get_by_role('link',name='Бронирования',exact=True).click()
                expect(page.locator('#tableId option')).to_have_count(3)
                day=page.locator('#day');start=page.locator('#startsAt');end=page.locator('#endsAt')
                def ready():
                    expect(page.locator('#refresh')).to_be_enabled()
                    expect(page.locator('#pageNumber')).to_have_text('Страница 1')
                    expect(page.locator('#error')).to_be_empty()
                ready()
                # A pristine form still follows the selected calendar day.
                page.locator('#nextDay').click();ready()
                selected=day.input_value()
                assert start.input_value().startswith(selected+'T')
                before=(start.input_value(),end.input_value())
                # Choosing a table via lookup writes its value without a native
                # change event. That user choice also creates a meaningful draft.
                page.locator('#findTables').click();expect(page.locator('.availability-row[data-available=true]')).to_have_count(2)
                page.locator('.availability-row').filter(has_text='Table 2').get_by_role('button',name='Выбрать').click()
                expect(page.locator('#tableId')).to_have_value('2')
                page.locator('#nextDay').click();ready()
                print(f'{width}px table-only draft {before[0]} -> {start.input_value()} after calendar move',flush=True)
                expect(start).to_have_value(before[0]);expect(end).to_have_value(before[1])
                expect(page.locator('#tableId')).to_have_value('2')
                # An intentionally cleared time is still part of the draft;
                # a successful calendar read must not silently refill it.
                start.fill('');page.locator('#refresh').click();ready();expect(start).to_have_value('')
                # Now enter a different time and all ordinary reservation fields.
                draft_day=(datetime.now(ZoneInfo('Europe/Moscow'))+timedelta(days=7+index*3)).date().isoformat()
                wanted_start=draft_day+'T17:15';wanted_end=draft_day+'T19:45'
                start.fill(wanted_start);end.fill(wanted_end)
                page.locator('#partySize').fill('3')
                guest=f'Synthetic Draft {width}'
                page.locator('#guestName').fill(guest);page.locator('#note').fill('Fixture window table')
                page.locator('#findTables').click();expect(page.locator('.availability-row[data-available=true]')).to_have_count(2)
                page.locator('#prevDay').click();ready()
                page.locator('#today').click();ready()
                page.locator('#refresh').click();ready()
                # Even a direct calendar date edit must not retime the draft.
                new_day=(datetime.now(ZoneInfo('Europe/Moscow'))+timedelta(days=1)).date().isoformat()
                day.fill(new_day);ready()
                if width==390:
                    # A failed calendar read invalidates only the calendar,
                    # never the unrelated in-progress form.
                    page.route('**/api/pos/reservations?*',lambda route:route.fulfill(status=503,json={'error':'temporary calendar read failure'}),times=1)
                    page.locator('#refresh').click()
                    expect(page.locator('#error')).to_contain_text('temporary calendar read failure')
                    expect(start).to_have_value(wanted_start);expect(end).to_have_value(wanted_end)
                    page.locator('#refresh').click();ready()
                expect(start).to_have_value(wanted_start);expect(end).to_have_value(wanted_end)
                expect(page.locator('#guestName')).to_have_value(guest);expect(page.locator('#note')).to_have_value('Fixture window table')
                expect(page.locator('#tableId')).to_have_value('2');expect(page.locator('#partySize')).to_have_value('3')
                expect(page.locator('#draftContext')).to_contain_text(draft_day)
                # Clearing the native day control is an ordinary transient
                # state. No stale list, JavaScript date error or draft retime.
                day.fill('');expect(page.locator('#reservations')).to_contain_text('Выберите дату расписания')
                expect(page.locator('#prevDay')).to_be_disabled();expect(page.locator('#nextDay')).to_be_disabled()
                expect(start).to_have_value(wanted_start);expect(end).to_have_value(wanted_end)
                page.locator('#today').click();ready()
                expect(start).to_have_value(wanted_start);expect(end).to_have_value(wanted_end)
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
                with app.app_context(): assert TableReservation.query.count()==index and ReservationEvent.query.count()==index
                with page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/pos/reservations')) as result:
                    page.locator('#submitBooking').click()
                assert result.value.status==201,result.value.json()
                sent=result.value.request.post_data_json
                assert sent['starts_at']==wanted_start and sent['ends_at']==wanted_end and sent['table_id']==2
                expect(day).to_have_value(draft_day);expect(page.locator('.booking')).to_contain_text(guest)
                with app.app_context():
                    saved=TableReservation.query.filter_by(guest_name=guest).one()
                    assert local_input(saved.starts_at)==wanted_start and local_input(saved.ends_at)==wanted_end
                    assert TableReservation.query.count()==index+1 and ReservationEvent.query.count()==index+1
                # After saving, the new clean form follows navigation again.
                page.locator('#nextDay').click();ready()
                assert start.input_value().startswith(day.input_value()+'T')
                expect(page.locator('#draftContext')).to_be_hidden()
                if width==320:
                    # Explicit reset is the intentional way to discard a draft.
                    page.locator('#tableId').select_option('1');page.locator('#guestName').fill('Discarded fixture')
                    old_start=start.input_value();page.locator('#nextDay').click();ready();expect(start).to_have_value(old_start)
                    page.locator('#resetForm').click();expect(page.locator('#guestName')).to_have_value('')
                    assert start.input_value().startswith(day.input_value()+'T')
                    expect(page.locator('#draftContext')).to_be_hidden()
                assert not errors,errors
                ctx.close()
            browser.close()
    finally:
        server.shutdown();thread.join(timeout=3)
print('PASS: calendar navigation preserves selected table and entered draft; exact submitted reservation dates on 320/390/1100px.')
