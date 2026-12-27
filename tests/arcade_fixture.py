"""Ephemeral browser fixtures only; never use the checked-in or working database."""
import os
import sys
import tempfile
from pathlib import Path
from threading import Thread
from contextlib import contextmanager
from werkzeug.serving import make_server

@contextmanager
def arcade_server():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix='rp-arcade-browser-') as tmp:
        uri='sqlite:///'+tmp+'/test.db'
        os.environ.update(DATABASE_URL=uri, SECRET_KEY='arcade-browser-only', SESSION_COOKIE_SECURE='false',
                          DISABLE_CAMERAS='1', UPLOAD_FOLDER=tmp, ADMIN_USERNAME='', ADMIN_PASSWORD='',
                          PRINTER_TYPE='file', PRINTER_FILE_PATH=tmp+'/receipt.bin')
        from app import app
        from models import db, GameSession
        assert app.config['SQLALCHEMY_DATABASE_URI'] == uri
        with app.app_context():
            db.create_all()
        server=make_server('127.0.0.1',0,app,threaded=True)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        try:
            def sessions(game=None):
                with app.app_context():
                    q=GameSession.query
                    if game is not None:q=q.filter_by(game_id=game)
                    return [(s.id,s.game_id,s.end_time is not None) for s in q.order_by(GameSession.id).all()]
            yield base,sessions
        finally:
            server.shutdown();thread.join(timeout=3)
