"""Prepublication checks on synthetic isolated databases only."""
from test_foundation import app, database, login, token, TEST_PASSWORD, staff_post, create  # noqa:F401
import io
import re
import uuid
from datetime import timedelta
from pathlib import Path
from flask import Flask
from PIL import Image
from models import db, StaffUser, Order, GameSession, MenuItem
from security_models import StaffSession, PublicRateLimit
from security import token_digest, production_errors, configure_production
from staff import utc_now
from test_pos import setup_hall, open_table, issue, join, guest_order, staff_order


def test_copied_session_revoked_on_logout_without_invalidating_other_device():
    admin,t=login('admin')
    name=app.config['SESSION_COOKIE_NAME']
    replay=app.test_client()
    replay.set_cookie(name,admin.get_cookie(name).value)
    another,_=login('admin')
    assert replay.get('/admin').status_code==200
    assert admin.post('/admin/logout',data={'csrf_token':t}).status_code==302
    assert replay.get('/admin').status_code==302
    assert another.get('/admin').status_code==200
    # Cookies from releases before the session registry are intentionally invalid.
    legacy=app.test_client()
    with app.app_context():uid=StaffUser.query.filter_by(role='admin').one().id
    with legacy.session_transaction() as s:s.update(staff_id=uid,staff_version=1)
    assert legacy.get('/admin').status_code==302
    with another.session_transaction() as s:digest=token_digest(s['staff_token'])
    with app.app_context():
        row=db.session.get(StaffSession,digest)
        row.created_at=utc_now()-timedelta(days=1);row.expires_at=utc_now()-timedelta(seconds=1);db.session.commit()
    assert another.get('/admin').status_code==302


def test_explicit_foreign_origin_and_csrf_blocked_even_for_valid_cookie():
    guest=app.test_client();g=token(guest)
    args=dict(json={'cart':[{'id':1,'quantity':1}]},headers={'X-CSRFToken':g,'Idempotency-Key':str(uuid.uuid4()),'Origin':'https://other.invalid'})
    assert guest.post('/api/order/create',**args).status_code==403
    args['headers']['Origin']='http://localhost'
    args['headers']['Sec-Fetch-Site']='same-site'
    assert guest.post('/api/order/create',**args).status_code==403
    args['headers']['Sec-Fetch-Site']='same-origin'
    assert guest.post('/api/order/create',**args).status_code==200
    with app.app_context():assert Order.query.count()==1
    assert guest.post('/api/order/create',json={'cart':[{'id':1,'quantity':1}]}).status_code==400


def test_public_game_telemetry_needs_cookie_and_is_bounded(monkeypatch):
    # Stable limiter bucket so this regression never depends on wall clock.
    monkeypatch.setattr('security.time.time',lambda:1800000000)
    guest=app.test_client()
    assert guest.post('/api/game/start',json={'game':'snake'}).status_code==403
    guest.get('/games')
    assert guest.post('/api/game/start',json={'game':'snake'},headers={'Origin':'https://other.invalid'}).status_code==403
    for _ in range(30):assert guest.post('/api/game/start',json={'game':'snake'}).status_code==200
    refused=guest.post('/api/game/start',json={'game':'snake'})
    assert refused.status_code==429 and 'Retry-After' in refused.headers
    with app.app_context():
        assert GameSession.query.count()==30 and PublicRateLimit.query.count()==4
        assert max(x.attempts for x in PublicRateLimit.query)<=31


def test_guest_table_portion_limits_do_not_block_staff_or_safe_replay():
    admin,t,_,tables=setup_hall();visit=open_table(admin,t,tables[0])
    qr=issue(admin,t,visit);guest=app.test_client();g=join(guest,qr)
    assert guest_order(guest,g,visit,cart=[{'id':1,'quantity':61}]).status_code==400
    key=str(uuid.uuid4());r=guest_order(guest,g,visit,cart=[{'id':1,'quantity':60}],key=key)
    assert r.status_code==200,r.json
    assert guest_order(guest,g,visit,cart=[{'id':1,'quantity':60}]).status_code==200
    assert guest_order(guest,g,visit,cart=[{'id':1,'quantity':1}]).status_code==429
    assert guest_order(guest,g,visit,cart=[{'id':1,'quantity':60}],key=key).json['replayed']
    assert staff_order(admin,t,visit,cart=[{'id':1,'quantity':61}]).status_code==200


def test_camera_private_opt_in_safe_origins_and_nonce_headers(monkeypatch):
    import app as module
    monkeypatch.setitem(app.config,'ENABLE_CAMERA_VIEW',True)
    monkeypatch.setattr(module,'CAMERAS',[
        {'id':1,'name':'Synthetic camera','url':'https://camera.invalid/view'},
        {'id':2,'name':'Unsafe','url':'javascript:alert(1)'},
        {'id':3,'name':'Unsafe auth','url':'https://name:password@camera.invalid/'}])
    guest=app.test_client();assert '/cameras' not in guest.get('/').get_data(as_text=True)
    assert guest.get('/cameras').status_code==302 and guest.get('/camera/1').status_code==302
    waiter,_=login('waiter');assert waiter.get('/camera/1').status_code==403
    admin,_=login('admin');r=admin.get('/camera/1')
    assert r.status_code==200 and r.headers['Cache-Control']=='no-store'
    assert 'frame-src https://camera.invalid' in r.headers['Content-Security-Policy']
    assert 'referrerpolicy="no-referrer"' in r.get_data(as_text=True)
    assert admin.get('/camera/2').status_code==404 and admin.get('/camera/3').status_code==404
    monkeypatch.setitem(app.config,'ENABLE_CAMERA_VIEW',False)
    assert admin.get('/cameras').status_code==404
    a=guest.get('/menu');b=guest.get('/menu')
    def nonce(r):
        policy=r.headers['Content-Security-Policy']
        assert "script-src-attr 'none'" in policy and 'frame-ancestors' in policy
        assert "script-src 'self' 'nonce-" in policy and "script-src 'self' 'unsafe-inline'" not in policy
        n=re.search(r"'nonce-([A-Za-z0-9_-]+)'",policy).group(1)
        assert f'nonce="{n}"' in r.get_data(as_text=True)
        return n
    assert nonce(a)!=nonce(b) and a.headers['X-Frame-Options']=='DENY'
    assert '/static/vendor/fontawesome/' in a.get_data(as_text=True)
    assert 'https://cdnjs' not in a.get_data(as_text=True)


def test_upload_allowlist_storage_url_and_inactive_image_path():
    admin,t=login('admin')
    data=dict(name='Upload test',price='12',category_id='1',is_available='on',csrf_token=t)
    img=io.BytesIO();Image.new('RGB',(16,16),'red').save(img,'PNG');img.seek(0)
    assert admin.post('/admin/items/add',data={**data,'image':(img,'sample.png')}).status_code==302
    with app.app_context():
        path=MenuItem.query.filter_by(name='Upload test').one().image_path
        assert re.fullmatch(r'/static/uploads/[0-9a-f]{32}\.jpg',path)
    url='/media/menu/'+Path(path).name
    guest=app.test_client();page=guest.get('/menu').get_data(as_text=True)
    assert f'src="{url}"' in page and '/static//static/uploads/' not in page
    image=guest.get(url);assert image.status_code==200 and image.content_type=='image/jpeg'
    tiff=io.BytesIO();Image.new('RGB',(16,16)).save(tiff,'TIFF');tiff.seek(0)
    assert admin.post('/admin/items/add',data={**data,'name':'Bad TIFF','image':(tiff,'image.tif')}).status_code==400
    assert guest.get('/media/menu/secret.txt').status_code==404
    with app.app_context():
        assert MenuItem.query.filter_by(name='Bad TIFF').count()==0
        from app import menu_image_url
        assert menu_image_url('https://other.invalid/image.jpg') is None
        assert menu_image_url('../secret.jpg') is None
        assert menu_image_url('images/active.svg') is None


def test_production_validation_and_exact_host_guard():
    other=Flask(__name__)
    other.config.update(PRODUCTION_MODE=True,EXPLICIT_SECRET_KEY=True,SECRET_KEY='REPLACE_WITH_RANDOM_SECRET_64_HEX',
        SQLALCHEMY_DATABASE_URI='sqlite://',SESSION_COOKIE_SECURE=False,ALLOW_UNASSIGNED_GUEST_ORDERS=True,
        PUBLIC_BASE_URL='http://attacker.invalid/path',TRUST_REVERSE_PROXY=False)
    assert len(production_errors(other))>=5
    with __import__('pytest').raises(RuntimeError):configure_production(other)
    other.config.update(SECRET_KEY='A1b2c3D4e5F6g7H8i9J0KlmNOPqrsTUVwxYZ',
        SQLALCHEMY_DATABASE_URI='postgresql://configured',SESSION_COOKIE_SECURE=True,
        ALLOW_UNASSIGNED_GUEST_ORDERS=False,PUBLIC_BASE_URL='https://restaurant.example')
    configure_production(other)
    @other.get('/')
    def public():return 'ok'
    assert other.test_client().get('/',base_url='https://restaurant.example').status_code==200
    assert other.test_client().get('/',base_url='https://evil.invalid').status_code==400
    assert app.test_client().get('/healthz').json=={'status':'ok'}


def test_every_registered_staff_get_route_denies_anonymous():
    guest=app.test_client()
    public={'static','index','menu_page','games_page','cartoons_page','creative','table_cards',
        'tic_tac_toe','odd_one','memory_game','stars_game','game_3d','racing','match3','saper','snake','tetris','sudoku','maze',
        'api_categories','admin_login','kiosk_guest','kiosk_pos','pos.table_join_page','healthz','menu_media'}
    # Kiosk guest is the public read-only menu; unauthenticated POS kiosk
    # serves only a login form, not the protected working screen or API.
    exposed=guest.get('/kiosk/pos');assert exposed.status_code==200
    body=exposed.get_data(as_text=True);assert 'Вход сотрудника POS' in body and 'id="hall"' not in body and 'data-staff-id' not in body
    assert guest.get('/api/pos/hall').status_code==401
    assert guest.get('/kiosk/guest').headers['Cache-Control']=='no-store'
    for rule in app.url_map.iter_rules():
        if 'GET' not in rule.methods or rule.endpoint in public:continue
        from app import app as actual
        params={arg:(1 if 'int' in str(rule) else 'x') for arg in rule.arguments}
        url=actual.url_map.bind('localhost').build(rule.endpoint,params)
        r=guest.get(url)
        assert r.status_code in (302,401,403,404),(rule.endpoint,url,r.status_code)
