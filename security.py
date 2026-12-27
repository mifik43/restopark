"""Production settings and rate-limit primitives (no external calls)."""
import hashlib
import hmac
import re
import time
from urllib.parse import urlsplit
from flask import current_app, request, session
from sqlalchemy import case
from sqlalchemy.exc import OperationalError
from models import db
from security_models import PublicRateLimit

TOKEN=re.compile(r'[A-Za-z0-9_-]{43}',re.ASCII)


def token_digest(token):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):return None
    return hashlib.sha256(token.encode()).hexdigest()


def guest_cookie_scope():
    return token_digest(session.get('guest_scope'))


def production_errors(app):
    cfg=app.config
    errors=[]
    if not cfg.get('PRODUCTION_MODE'):errors.append('Установите RESTOPARK_PRODUCTION=true')
    secret=cfg.get('SECRET_KEY')
    if not cfg.get('EXPLICIT_SECRET_KEY') or not isinstance(secret,str) or len(secret)<32 or len(set(secret))<12 or 'REPLACE_' in secret.upper() or 'CHANGE_ME' in secret.upper():
        errors.append('Нужен уникальный постоянный SECRET_KEY (не менее 32 символов)')
    uri=str(cfg.get('SQLALCHEMY_DATABASE_URI',''))
    if not uri.startswith(('postgresql://','postgresql+psycopg2://')) or 'REPLACE_' in uri.upper():
        errors.append('Для публикации настройте PostgreSQL через DATABASE_URL')
    if not cfg.get('SESSION_COOKIE_SECURE'):errors.append('Нужен SESSION_COOKIE_SECURE=true')
    if cfg.get('ALLOW_UNASSIGNED_GUEST_ORDERS'):errors.append('Гостевые заказы без активного стола должны быть отключены')
    try:
        raw=cfg.get('PUBLIC_BASE_URL','')
        parts=urlsplit(raw)
        if parts.scheme!='https' or not parts.hostname or parts.path not in ('','/') or parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError()
        if not re.fullmatch(r'[A-Za-z0-9.:-]+',parts.hostname) or len(parts.hostname)>253:raise ValueError()
        _=parts.port
    except (ValueError,TypeError):
        errors.append('PUBLIC_BASE_URL должен быть фиксированным HTTPS-адресом без логина, пути и запроса')
    if cfg.get('ADMIN_PASSWORD') or cfg.get('ADMIN_USERNAME'):
        errors.append('Уберите ADMIN_USERNAME/ADMIN_PASSWORD из production; создайте сотрудника через staff-create')
    return errors


def configure_production(app):
    if not app.config['PRODUCTION_MODE']:return
    errors=production_errors(app)
    if errors:raise RuntimeError('Небезопасная конфигурация публикации: '+'; '.join(errors))
    app.config['TRUSTED_HOSTS']=[urlsplit(app.config['PUBLIC_BASE_URL']).hostname]
    # Explicit opt-in; production proxy must be a single trusted reverse proxy
    # overwriting forwarded headers and directly connecting to a nonpublic
    # loopback/Unix-socket backend.
    if app.config.get('TRUST_REVERSE_PROXY'):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1)


def hash_rate_key(value):
    secret=current_app.secret_key
    if isinstance(secret,str):secret=secret.encode()
    return hmac.new(secret,value.encode(),hashlib.sha256).hexdigest()


def atomic_increment(table,key,bucket,limit):
    if db.engine.dialect.name=='postgresql':
        from sqlalchemy.dialects.postgresql import insert
    elif db.engine.dialect.name=='sqlite':
        from sqlalchemy.dialects.sqlite import insert
    else: raise RuntimeError('Unsupported rate-limit database')
    stmt=insert(table).values(key=key,bucket=bucket,attempts=1)
    stmt=stmt.on_conflict_do_update(index_elements=['key','bucket'],
        set_={'attempts':case((table.c.attempts<limit+1,table.c.attempts+1),else_=table.c.attempts)}).returning(table.c.attempts)
    return db.session.execute(stmt).scalar_one()<=limit


def public_allowed(kind,global_limit,ip_limit,scope_limit=None,scope=None,*,daily_global_limit=None):
    """Fixed-minute limits on anonymous writes, shared across workers.

    The global and network checks come first, and rejected callers cannot
    create unlimited fresh scope rows. Optional UTC-day quota limits total
    anonymous records, even across changing IPs, cookies and minute windows.
    Commit before the actual handler.
    """
    now=int(time.time())
    bucket=now//60
    table=PublicRateLimit.__table__
    address=request.remote_addr or 'unknown'
    try:
        # Global cap bounds new storage even for many addresses/bot cookies.
        checks=[('global',global_limit),('ip:'+address,ip_limit)]
        if scope_limit is not None and scope:checks.append(('scope:'+scope,scope_limit))
        allowed=True
        for key,limit in checks:
            if not atomic_increment(table,hash_rate_key(kind+'\0'+key),bucket,limit):
                allowed=False
                break
        # Positive buckets are minutes; negative buckets encode UTC days.
        # Keep daily limits independent from minute cleanup, with bounded
        # retention. Only admitted minute requests reserve the daily quota.
        day=now//86400
        day_bucket=-(day+1)
        retry=60-now%60
        if allowed and daily_global_limit is not None:
            allowed=atomic_increment(table,hash_rate_key(kind+'\0global-day'),day_bucket,daily_global_limit)
            if not allowed:retry=86400-now%86400
        PublicRateLimit.query.filter(PublicRateLimit.bucket>=0,PublicRateLimit.bucket<bucket-2).delete(synchronize_session=False)
        PublicRateLimit.query.filter(PublicRateLimit.bucket<0,PublicRateLimit.bucket>day_bucket+2).delete(synchronize_session=False)
        db.session.commit()
        return allowed,retry
    except OperationalError:
        db.session.rollback()
        # A failed limiter must never silently admit an unlimited write.
        return False,5


def origin_tuple(raw):
    try:
        u=urlsplit(raw)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.path not in ('','/') or u.query or u.fragment:
            return None
        return u.scheme,u.hostname.lower(),u.port or (443 if u.scheme=='https' else 80)
    except (ValueError,TypeError):
        return None


def same_origin_write():
    site=request.headers.get('Sec-Fetch-Site')
    if site in ('cross-site','same-site'):return False
    origin=request.headers.get('Origin')
    if origin is None:return True # CSRF token is still required on business actions
    expected=current_app.config.get('PUBLIC_BASE_URL') if current_app.config.get('PRODUCTION_MODE') else request.host_url
    return origin_tuple(origin) is not None and origin_tuple(origin)==origin_tuple(expected)
