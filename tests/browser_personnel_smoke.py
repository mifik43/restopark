"""Real mobile schedule and attendance, retry after lost response and audit."""
import os,sys,tempfile
from pathlib import Path
from datetime import datetime
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-personnel-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='personnel-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    import personnel
    from models import db,StaffUser
    from personnel_models import PersonnelShift,PersonnelOperation
    app.config['RESTAURANT_TIMEZONE']='Europe/Moscow'
    clock=[datetime(2026,12,27,6,0)]
    personnel.now_utc=lambda:clock[0]
    password='synthetic-browser-only'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        manager=StaffUser(username='manager',role='manager',password_hash=generate_password_hash(password))
        waiter=StaffUser(username='waiter',role='waiter',password_hash=generate_password_hash(password))
        kitchen=StaffUser(username='kitchen',role='kitchen',password_hash=generate_password_hash(password))
        db.session.add_all([manager,waiter,kitchen]);db.session.commit()
        waiter_id=waiter.id;kitchen_id=kitchen.id
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
            errors=[]
            def staff(role,width):
                ctx=browser.new_context(viewport={'width':width,'height':844},accept_downloads=True)
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');page.goto(base+'/personnel')
                return page
            manager=staff('manager',int(os.getenv('PERSONNEL_VIEWPORT_WIDTH','390')))
            form=manager.locator('form[data-action="/api/personnel/shifts"]')
            def create(employee):
                form.locator('[name=employee_id]').select_option(str(employee))
                form.locator('[name=reason]').fill('Тестовое расписание')
                manager.get_by_role('button',name='Назначить смену').click()
            def lost_response(route):
                r=route.fetch();assert r.status==200,r.text()
                route.abort()
            def stored(page):
                return page.evaluate("""() => sessionStorage.getItem('rp-personnel-pending-v1-'+document.body.dataset.staffId)""")
            manager.evaluate("""() => {
                window.originalSetItem=Storage.prototype.setItem;
                Storage.prototype.setItem=function(k,v){if(k.startsWith('rp-personnel-pending-v1-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};
            }""")
            manager.route('**/api/personnel/shifts',lost_response,times=1)
            create(waiter_id)
            expect(manager.locator('#operationStatus')).not_to_be_empty()
            with app.app_context():
                assert PersonnelShift.query.count()==0 and PersonnelOperation.query.count()==0, 'POST recorded a shift without a recoverable operation key'
            expect(manager.locator('#operationStatus')).to_contain_text('Запрос не отправлен')
            expect(manager.get_by_role('button',name='Назначить смену')).to_be_disabled()
            assert stored(manager) is None
            manager.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            manager.get_by_role('button',name='Повторить неподтверждённую операцию').click()
            expect(manager.locator('#operationStatus')).to_contain_text('Нет ответа сервера')
            pending=stored(manager);assert pending
            with app.app_context():
                assert PersonnelShift.query.count()==1 and PersonnelOperation.query.count()==1
            manager.add_init_script("""(() => {
                if(window.name!=='block-personnel-storage')return;
                window.originalGetItem=Storage.prototype.getItem;
                Storage.prototype.getItem=function(k){if(k.startsWith('rp-personnel-pending-v1-'))throw new DOMException('Synthetic read failure','SecurityError');return window.originalGetItem.call(this,k);};
            })()""")
            manager.evaluate("() => {window.name='block-personnel-storage';}")
            manager.reload()
            expect(manager.locator('#operationStatus')).to_contain_text('Не удалось проверить сохранённую операцию')
            expect(manager.get_by_role('button',name='Назначить смену')).to_be_disabled()
            expect(manager.get_by_role('button',name='Проверить сохранённую операцию')).to_be_visible()
            manager.evaluate("() => {Storage.prototype.getItem=window.originalGetItem;window.name='';}")
            assert stored(manager)==pending
            # Successful replay, but an unrelated operation acknowledgement must not erase the exact pending request.
            def wrong_receipt(route):
                r=route.fetch();assert r.status==200,r.text()
                data=r.json();data['request_key']='00000000-0000-4000-8000-000000000001'
                route.fulfill(status=200,json=data)
            manager.route('**/api/personnel/shifts',wrong_receipt,times=1)
            manager.get_by_role('button',name='Проверить сохранённую операцию').click()
            expect(manager.locator('#operationStatus')).to_contain_text('Ответ операции не подтверждён')
            expect(manager.get_by_role('button',name='Назначить смену')).to_be_disabled()
            assert stored(manager)==pending
            # Confirmation with failed storage removal keeps new mutations locked.
            manager.evaluate("""() => {
                window.originalRemoveItem=Storage.prototype.removeItem;
                Storage.prototype.removeItem=function(k){if(k.startsWith('rp-personnel-pending-v1-'))throw new DOMException('Synthetic removal failure','SecurityError');return window.originalRemoveItem.call(this,k);};
            }""")
            manager.get_by_role('button',name='Повторить неподтверждённую операцию').click()
            expect(manager.locator('#operationStatus')).to_contain_text('не удалось удалить сохранённый ключ')
            assert stored(manager)==pending
            expect(manager.get_by_role('button',name='Назначить смену')).to_be_disabled()
            manager.evaluate('() => {Storage.prototype.removeItem=window.originalRemoveItem;}')
            manager.get_by_role('button',name='Повторить неподтверждённую операцию').click()
            expect(manager.get_by_role('button',name='Назначить смену')).to_be_enabled()
            expect(manager.locator('.shift-card')).to_have_count(1)
            assert stored(manager) is None
            create(kitchen_id)
            expect(manager.locator('.shift-card')).to_have_count(2)
            assert manager.evaluate('document.documentElement.scrollWidth <= innerWidth')
            waiter=staff('waiter',int(os.getenv('PERSONNEL_WAITER_WIDTH','320')))
            expect(waiter.locator('.shift-card')).to_have_count(1)
            expect(waiter.locator('.shift-card')).to_contain_text('waiter')
            expect(waiter.get_by_role('heading',name='Назначить смену')).to_have_count(0)
            expect(waiter.get_by_role('heading',name='Отчёт руководителя')).to_have_count(0)
            assert waiter.evaluate('document.documentElement.scrollWidth <= innerWidth')
            waiter.route('**/api/personnel/shifts/*/clock_in',lost_response,times=1)
            waiter.get_by_role('button',name='Начать смену').click()
            expect(waiter.locator('#operationStatus')).to_contain_text('Нет ответа сервера')
            waiter.reload()
            expect(waiter.get_by_role('button',name='Повторить неподтверждённую операцию')).to_be_visible()
            waiter.get_by_role('button',name='Повторить неподтверждённую операцию').click()
            expect(waiter.get_by_role('button',name='Завершить смену')).to_be_enabled()
            clock[0]=datetime(2026,12,27,15,12)
            def wrong_revision(route):
                r=route.fetch();assert r.status==200,r.text()
                data=r.json();data['revision']+=1
                route.fulfill(status=200,json=data)
            waiter.route('**/api/personnel/shifts/*/clock_out',wrong_revision,times=1)
            waiter.get_by_role('button',name='Завершить смену').click()
            expect(waiter.locator('#operationStatus')).to_contain_text('Ответ операции не подтверждён')
            assert stored(waiter)
            expect(waiter.get_by_role('button',name='Завершить смену')).to_be_disabled()
            # Exact replay must not record a later time when connectivity returns.
            clock[0]=datetime(2026,12,27,15,30)
            waiter.get_by_role('button',name='Повторить неподтверждённую операцию').click()
            expect(waiter.locator('.shift-card')).to_contain_text('552 мин')
            waiter.locator('.audit summary').click()
            expect(waiter.locator('.audit-list')).to_contain_text('Начало смены')
            expect(waiter.locator('.audit-list')).to_contain_text('Окончание смены')
            manager.reload()
            expect(manager.get_by_role('row').filter(has_text='waiter')).to_contain_text('552')
            with manager.expect_download() as downloaded:manager.get_by_role('link',name='CSV').click()
            assert '552' in Path(downloaded.value.path()).read_text('utf-8-sig')
            with app.app_context():
                assert PersonnelShift.query.count()==2 and PersonnelOperation.query.count()==4
                s=PersonnelShift.query.filter_by(employee_id=waiter_id).one()
                assert s.end_source=='employee' and s.revision==2
            assert not errors,errors
            browser.close()
            print('PASS: real personnel schedule, quota guard, exact acknowledgement and durable same-key replay, isolated staff, clock-in lost-response retry, clock-out, audit and CSV.')
    finally:
        server.shutdown();thread.join()
