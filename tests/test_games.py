"""Anonymous arcade sessions are scoped, bounded and do not accept arbitrary game IDs."""
from datetime import datetime, timedelta

from flask import url_for
from test_foundation import app, database, login  # noqa:F401
from models import GameSession, db
from app import GAME_CATALOG


def test_catalog_and_all_playable_routes():
    guest = app.test_client()
    catalog = guest.get('/games')
    assert catalog.status_code == 200 and catalog.headers['Cache-Control'] == 'no-store'
    assert len(GAME_CATALOG) == 12
    for endpoint, name, *_ in GAME_CATALOG.values():
        with app.test_request_context():
            path = url_for(endpoint)
        assert f'href="{path}"' in catalog.get_data(as_text=True)
        page = guest.get(path)
        assert page.status_code == 200 and page.headers['Cache-Control'] == 'no-store'
        assert 'js/game-stats.js' in page.get_data(as_text=True), path
        if endpoint == 'memory_game':
            assert 'js/memory-game.js' in page.get_data(as_text=True)
        if endpoint == 'stars_game':
            assert 'js/stars.js' in page.get_data(as_text=True) and 'data-game-start' in page.get_data(as_text=True)
        if endpoint == 'tetris':
            assert 'js/tetris-game.js' in page.get_data(as_text=True) and 'data-game-start' in page.get_data(as_text=True)
    with app.app_context():
        assert GameSession.query.count() == 0


def test_session_allowlist_and_scoped_repeat_close():
    guest = app.test_client()
    guest.get('/games')
    for invalid in ('not-a-game', '', 1, None, '<script>'):
        assert guest.post('/api/game/start', json={'game_id': invalid}).status_code == 400
    assert guest.post('/api/game/start', json={'game': 'snake'}, headers={'Sec-Fetch-Site':'cross-site'}).status_code == 403
    assert guest.post('/api/game/start', json={'game_id':'snake','excess':'x'*1500}).status_code == 413
    ids = []
    for game in GAME_CATALOG:
        res = guest.post('/api/game/start', json={'game_id': 'game-3d' if game == 'game3d' else game})
        assert res.status_code == 200
        ids.append(res.json['session_id'])
    other = app.test_client()
    other.get('/games')
    for sid in ids:
        assert other.post('/api/game/end', json={'session_id':sid}).status_code == 404
        assert guest.post('/api/game/end', json={'session_id':sid},headers={'Sec-Fetch-Site':'cross-site'}).status_code == 403
        assert guest.post('/api/game/end', json={'session_id':sid}).status_code == 200
    with app.app_context():
        first = {s.id: s.end_time for s in GameSession.query.all()}
        assert len(first) == len(GAME_CATALOG) and all(first.values())
    for sid in ids:
        assert guest.post('/api/game/end', json={'session_id':sid}).status_code == 200
    with app.app_context():
        assert {s.id: s.end_time for s in GameSession.query.all()} == first
        assert GameSession.query.filter_by(game_id='game3d').count() == 1
    admin, _ = login('admin')
    summary = admin.get('/api/stats/games').json
    assert set(summary) == set(GAME_CATALOG)
    assert all(x['count'] == 1 for x in summary.values())


def test_report_preserves_historical_runner_and_excludes_invalid_time():
    when = datetime(2026,1,1,12)
    with app.app_context():
        db.session.add_all([
            GameSession(game_id='game3d', start_time=when, end_time=when+timedelta(days=1,seconds=60)),
            GameSession(game_id='game-3d', start_time=when, end_time=when+timedelta(seconds=30)),
            GameSession(game_id='game3d', start_time=when, end_time=when-timedelta(seconds=1)),
            GameSession(game_id='snake', start_time=when),
        ])
        db.session.commit()
    assert app.test_client().get('/api/stats/games').status_code == 401
    admin,_ = login('admin')
    row = admin.get('/api/stats/games').json['game3d']
    assert row == {'count':2,'total_seconds':86490.0,'avg_seconds':43245.0}
    assert 'snake' not in admin.get('/api/stats/games').json
    report=admin.get('/admin/stats')
    assert report.status_code == 200
    body=report.get_data(as_text=True)
    assert '86460' in body and 'Трудная дорога Скандика' in body
    assert 'Некорректные данные' in body and 'Не завершена' in body

def test_cartoons_public_local_only_no_telemetry():
    guest = app.test_client()
    page = guest.get('/cartoons')
    assert page.status_code == 200 and page.headers['Cache-Control'] == 'no-store'
    csp = page.headers['Content-Security-Policy']
    assert "script-src 'self'" in csp and "connect-src 'none'" in csp and "object-src 'none'" in csp
    body = page.get_data(as_text=True)
    assert 'js/cartoons.js' in body and 'Листри и маленький сад' in body and 'Фонарик и потерянная звёздочка' in body
    assert 'href="/static/css/cartoons.css"' in body
    for name in ('Остров маленьких чудес', 'Письмо от моря', 'Мостик для друга', 'Свет на острове'):
        assert name in body
    assert 'js/cartoon-island.js' in body and 'Set-Cookie' not in page.headers
    assert b'/api/game/start' not in page.data and b'game-stats.js' not in page.data
    with app.app_context():
        assert GameSession.query.count() == 0

def test_quiet_family_activities_no_telemetry():
    guest = app.test_client()
    hub = guest.get('/games').get_data(as_text=True)
    for path in ('/creative', '/table-cards'):
        assert f'href="{path}"' in hub
        fresh_guest = app.test_client()
        result = fresh_guest.get(path)
        assert result.status_code == 200 and result.headers['Cache-Control'] == 'no-store'
        assert "connect-src 'none'" in result.headers['Content-Security-Policy']
        assert "script-src 'self'" in result.headers['Content-Security-Policy']
        assert 'Set-Cookie' not in result.headers
        assert b'game-stats.js' not in result.data
    with app.app_context():
        assert GameSession.query.count() == 0


def test_runner_strict_security_and_local_scores_only():
    guest = app.test_client()
    result = guest.get('/game-3d')
    assert result.status_code == 200 and result.headers['Cache-Control']=='no-store'
    csp=result.headers['Content-Security-Policy']
    for rule in ("default-src 'none'", "script-src 'self'", "script-src-attr 'none'",
                 "style-src 'self'", "connect-src 'self'", "worker-src 'none'", "frame-ancestors 'none'",
                 "form-action 'none'", "object-src 'none'"):
        assert rule in csp
    assert "'unsafe-eval'" not in csp and "'unsafe-inline'" not in csp and result.headers['Referrer-Policy']=='no-referrer'
    for payload in ({'game_id':'game-3d','score':999999},
                    {'game_id':'game-3d','game':'snake'},
                    {'game':'game-3d','user_id':1}):
        assert guest.post('/api/game/start',json=payload).status_code==400
    assert guest.post('/api/game/start',data='game=game-3d').status_code==400
    assert guest.post('/api/game/start',json={'game':'game-3d'},headers={'Sec-Fetch-Site':'same-site'}).status_code==403
    sid=guest.post('/api/game/start',json={'game_id':'game-3d'}).json['session_id']
    assert guest.post('/api/game/end',json={'session_id':sid,'duration':99999}).status_code==400
    assert guest.post('/api/game/end',json={'session_id':True}).status_code==400
    assert guest.post('/api/game/end',json={'session_id':sid},headers={'Origin':'https://elsewhere.invalid'}).status_code==403
    assert guest.post('/api/game/end',json={'session_id':sid}).status_code==200
    with app.app_context():
        row=db.session.get(GameSession,sid)
        assert row.game_id=='game3d' and row.end_time>=row.start_time


def test_daily_telemetry_quota_survives_minute_changes_and_new_cookies(monkeypatch):
    # Synthetic small quota proves a different address, guest cookie, and
    # minute window cannot bypass it; other operations and end remain usable.
    from security_models import PublicRateLimit
    import app as module
    now=[86400*21000+60]
    monkeypatch.setattr('security.time.time',lambda:now[0])
    monkeypatch.setattr(module,'GAME_DAILY_TELEMETRY_LIMIT',3)
    guests=[]
    for i in range(3):
        guest=app.test_client()
        guest.get('/game-3d')
        response=guest.post('/api/game/start',json={'game':'game-3d'},
                            environ_base={'REMOTE_ADDR':f'192.0.2.{i+1}'})
        assert response.status_code==200
        guests.append((guest,response.json['session_id']))
        now[0]+=180
    other=app.test_client()
    other.get('/game-3d')
    refused=other.post('/api/game/start',json={'game':'snake'},
                        environ_base={'REMOTE_ADDR':'198.51.100.1'})
    assert refused.status_code==429
    assert int(refused.headers['Retry-After'])==86400-now[0]%86400
    guest,sid=guests[0]
    assert guest.post('/api/game/end',json={'session_id':sid}).status_code==200
    with app.app_context():
        assert GameSession.query.count()==3
        assert PublicRateLimit.query.filter(PublicRateLimit.bucket<0).one().attempts==4
    now[0]+=86400*3
    other.get("/game-3d")  # old signed guest cookie expired normally
    assert other.post('/api/game/start',json={'game':'game-3d'}).status_code==200
    with app.app_context():
        assert GameSession.query.count()==4
        assert PublicRateLimit.query.filter(PublicRateLimit.bucket<0).one().attempts==1


def test_daily_telemetry_quota_is_atomic_on_postgresql(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import pytest
    import app as module
    with app.app_context():
        if db.engine.dialect.name!='postgresql':pytest.skip('Real concurrent PostgreSQL transactions')
    monkeypatch.setattr(module,'GAME_DAILY_TELEMETRY_LIMIT',4)
    monkeypatch.setattr('security.time.time',lambda:86400*21001+120)
    def start(index):
        guest=app.test_client()
        guest.get('/game-3d')
        return guest.post('/api/game/start',json={'game_id':'game-3d'},
                          environ_base={'REMOTE_ADDR':f'192.0.2.{index+1}'}).status_code
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(start,range(16)))
    assert results.count(200)==4 and results.count(429)==12,results
    with app.app_context():assert GameSession.query.count()==4
