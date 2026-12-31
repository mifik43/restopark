"""Actual staff page + real TLS SMTP sink on loopback; no external mail."""
import os
import socketserver
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
from pathlib import Path
from email import policy
from email.parser import BytesParser
from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        def reply(data):
            self.wfile.write(data+b'\r\n')
        sender=None;recipients=[]
        reply(b'220 localhost synthetic test sink')
        while True:
            line=self.rfile.readline(65537)
            if not line: return
            cmd=line.strip().upper()
            if cmd.startswith(b'EHLO'):
                reply(b'250 localhost')
            elif cmd.startswith(b'MAIL FROM:'):
                sender=line.strip()
                recipients=[]
                reply(b'250 accepted sender')
            elif cmd.startswith(b'RCPT TO:'):
                recipients.append(line.strip())
                reply(b'250 accepted recipient')
            elif cmd==b'DATA':
                reply(b'354 send content')
                parts=[]
                while True:
                    data=self.rfile.readline(65537)
                    if data in (b'.\r\n',b'.\n'):
                        break
                    if not data:
                        return
                    parts.append(data[1:] if data.startswith(b'..') else data)
                self.server.received.append((sender,recipients,BytesParser(policy=policy.default).parsebytes(b''.join(parts))))
                reply(b'250 accepted for synthetic delivery')
            elif cmd==b'QUIT':
                reply(b'221 goodbye')
                return
            else:
                reply(b'502 unsupported')


class TLSSink(socketserver.ThreadingTCPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,address,context):
        self.context=context
        self.received=[]
        super().__init__(address,SMTPHandler)
    def get_request(self):
        raw,address=super().get_request()
        try:
            return self.context.wrap_socket(raw,server_side=True),address
        except BaseException:
            raw.close()
            raise


with tempfile.TemporaryDirectory(prefix='rp-feedback-browser-') as tmp:
    # Private, temporary test certificate for localhost. The application still
    # verifies TLS normally; only the test context trusts this local CA.
    cert=Path(tmp)/'cert.pem';key=Path(tmp)/'key.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
        '-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost',
        '-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert,key)
    with TLSSink(('127.0.0.1',0),tls) as sink:
        mail_thread=Thread(target=sink.serve_forever,daemon=True);mail_thread.start()
        os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='feedback-browser-only',
            SESSION_COOKIE_SECURE='false', DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',
            PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin',RESTOPARK_PRODUCTION='false',PUBLIC_BASE_URL='',
            DEVELOPER_FEEDBACK_TO='developer@example.invalid', DEVELOPER_FEEDBACK_FROM='sender@example.invalid',
            DEVELOPER_FEEDBACK_SMTP_HOST='localhost',DEVELOPER_FEEDBACK_SMTP_PORT=str(sink.server_address[1]),
            DEVELOPER_FEEDBACK_SMTP_TLS='ssl',DEVELOPER_FEEDBACK_SMTP_USERNAME='',DEVELOPER_FEEDBACK_SMTP_PASSWORD='')
        from app import app
        from models import db, StaffUser
        import developer_feedback
        # The target is a real loopback TLS SMTP connection with an explicit
        # trusted test certificate, not a bypass of verification.
        developer_feedback._smtp_context=lambda: ssl.create_default_context(cafile=str(cert))
        password='synthetic-feedback-password'
        with app.app_context():
            assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
            db.create_all()
            for role in ('admin','warehouse'):
                db.session.add(StaffUser(username=role,role=role,password_hash=generate_password_hash(password)))
            db.session.commit()
        server=make_server('127.0.0.1',0,app,threaded=True)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        try:
            with sync_playwright() as p:
                kwargs={'headless':True,'args':['--no-sandbox']}
                if os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE'):kwargs['executable_path']=os.environ['PLAYWRIGHT_CHROMIUM_EXECUTABLE']
                browser=p.chromium.launch(**kwargs)
                errors=[]
                def new_page(width):
                    ctx=browser.new_context(viewport={'width':width,'height':844})
                    ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
                    page=ctx.new_page();page.on('pageerror',lambda e: errors.append(str(e)));return page
                guest=new_page(320)
                guest.goto(base+'/menu');expect(guest.get_by_text('Написать разработчику',exact=True)).to_have_count(0)
                guest.goto(base+'/developer-feedback');expect(guest).to_have_url(base+'/admin/login')
                for width,role in ((320,'warehouse'),(1100,'admin')):
                    page=new_page(width);page.goto(base+'/admin/login')
                    page.locator('[name=username]').fill(role);page.locator('[name=password]').fill(password)
                    page.locator('button[type=submit]').click();page.goto(base+'/workspace')
                    page.get_by_role('link',name='Написать разработчику',exact=False).click()
                    expect(page.get_by_role('heading',name='Написать разработчику')).to_be_visible()
                    expect(page.get_by_text('developer@example.invalid')).to_have_count(0)
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
                    page.get_by_label('Тема').fill('Проверка '+str(width))
                    page.get_by_label('Сообщение').fill('Только введённый текст\nСтрока 2')
                    page.get_by_role('button',name='Отправить').click()
                    expect(page.get_by_role('status')).to_contain_text('принято почтовым сервером к доставке')
                    expect(page.get_by_label('Тема')).to_have_value('')
                    expect(page.get_by_label('Сообщение')).to_have_value('')
                    page.reload()
                    assert len(sink.received)==(1 if width==320 else 2)
                for i,(sender,recipients,message) in enumerate(sink.received):
                    assert sender==b'mail FROM:<sender@example.invalid>'
                    assert recipients==[b'rcpt TO:<developer@example.invalid>']
                    assert message['Subject']=='RestoPark · Проверка '+str((320,1100)[i])
                    assert message.get_content().splitlines()==['Только введённый текст','Строка 2']
                    assert 'warehouse' not in str(message) and 'admin' not in str(message)
                # Invalid TLS trust must fail closed; actual mail count does
                # not increase, draft text survives, no false success flash.
                developer_feedback._smtp_context=ssl.create_default_context
                page.get_by_label('Тема').fill('TLS fail')
                page.get_by_label('Сообщение').fill('Draft survives')
                page.get_by_role('button',name='Отправить').click()
                expect(page.get_by_role('alert')).to_contain_text('не подтвердил отправку')
                expect(page.get_by_label('Сообщение')).to_have_value('Draft survives')
                expect(page.get_by_role('status')).to_have_count(0)
                assert len(sink.received)==2
                assert not errors,errors
                print('PASS: staff workspace → feedback form 320/1100px, real certificate-verified TLS SMTP sink accepted 2 messages to fixed mailbox, no guest form, reload did not resend, invalid TLS certificate failed closed, no JavaScript errors.')
                browser.close()
        finally:
            server.shutdown();thread.join(timeout=3)
            sink.shutdown();mail_thread.join(timeout=3)
