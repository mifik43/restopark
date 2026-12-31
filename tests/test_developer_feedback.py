"""Authenticated developer feedback; synthetic mail transport only."""
import smtplib
import pytest
from types import SimpleNamespace
import security
from test_foundation import app, database, login, token  # noqa:F401
import developer_feedback as feedback


@pytest.fixture
def settings(monkeypatch):
    cfg = {
        'DEVELOPER_FEEDBACK_TO':'developer@example.invalid',
        'DEVELOPER_FEEDBACK_FROM':'sender@example.invalid',
        'DEVELOPER_FEEDBACK_SMTP_HOST':'smtp.example.invalid',
        'DEVELOPER_FEEDBACK_SMTP_PORT':'587',
        'DEVELOPER_FEEDBACK_SMTP_TLS':'starttls',
        'DEVELOPER_FEEDBACK_SMTP_USERNAME':'synthetic-user',
        'DEVELOPER_FEEDBACK_SMTP_PASSWORD':'synthetic-secret',
    }
    for k,v in cfg.items(): monkeypatch.setitem(app.config,k,v)
    return cfg


@pytest.fixture
def fake_transport(monkeypatch, settings):
    calls=[]
    class SMTP:
        def __init__(self,host,port,timeout):
            calls.append(('connect',host,port,timeout))
        def ehlo(self):calls.append(('ehlo',))
        def starttls(self,context):calls.append(('starttls',context.check_hostname))
        def login(self,username,password):calls.append(('login',username,password))
        def send_message(self,message,from_addr,to_addrs):
            calls.append(('send',message,from_addr,to_addrs));return {}
        def quit(self):calls.append(('quit',))
        def close(self):calls.append(('close',))
    monkeypatch.setattr(feedback.smtplib,'SMTP',SMTP)
    return calls


def form_post(client, csrf, **values):
    return client.post('/developer-feedback',data={'csrf_token':csrf,**values})


def test_feedback_entry_roles_disabled_and_guest_access(monkeypatch):
    for k in ('DEVELOPER_FEEDBACK_TO','DEVELOPER_FEEDBACK_FROM','DEVELOPER_FEEDBACK_SMTP_HOST'):
        monkeypatch.setitem(app.config,k,'')
    guest=app.test_client()
    assert guest.get('/developer-feedback').status_code==302
    assert b'/developer-feedback' not in guest.get('/menu').data
    assert form_post(guest,token(guest,'/menu'),topic='test',body='only typed text').status_code==401
    for role in ('admin','manager','cashier','kitchen','waiter','warehouse'):
        client,csrf=login(role)
        assert '/developer-feedback' in client.get('/workspace').get_data(as_text=True)
        page=client.get('/developer-feedback')
        assert page.status_code==200 and page.headers['Cache-Control']=='no-store'
        assert ' disabled' in page.get_data(as_text=True)
        denied=form_post(client,csrf,topic='test',body='only typed text')
        assert denied.status_code==503 and 'Сообщение не отправлено' in denied.get_data(as_text=True)


def test_feedback_fixed_recipient_only_typed_fields_prg_and_tls(fake_transport):
    client,csrf=login('warehouse')
    page=client.get('/developer-feedback')
    assert page.status_code==200
    assert 'synthetic-secret' not in page.get_data(as_text=True)
    assert 'developer@example.invalid' not in page.get_data(as_text=True)
    assert client.post('/developer-feedback',data={'topic':'x','body':'y'}).status_code==400
    assert client.post('/developer-feedback',data={'topic':'x','body':'y','csrf_token':csrf},headers={'Origin':'https://unrelated.example.invalid'}).status_code==403
    assert form_post(client,csrf,topic='x',body='y',to='other@example.invalid').status_code==400
    assert form_post(client,csrf,topic='x\r\nBcc: other@example.invalid',body='y').status_code==400
    assert form_post(client,csrf,topic='x',body='y',smtp_host='other.invalid').status_code==400
    assert form_post(client,csrf,topic='x',body='z'*4001).status_code==400
    assert form_post(client,csrf,topic='x'*121,body='z').status_code==400
    assert form_post(client,csrf,topic='x',body='z'*70000).status_code==413
    assert form_post(client,csrf,topic=' ',body='z').status_code==400
    assert not fake_transport
    r=form_post(client,csrf,topic='  Замечание ',body='  Строка 1\r\nСтрока 2\t ')
    assert r.status_code==303 and r.location.endswith('/developer-feedback')
    assert [c[0] for c in fake_transport]==['connect','ehlo','starttls','ehlo','login','send','quit']
    assert fake_transport[2][1] is True
    _,message,sender,to=fake_transport[-2]
    assert sender=='sender@example.invalid' and to==['developer@example.invalid']
    assert message['Subject']=='RestoPark · Замечание'
    assert message.get_content()=='Строка 1\nСтрока 2\n'
    assert set(message.keys())=={'From','To','Subject','Content-Type','Content-Transfer-Encoding','MIME-Version'}
    assert 'warehouse' not in str(message) and 'synthetic-secret' not in str(message)
    page=client.get(r.location)
    assert 'принято почтовым сервером к доставке' in page.get_data(as_text=True)
    assert 'Строка 1' not in page.get_data(as_text=True)
    client.get(r.location)
    assert len([c for c in fake_transport if c[0]=='send'])==1


def test_feedback_limit_and_failure_no_success(fake_transport,monkeypatch):
    # Freeze this limiter's clock so a real minute rollover cannot make the
    # account-throttle regression flaky. Login/session clocks are unchanged.
    monkeypatch.setattr(security,'time',SimpleNamespace(time=lambda:1740000030))
    client,csrf=login('admin')
    def fail(_settings,topic,body):
        raise smtplib.SMTPException('synthetic-secret developer@example.invalid')
    monkeypatch.setattr(feedback,'_deliver',fail)
    for i in range(2):
        r=form_post(client,csrf,topic='Повтор',body='Текст сообщения')
        text=r.get_data(as_text=True)
        assert r.status_code==503 and 'не подтвердил отправку' in text
        assert 'Текст сообщения' in text and 'принято почтовым сервером' not in text
        assert 'synthetic-secret' not in text and 'developer@example.invalid' not in text
    # Another session for the same staff identity shares the account bucket.
    another,csrf2=login('admin')
    r=form_post(another,csrf2,topic='Повтор',body='Текст')
    assert r.status_code==429 and 'Retry-After' in r.headers
    other,csrf3=login('manager')
    assert form_post(other,csrf3,topic='Повтор',body='Текст').status_code==503
    assert not fake_transport


def test_feedback_invalid_server_configuration_fails_closed(fake_transport,monkeypatch):
    client,csrf=login('waiter')
    for key,value in [('DEVELOPER_FEEDBACK_TO','one@example.invalid,two@example.invalid'),('DEVELOPER_FEEDBACK_SMTP_TLS','plain'),('DEVELOPER_FEEDBACK_FROM','bad\nname@example.invalid'),('DEVELOPER_FEEDBACK_SMTP_PORT','65536'),('DEVELOPER_FEEDBACK_SMTP_PASSWORD','')]:
        with monkeypatch.context() as m:
            m.setitem(app.config,key,value)
            assert form_post(client,csrf,topic='Test',body='Body').status_code==503
    assert not fake_transport
