from functools import wraps
import hmac
import re
import secrets
import hashlib
import time
from datetime import datetime, timedelta, timezone

import click
from flask import abort, current_app, g, jsonify, redirect, request, session, url_for
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from models import db, StaffUser, LoginRateLimit
from security_models import StaffSession
from security import token_digest, hash_rate_key, atomic_increment

ROLES = ('admin', 'manager', 'cashier', 'kitchen', 'waiter', 'warehouse')
OPERATIONS = ('admin', 'manager', 'cashier', 'kitchen', 'waiter')
# Dummy hash avoids an obvious login timing distinction for unknown accounts.
DUMMY_HASH = generate_password_hash(secrets.token_hex(32))


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def clear_staff_cookie():
    for key in ('staff_id','staff_version','staff_token'):
        session.pop(key,None)


def current_staff():
    if 'staff' not in g:
        staff_id=session.get('staff_id');version=session.get('staff_version')
        digest=token_digest(session.get('staff_token'))
        record=db.session.get(StaffSession,digest) if digest and type(staff_id) is int and type(version) is int else None
        staff=db.session.get(StaffUser,staff_id) if record and record.staff_id==staff_id and record.session_version==version and record.revoked_at is None and record.expires_at>utc_now() else None
        if not staff or not staff.is_active or staff.session_version!=version:
            staff=None
            clear_staff_cookie()
        g.staff=staff
    return g.staff


def revoke_staff_session():
    digest=token_digest(session.get('staff_token'))
    if digest:
        now=utc_now()
        db.session.query(StaffSession).filter_by(token_hash=digest,revoked_at=None).update(
            {StaffSession.revoked_at:now},synchronize_session=False)
        db.session.commit()
    clear_staff_cookie()
    g.staff=None


def create_staff_session(who):
    # Revalidate under a staff row lock: a concurrent password change or
    # account disable after authentication must not create a new live session.
    ident,version=who.id,who.session_version
    changed=StaffUser.query.filter_by(id=ident,is_active=True,session_version=version).update(
        {StaffUser.session_version:StaffUser.session_version},synchronize_session=False)
    if changed!=1:
        db.session.rollback();return False
    now=utc_now()
    # Limit retained cookies per actor, preserving ordinary multiple devices.
    StaffSession.query.filter(StaffSession.expires_at<=now).delete(synchronize_session=False)
    records=StaffSession.query.filter_by(staff_id=ident,revoked_at=None).order_by(StaffSession.created_at.desc(),StaffSession.token_hash).all()
    for old in records[9:]:old.revoked_at=now
    previous=token_digest(session.get('staff_token'))
    if previous:
        StaffSession.query.filter_by(token_hash=previous,revoked_at=None).update({StaffSession.revoked_at:now},synchronize_session=False)
    token=secrets.token_urlsafe(32)
    db.session.add(StaffSession(token_hash=token_digest(token),staff_id=ident,session_version=version,
        created_at=now,expires_at=now+current_app.permanent_session_lifetime))
    db.session.commit()
    session.clear()
    session.update(staff_id=ident,staff_version=version,staff_token=token)
    session.permanent=True
    return True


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
    if token_digest(token) is None:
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
    table=LoginRateLimit.__table__
    # Stop at the shared-IP bound before allocating a username-specific bucket.
    # The update caps values; a sustained source cannot grow rows or counters
    # indefinitely simply by changing the submitted username.
    allowed=atomic_increment(table,hash_rate_key('ip:'+address),bucket,60)
    if allowed:
        allowed=atomic_increment(table,hash_rate_key('login:'+address+'\0'+login),bucket,10)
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
            and 12<=len(configured_password)<=512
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
        user.is_active=False; user.session_version+=1; StaffSession.query.filter_by(staff_id=user.id).delete(synchronize_session=False); db.session.commit(); click.echo('Staff account disabled.')

    @app.cli.command('staff-password')
    @click.argument('username')
    @click.password_option()
    def staff_password(username,password):
        if not 12<=len(password)<=512: raise click.ClickException('Password must be 12–512 characters.')
        user=StaffUser.query.filter_by(username=username.strip().lower()).one_or_none()
        if not user: raise click.ClickException('Unknown account.')
        user.password_hash=generate_password_hash(password); user.session_version+=1; StaffSession.query.filter_by(staff_id=user.id).delete(synchronize_session=False); db.session.commit(); click.echo('Password changed; previous sessions revoked.')
