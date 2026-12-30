"""Actual staff browser through warehouse > production, synthetic DB only."""
import os,sys,tempfile
from pathlib import Path
from datetime import timedelta
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-production-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='production-browser-only',SESSION_COOKIE_SECURE='false',
        DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser
    from stock_models import StockWarehouse,StockProduct,StockBalance,StockDocument,StockMovement
    from cost_models import StockCostLayer
    from production_models import ProductionRun,ProductionCard
    from batch_policy import business_date
    password='synthetic-browser-password'
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        for role in ('admin','warehouse'):
            db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
        main=StockWarehouse(name='Main',name_key='main',active=True);prep=StockWarehouse(name='Prep',name_key='prep',active=True)
        flour=StockProduct(sku='FLOUR',sku_key='flour',name='Flour',base_unit='kg',minimum_base=0,active=True)
        dough=StockProduct(sku='DOUGH',sku_key='dough',name='Dough',base_unit='kg',minimum_base=0,active=True)
        db.session.add_all([main,prep,flour,dough]);db.session.flush()
        db.session.add(StockBalance(warehouse_id=main.id,product_id=flour.id,quantity_base=6000,revision=1))
        db.session.add(StockCostLayer(warehouse_id=main.id,product_id=flour.id,origin='opening',
            original_quantity_base=6000,remaining_quantity_base=6000,original_cost_kopecks=200,remaining_cost_kopecks=200))
        db.session.commit()
        flour_id,dough_id,main_id,prep_id=flour.id,dough.id,main.id,prep.id
        expires=(business_date()+timedelta(days=2)).isoformat()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
            errors=[]
            def staff(role,width):
                ctx=browser.new_context(viewport={'width':width,'height':844})
                ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.on('dialog',lambda dialog:dialog.accept())
                page.goto(base+'/admin/login');page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                page.locator('button[type=submit]').click();page.wait_for_load_state('load');page.goto(base+'/stock')
                page.get_by_role('link',name='Производство').click()
                expect(page.locator('#productSelect option').filter(has_text='Dough')).to_have_count(1)
                return page
            admin=staff('admin',int(os.getenv('PRODUCTION_VIEWPORT_WIDTH','390')))
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            admin.locator('#productSelect').select_option(str(dough_id))
            expect(admin.locator('#newCard')).to_be_enabled()
            admin.locator('#newCard').click()
            admin.locator('#standardOutput').fill('1.5')
            admin.locator('#cardIngredients select').select_option(str(flour_id))
            admin.locator('#cardIngredients input').fill('2')
            admin.locator('#instructions').fill('Mix and rest')
            admin.locator('#cardReason').fill('Synthetic production recipe')
            def block_storage(page):
                page.evaluate("""() => {window.originalSetItem=Storage.prototype.setItem;Storage.prototype.setItem=function(k,v){if(k.startsWith('restopark-production-pending-v1-'))throw new DOMException('Synthetic quota','QuotaExceededError');return window.originalSetItem.call(this,k,v);};}""")
            def restore_storage(page):
                page.evaluate('() => {Storage.prototype.setItem=window.originalSetItem;}')
            def lost_response(route):
                response=route.fetch();assert response.status==200
                route.abort()
            block_storage(admin)
            admin.route('**/api/production/cards',lost_response,times=1)
            admin.get_by_role('button',name='Утвердить версию').click()
            expect(admin.locator('#error')).not_to_be_empty()
            with app.app_context():assert ProductionCard.query.count()==0,'POST published a recipe despite missing recoverable key'
            expect(admin.locator('#error')).to_contain_text('Запрос не отправлен')
            expect(admin.locator('#pending')).to_contain_text('Ключ повтора не сохранён')
            restore_storage(admin);admin.get_by_role('button',name='Повторить запрос').click();expect(admin.locator('#error')).to_contain_text('Нет связи')
            with app.app_context():assert ProductionCard.query.count()==1
            admin.reload();expect(admin.locator('#pending')).to_be_visible()
            admin.get_by_role('button',name='Повторить запрос').click();expect(admin.locator('#message')).to_contain_text('повтор не создал дубль')
            expect(admin.locator('#productSelect')).to_have_value(str(dough_id))
            expect(admin.locator('#versions')).to_contain_text('Версия 1 · Действует')
            expect(admin.locator('#runForm')).to_be_visible()
            # Exact baseline defect: switching to Flour on a failed card GET
            # left Dough actionable and could post its real stock movement.
            card_posts=[];admin.on('request',lambda r:card_posts.append(r.url) if r.method=='POST' and '/api/production/cards' in r.url else None)
            admin.evaluate("()=>{window.detachedDoughCard=document.querySelector('#versions button');window.detachedRetire=document.querySelector('#retireCard')}")
            target='**/api/production/cards?product_id='+str(flour_id)
            admin.route(target,lambda route:route.fulfill(status=503,json={'error':'card list unavailable'}),times=1)
            admin.locator('#productSelect').select_option(str(flour_id));expect(admin.locator('#error')).to_contain_text('card list unavailable')
            expect(admin.locator('#versions button')).to_have_count(0);expect(admin.locator('#cardDetail')).not_to_contain_text('Dough');expect(admin.locator('#runForm')).to_be_hidden();expect(admin.locator('#newCard')).to_be_disabled()
            admin.evaluate("()=>{window.detachedDoughCard.click();window.detachedRetire.click();document.querySelector('#runForm').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))}")
            assert not card_posts
            def wrong_product(route):
                actual=route.fetch(url=base+'/api/production/cards?product_id='+str(dough_id));assert actual.status==200
                route.fulfill(response=actual)
            admin.route(target,wrong_product,times=1);admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('не соответствует выбранному товару')
            expect(admin.locator('#versions button')).to_have_count(0);expect(admin.locator('#runForm')).to_be_hidden();expect(admin.locator('#newCard')).to_be_disabled()
            admin.locator('#refresh').click();expect(admin.locator('#versions')).to_contain_text('нет техкарты');expect(admin.locator('#newCard')).to_be_enabled();admin.locator('#newCard').click()
            expect(admin.locator('#standardOutput')).to_have_value('');expect(admin.locator('#cardIngredients select')).to_have_value('');admin.locator('#instructions').fill('Unsaved Flour draft')
            admin.route('**/api/production/catalog',lambda route:route.fulfill(status=503,json={'error':'catalog unavailable'}),times=1)
            admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('catalog unavailable');expect(admin.locator('#cardForm')).to_be_visible();expect(admin.locator('#instructions')).to_have_value('Unsaved Flour draft');expect(admin.locator('#cardForm button[type=submit]')).to_be_disabled()
            admin.locator('#refresh').click();expect(admin.locator('#instructions')).to_have_value('Unsaved Flour draft');expect(admin.locator('#cardForm button[type=submit]')).to_be_enabled();admin.locator('#cancelCard').click()
            admin.locator('#productSelect').select_option(str(dough_id));expect(admin.locator('#runCard')).to_contain_text('Dough');expect(admin.locator('#runForm')).to_be_visible()
            with app.app_context():assert ProductionCard.query.count()==1 and ProductionRun.query.count()==StockMovement.query.count()==0 and db.session.get(StockBalance,(main_id,flour_id)).quantity_base==6000
            assert not card_posts
            admin.locator('#source').select_option(str(main_id));admin.locator('#destination').select_option(str(prep_id))
            admin.locator('#useNorms').click()
            expect(admin.locator('#actualOutput')).to_have_value('1.5')
            admin.locator('#actualOutput').fill('1.4')
            admin.locator('#expiry').fill(expires);admin.locator('#runReason').fill('Actual weighed yield')
            # Refresh failure for the same product keeps actual values, but
            # hides/blocks posting until the exact published card is confirmed.
            dough_cards='**/api/production/cards?product_id='+str(dough_id)
            admin.route(dough_cards,lambda route:route.fulfill(status=503,json={'error':'same card unavailable'}),times=1);admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('same card unavailable');expect(admin.locator('#runForm')).to_be_hidden();expect(admin.locator('#newCard')).to_be_disabled();expect(admin.locator('#actualOutput')).to_have_value('1.4')
            admin.evaluate("()=>document.querySelector('#runForm').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))");assert not card_posts
            def wrong_active(route):
                actual=route.fetch();assert actual.status==200;data=actual.json();data['cards'][0]['status']='retired';route.fulfill(status=200,json=data)
            admin.route(dough_cards,wrong_active,times=1);admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('действующая карта изменились');expect(admin.locator('#runForm')).to_be_hidden();expect(admin.locator('#newCard')).to_be_disabled()
            def wrong_immutable_norm(route):
                actual=route.fetch();assert actual.status==200;data=actual.json();data['cards'][0]['ingredients'][0]['quantity']='99';route.fulfill(status=200,json=data)
            admin.route(dough_cards,wrong_immutable_norm,times=1);admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('Состав прежней версии не подтверждён');expect(admin.locator('#runForm')).to_be_hidden();expect(admin.locator('#newCard')).to_be_disabled();expect(admin.locator('#actualIngredients input')).to_have_value('2')
            admin.locator('#refresh').click();expect(admin.locator('#runForm')).to_be_visible();expect(admin.locator('#actualOutput')).to_have_value('1.4');expect(admin.locator('#expiry')).to_have_value(expires);expect(admin.locator('#runReason')).to_have_value('Actual weighed yield');expect(admin.locator('#actualIngredients input')).to_have_value('2');expect(admin.locator('#source')).to_have_value(str(main_id));expect(admin.locator('#destination')).to_have_value(str(prep_id));assert not card_posts
            # Enough input remains for a duplicate run; a lost key could
            # cause a second batch, not merely an expected stock conflict.
            def wrong_card_reply(route):
                response=route.fetch();assert response.status==200
                data=response.json();data['card_id']+=1000
                route.fulfill(status=200,json=data)
            block_storage(admin)
            admin.route('**/api/production/cards/*/post',wrong_card_reply,times=1)
            admin.get_by_role('button',name='Провести выпуск').click()
            expect(admin.locator('#error')).not_to_be_empty()
            with app.app_context():
                assert ProductionRun.query.count()==0,'POST consumed raw material despite missing recoverable key'
                assert db.session.get(StockBalance,(main_id,flour_id)).quantity_base==6000
            expect(admin.locator('#error')).to_contain_text('Запрос не отправлен')
            restore_storage(admin);admin.get_by_role('button',name='Повторить запрос').click()
            expect(admin.locator('#error')).to_contain_text('Ответ операции не подтверждён')
            with app.app_context():
                assert ProductionRun.query.count()==1
                assert db.session.get(StockBalance,(main_id,flour_id)).quantity_base==4000
            expect(admin.locator('#pending')).to_be_visible();admin.reload()
            admin.route('**/api/production/cards/*/post',lambda route:route.fulfill(status=409,content_type='text/html',body='<html>proxy conflict</html>'),times=1)
            admin.get_by_role('button',name='Повторить запрос').click()
            expect(admin.locator('#error')).to_contain_text('409');expect(admin.locator('#pending')).to_be_visible()
            admin.get_by_role('button',name='Повторить запрос').click()
            expect(admin.locator('#message')).to_contain_text('повтор не создал дубль')
            expect(admin.locator('#productSelect')).to_have_value(str(dough_id))
            expect(admin.locator('#runDetail')).to_contain_text('факт 1.4')
            expect(admin.locator('#runDetail')).to_contain_text('0,66')
            # A real concurrent publication changes the active immutable card.
            # The first manager's same-product draft stays intact but may not
            # silently adopt the second manager's new expected_published_id.
            admin.locator('#newCard').click();admin.locator('#instructions').fill('Unsaved old Dough draft');admin.locator('#cardReason').fill('Unsaved reason');post_count=len(card_posts)
            other=staff('admin',390);other.locator('#productSelect').select_option(str(dough_id));expect(other.locator('#runForm')).to_be_visible();other.locator('#newCard').click();other.locator('#cardReason').fill('Concurrent publication');other.get_by_role('button',name='Утвердить версию').click();expect(other.locator('#versions')).to_contain_text('Версия 2 · Действует');other.close()
            admin.locator('#refresh').click();expect(admin.locator('#error')).to_contain_text('Действующая версия изменилась');expect(admin.locator('#cardForm')).to_be_visible();expect(admin.locator('#instructions')).to_have_value('Unsaved old Dough draft');expect(admin.locator('#cardForm button[type=submit]')).to_be_disabled();expect(admin.locator('#runForm')).to_be_hidden()
            admin.evaluate("()=>document.querySelector('#cardForm').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))");assert len(card_posts)==post_count
            with app.app_context():assert ProductionCard.query.count()==2 and ProductionRun.query.count()==1
            admin.locator('#cancelCard').click();admin.locator('#versions button').filter(has_text='Версия 2').click();expect(admin.locator('#runCard')).to_contain_text('версия 2');expect(admin.locator('#actualOutput')).to_have_value('')
            assert admin.evaluate('document.documentElement.scrollWidth <= innerWidth')
            with app.app_context():run_id=ProductionRun.query.one().id;document_id=ProductionRun.query.one().document_id
            route_detail='**/api/production/runs/'+str(run_id)
            admin.route(route_detail,lambda route:route.fulfill(status=503,json={'error':'run detail unavailable'}),times=1);admin.get_by_role('button',name='Подробнее').click();expect(admin.locator('#error')).to_contain_text('run detail unavailable');expect(admin.locator('#runDetail a')).to_have_count(0)
            def wrong_document(route):
                actual=route.fetch();assert actual.status==200;data=actual.json();data['run']['document_id']+=1000;route.fulfill(status=200,json=data)
            admin.route(route_detail,wrong_document,times=1);admin.get_by_role('button',name='Подробнее').click();expect(admin.locator('#error')).to_contain_text('не соответствует выбранному выпуску');expect(admin.locator('#runDetail a')).to_have_count(0)
            admin.get_by_role('button',name='Подробнее').click();expect(admin.locator('#runDetail a')).to_have_attribute('href','/stock?document_id='+str(document_id));admin.locator('#runDetail a').click()
            expect(admin.locator('#documentDetail')).to_contain_text('Выпуск полуфабриката')
            expect(admin.locator('#documentTitle')).to_contain_text('Производство')
            admin.get_by_role('button',name='Партии и сроки').click()
            expect(admin.locator('#batchRows')).to_contain_text('Dough')
            row=admin.locator('#batchRows tr').filter(has_text='Dough');row.get_by_role('button',name='Проследить').click()
            expect(admin.locator('#batchTrace').get_by_role('button',name='Выпуск',exact=False)).to_be_visible()
            warehouse=staff('warehouse',320)
            expect(warehouse.locator('#runs')).to_contain_text('Dough')
            warehouse.locator('#productSelect').select_option(str(dough_id))
            expect(warehouse.locator('#versions')).to_contain_text('Действует')
            expect(warehouse.locator('#runForm')).to_have_count(0)
            expect(warehouse.locator('#newCard')).to_have_count(0)
            assert warehouse.evaluate('document.documentElement.scrollWidth <= innerWidth')
            with app.app_context():
                assert ProductionRun.query.count()==1 and StockDocument.query.filter_by(origin='production').count()==1 and StockMovement.query.filter_by(document_id=document_id).count()==2
                assert db.session.get(StockBalance,(main_id,flour_id)).quantity_base==4000
                assert db.session.get(StockBalance,(prep_id,dough_id)).quantity_base==1400
            assert not errors,errors
            browser.close()
            print('PASS: production browser quota blocks publication and actual batch, lost publication and wrong card acknowledgement exact replay, HTML 409 retains pending, product/card context restored, failed/wrong product reads and exact published context, same-card fact draft recovery, exact run-to-stock link, cost/lot trace, warehouse read-only.')
    finally:
        server.shutdown();thread.join()
