from functools import wraps
import hmac
import re
import secrets
import hashlib
import time

import click
from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import db, StaffUser, LoginRateLimit

ROLES = ('admin', 'manager', 'cashier', 'kitchen', 'waiter', 'warehouse')
OPERATIONS = ('admin', 'manager', 'cashier', 'kitchen', 'waiter')
# Dummy hash avoids an obvious login timing distinction for unknown accounts.
DUMMY_HASH = generate_password_hash(secrets.token_hex(32))


def current_staff():
    if 'staff' not in g:
        staff_id = session.get('staff_id')
        staff = db.session.get(StaffUser, staff_id) if type(staff_id) is int else None
        if not staff or not staff.is_active or staff.session_version != session.get('staff_version'):
            staff = None
            session.pop('staff_id', None)
            session.pop('staff_version', None)
        g.staff = staff
    return g.staff


def staff_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            who = current_staff()
            if not who:
                if request.path.startswith('/api/'):
                    return jsonify(error='Требуется вход сотрудника'), 401
                return redirect(url_for('admin_login')) if request.method == 'GET' else abort(401)
            if who.role not in roles:
                if request.path.startswith('/api/'):
                    return jsonify(error='Недостаточно прав'), 403
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator


def guest_scope():
    token = session.get('guest_scope')
    if not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session['guest_scope'] = token
    return hashlib.sha256(token.encode()).hexdigest()



def register_login_attempt(username):
    """Shared, bounded-window throttle across application workers.

    Hash keys instead of retaining IP addresses or supplied usernames. Trust
    REMOTE_ADDR only; deployment must explicitly configure its trusted proxy.
    """
    bucket=int(time.time())//900
    login=(username or '').strip().lower()[:80] if isinstance(username,str) else ''
    address=request.remote_addr or 'unknown'
    secret=current_app.secret_key
    if isinstance(secret,str): secret=secret.encode()
    def key(value): return hmac.new(secret,value.encode(),hashlib.sha256).hexdigest()
    # Both network-wide and per-user-per-network caps. Increment atomically,
    # including failed and successful attempts; do not allow resets via login.
    if db.engine.dialect.name=='postgresql':
        from sqlalchemy.dialects.postgresql import insert
    elif db.engine.dialect.name=='sqlite':
        from sqlalchemy.dialects.sqlite import insert
    else: raise RuntimeError('Unsupported login-throttle database')
    table=LoginRateLimit.__table__
    allowed=True
    for value,limit in [('ip:'+address,60),('login:'+address+'\0'+login,10)]:
        stmt=insert(table).values(key=key(value),bucket=bucket,attempts=1)
        stmt=stmt.on_conflict_do_update(index_elements=['key','bucket'],set_={'attempts':table.c.attempts+1}).returning(table.c.attempts)
        attempts=db.session.execute(stmt).scalar_one()
        allowed=allowed and attempts<=limit
    db.session.query(LoginRateLimit).filter(LoginRateLimit.bucket < bucket-1).delete(synchronize_session=False)
    db.session.commit()
    return allowed, 900-int(time.time())%900


def authenticate(username, password):
    if not isinstance(username, str) or not isinstance(password, str) or len(username)>80 or len(password)>512:
        return None
    login = username.strip().lower()
    user = StaffUser.query.filter_by(username=login).one_or_none()
    if check_password_hash(user.password_hash if user else DUMMY_HASH, password) and user and user.is_active:
        return user
    # One-time compatibility: only if there are no staff users and both legacy
    # environment values were explicitly provided. No implicit default login.
    configured_name = current_app.config.get('ADMIN_USERNAME')
    configured_password = current_app.config.get('ADMIN_PASSWORD')
    if (user is None and isinstance(configured_name, str) and isinstance(configured_password, str)
            and configured_password and len(configured_password)<=512
            and re.fullmatch(r'[\w.@-]{1,80}', login)
            and hmac.compare_digest(configured_name.strip().lower().encode(), login.encode())
            and hmac.compare_digest(configured_password.encode(), password.encode())
            and StaffUser.query.count() == 0):
        try:
            user=StaffUser(username=login,password_hash=generate_password_hash(password),role='admin')
            db.session.add(user); db.session.commit(); return user
        except IntegrityError:
            db.session.rollback()
    return None


def home_endpoint(role):
    return {'kitchen':'kitchen_page','waiter':'pos.pos_page','cashier':'admin_orders','manager':'admin_sales','admin':'admin_dashboard','warehouse':'stock.stock_page'}[role]


def init_staff(app):
    app.context_processor(lambda: {'current_staff': current_staff})

    @app.cli.command('staff-create')
    @click.argument('username')
    @click.option('--role',type=click.Choice(ROLES),required=True)
    @click.password_option()
    def staff_create(username,role,password):
        username=username.strip().lower()
        if not re.fullmatch(r'[\w.@-]{1,80}',username) or not 12<=len(password)<=512:
            raise click.ClickException('Use a valid username and password of 12–512 characters.')
        db.session.add(StaffUser(username=username,password_hash=generate_password_hash(password),role=role))
        try: db.session.commit()
        except IntegrityError:
            db.session.rollback(); raise click.ClickException('Username already exists.')
        click.echo('Staff account created.')

    @app.cli.command('staff-disable')
    @click.argument('username')
    def staff_disable(username):
        user=StaffUser.query.filter_by(username=username.strip().lower()).one_or_none()
        if not user: raise click.ClickException('Unknown account.')
        if user.role=='admin' and user.is_active and StaffUser.query.filter_by(role='admin',is_active=True).count()<=1:
            raise click.ClickException('Cannot disable the last administrator.')
        user.is_active=False; user.session_version+=1; db.session.commit(); click.echo('Staff account disabled.')

    @app.cli.command('staff-password')
    @click.argument('username')
    @click.password_option()
    def staff_password(username,password):
        if not 12<=len(password)<=512: raise click.ClickException('Password must be 12–512 characters.')
        user=StaffUser.query.filter_by(username=username.strip().lower()).one_or_none()
        if not user: raise click.ClickException('Unknown account.')
        user.password_hash=generate_password_hash(password); user.session_version+=1; db.session.commit(); click.echo('Password changed; previous sessions revoked.')
