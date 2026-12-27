"""Actual Chromium verifies CSP, local assets, safe guest catalog and staff UI."""
import os,sys,tempfile
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright,expect
from werkzeug.serving import make_server
from werkzeug.security import generate_password_hash

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
with tempfile.TemporaryDirectory(prefix='rp-security-browser-') as tmp:
    os.environ.update(DATABASE_URL='sqlite:///'+tmp+'/test.db',SECRET_KEY='synthetic-security-browser-only',
        SESSION_COOKIE_SECURE='false',DISABLE_CAMERAS='1',UPLOAD_FOLDER=tmp, ADMIN_USERNAME='',ADMIN_PASSWORD='',
        ALLOW_UNASSIGNED_GUEST_ORDERS='true',PRINTER_TYPE='file',PRINTER_FILE_PATH=tmp+'/receipt.bin')
    from app import app
    from models import db,StaffUser,Category,MenuItem
    with app.app_context():
        assert app.config['SQLALCHEMY_DATABASE_URI']=='sqlite:///'+tmp+'/test.db'
        db.create_all()
        manager=StaffUser(username='manager',role='manager',password_hash=generate_password_hash('synthetic-browser-password'))
        category=Category(name='Test',slug='test')
        db.session.add_all([manager,category]);db.session.flush()
        db.session.add(MenuItem(name='<img src=x onerror=window.bad=1>',price=250,category_id=category.id,is_available=True))
        db.session.commit()
    server=make_server('127.0.0.1',0,app,threaded=True)
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('PLAYWRIGHT_CHROMIUM_EXECUTABLE') or None,args=['--no-sandbox'])
            context=browser.new_context(viewport={'width':390,'height':844})
            external=[];errors=[]
            def route(r):
                if r.request.url.startswith(base+'/'):r.continue_()
                else:external.append(r.request.url);r.abort()
            context.route('**/*',route)
            context.add_init_script("""window.violations=[];document.addEventListener('securitypolicyviolation',e=>window.violations.push(e.violatedDirective));""")
            page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
            response=page.goto(base+'/menu');assert response.ok
            assert "'nonce-" in response.headers['content-security-policy']
            expect(page.locator('.card-title')).to_have_text('<img src=x onerror=window.bad=1>')
            assert page.evaluate('window.bad===undefined && window.violations.length===0')
            page.locator('#themeToggleBtn').evaluate('el=>el.click()')
            assert page.locator('body').evaluate("el=>el.classList.contains('dark-mode')")
            # Script and HTML event handlers inserted into the page without
            # a nonce are blocked. No network request or actual attack target.
            page.evaluate("""() => {let s=document.createElement('script');s.textContent='window.cspProbe=1';document.body.appendChild(s);let b=document.createElement('button');b.setAttribute('onclick','window.cspProbe=2');document.body.appendChild(b);b.click();}""")
            page.wait_for_function('window.violations.length>=1')
            assert page.evaluate('window.cspProbe===undefined')
            page.goto(base+'/admin/login');page.locator('[name=username]').fill('manager');page.locator('[name=password]').fill('synthetic-browser-password')
            page.locator('button[type=submit]').click();page.wait_for_load_state('networkidle')
            assert page.url.endswith('/admin/sales')
            assert page.evaluate("typeof Chart==='function' && typeof bootstrap==='object'")
            assert page.evaluate('window.violations.length===0')
            expect(page.locator('#salesError')).to_have_text('')
            page.get_by_role('link',name='Рабочие разделы').click()
            expect(page.get_by_role('heading',name='Рабочие разделы')).to_be_visible()
            assert not external,external
            assert not errors,errors
            browser.close()
        print('PASS: strict browser CSP, blocked nonced-less probes, escaped menu, local chart/bootstrap/fonts, manager navigation and zero external requests')
    finally:
        server.shutdown();thread.join(timeout=3)
