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
