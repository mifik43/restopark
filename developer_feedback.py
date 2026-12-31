"""Authenticated staff feedback delivered to one configured developer mailbox."""
from email.headerregistry import Address
from email.message import EmailMessage
import re
import smtplib
import ssl
import unicodedata

from flask import Blueprint, current_app, flash, make_response, redirect, render_template, request, url_for
from security import public_allowed
from staff import ROLES, current_staff, staff_required

bp = Blueprint('developer_feedback', __name__)
TOPIC_MAX = 120
BODY_MAX = 4000
SMTP_TIMEOUT = 8


def _mailbox(value):
    # A single configured ASCII addr-spec, never a display name or list.
    if not isinstance(value, str) or not re.fullmatch(r'[^\s,;<>"@]+@[^\s,;<>"@]+', value) or not value.isascii() or len(value) > 254:
        raise ValueError('invalid mailbox')
    address = Address(addr_spec=value)
    if not address.domain or address.addr_spec != value:
        raise ValueError('invalid mailbox')
    return address


def _settings():
    cfg = current_app.config
    try:
        recipient = _mailbox(cfg.get('DEVELOPER_FEEDBACK_TO'))
        sender = _mailbox(cfg.get('DEVELOPER_FEEDBACK_FROM'))
        host = cfg.get('DEVELOPER_FEEDBACK_SMTP_HOST', '')
        mode = cfg.get('DEVELOPER_FEEDBACK_SMTP_TLS', 'starttls')
        port = int(cfg.get('DEVELOPER_FEEDBACK_SMTP_PORT') or (465 if mode == 'ssl' else 587))
        username = cfg.get('DEVELOPER_FEEDBACK_SMTP_USERNAME', '') or ''
        password = cfg.get('DEVELOPER_FEEDBACK_SMTP_PASSWORD', '') or ''
        if (not isinstance(host,str) or not re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', host)
                or mode not in ('ssl','starttls') or not 1 <= port <= 65535
                or bool(username) != bool(password)):
            return None
        return recipient, sender, host, port, mode, username, password
    except (ValueError, TypeError):
        return None


def _smtp_context():
    # Verify both the TLS certificate chain and hostname. No plaintext fallback.
    return ssl.create_default_context()


def _deliver(settings, topic, body):
    recipient, sender, host, port, mode, username, password = settings
    message = EmailMessage()
    message['From'] = sender
    message['To'] = recipient
    message['Subject'] = 'RestoPark · ' + topic
    # Intentionally send only the two user-entered fields, with no automatic
    # account identity, request metadata, order data, URL or attachments.
    message.set_content(body)
    context = _smtp_context()
    smtp = (smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=context)
            if mode == 'ssl' else smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT))
    try:
        if mode == 'starttls':
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
        if username:
            smtp.login(username, password)
        rejected = smtp.send_message(message, from_addr=sender.addr_spec, to_addrs=[recipient.addr_spec])
        if rejected:
            raise smtplib.SMTPRecipientsRefused(rejected)
    finally:
        # A QUIT failure after DATA acknowledgement does not undo acceptance.
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            try:
                smtp.close()
            except OSError:
                pass


def _valid(value, maximum, multiline=False):
    if not isinstance(value, str):
        return False
    if not value.strip() or len(value) > maximum:
        return False
    for char in value:
        if multiline and char in '\n\r\t':
            continue
        if unicodedata.category(char).startswith('C') or char in '\u2028\u2029':
            return False
    return True


def _page(settings, topic='', body='', error=None, status=200, retry=None):
    response = make_response(render_template('developer_feedback.html',
        available=settings is not None, topic=topic, body=body, error=error,
        topic_max=TOPIC_MAX, body_max=BODY_MAX), status)
    if retry is not None:
        response.headers['Retry-After'] = str(retry)
    return response


@bp.route('/developer-feedback', methods=['GET', 'POST'])
@staff_required(*ROLES)
def form():
    settings = _settings()
    if request.method == 'GET':
        return _page(settings)
    # CSRFProtect and same-origin guard execute before this view. Only the two
    # specified fields are accepted; never consume client-supplied recipient,
    # SMTP settings, headers, URLs or uploads.
    if request.mimetype != 'application/x-www-form-urlencoded' or set(request.form) != {'topic','body','csrf_token'} or any(len(request.form.getlist(k)) != 1 for k in request.form):
        return _page(settings, error='Некорректная форма. Откройте страницу заново.', status=400)
    raw_topic = request.form.get('topic','')
    raw_body = request.form.get('body','')
    if not _valid(raw_topic, TOPIC_MAX) or not _valid(raw_body, BODY_MAX, multiline=True):
        return _page(settings, raw_topic[:TOPIC_MAX], raw_body[:BODY_MAX],
            error='Введите тему (до 120 символов, одна строка) и сообщение (до 4000 символов).', status=400)
    topic = raw_topic.strip()
    body = raw_body.replace('\r\n','\n').replace('\r','\n').strip()
    if settings is None:
        return _page(settings, topic, body, error='Отправка пока не настроена. Сообщение не отправлено.', status=503)
    allowed, retry = public_allowed('developer-feedback', 8, 6, 2,
                                    'staff:'+str(current_staff().id), daily_global_limit=50)
    if not allowed:
        return _page(settings, topic, body, error='Лимит отправки достигнут или сервис временно недоступен. Попробуйте позже.',
                     status=429, retry=retry)
    try:
        _deliver(settings, topic, body)
    except (OSError, smtplib.SMTPException, ValueError):
        # Never put server exception details (potential addresses/credentials)
        # or submitted message contents into responses or logs.
        return _page(settings, topic, body,
            error='Почтовый сервер не подтвердил отправку. Не отправляйте сообщение повторно сразу; попробуйте позже.', status=503)
    flash('Сообщение принято почтовым сервером к доставке.', 'feedback_success')
    return redirect(url_for('developer_feedback.form'), code=303)


def init_developer_feedback(app):
    app.register_blueprint(bp)
