"""Local-only launcher contract, without opening a browser or touching a DB."""
import importlib.util
from pathlib import Path
import os
import pytest

spec=importlib.util.spec_from_file_location('launch_kiosk',Path(__file__).resolve().parents[1]/'scripts'/'launch_kiosk.py')
launcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(launcher)

@pytest.mark.parametrize('address,expected',[
    ('http://127.0.0.1:5001','http://127.0.0.1:5001'),('http://localhost:5001/','http://localhost:5001'),
    ('http://[::1]:5001','http://[::1]:5001'),('https://192.168.1.12:8443','https://192.168.1.12:8443'),
    ('https://[fd00::1]:8443','https://[fd00::1]:8443')])
def test_local_origin(address,expected):assert launcher.local_origin(address)==expected

@pytest.mark.parametrize('address',[
    'https://example.com','https://8.8.8.8','http://192.168.1.1:5001','http://0.0.0.0:5001',
    'https://127.0.0.1/path','https://127.0.0.1/#secret','https://user:password@127.0.0.1',
    'https://127.0.0.1/?x=1','https://127.0.0.1:0','https://127.0.0.1:65536','file:///tmp/site',
    'https://169.254.169.254','http://localhost.example.com','https://[fe80::1%25eth0]'])
def test_refuses_remote_or_unsafe_origin(address):
    with pytest.raises(ValueError):launcher.local_origin(address)


def test_separate_profiles_and_safe_command(tmp_path):
    root=tmp_path/'kiosk';guest=launcher.private_profile(root,'guest');pos=launcher.private_profile(root,'pos')
    assert guest!=pos and guest.parent==pos.parent==root
    assert guest.stat().st_mode&0o777==0o700 and pos.stat().st_mode&0o777==0o700
    for mode,profile in [('guest',guest),('pos',pos)]:
        args=launcher.command('/usr/bin/chromium','http://127.0.0.1:5001',mode,profile)
        assert args[-1]=='http://127.0.0.1:5001/kiosk/'+mode
        assert '--kiosk' in args and f'--user-data-dir={profile}' in args
        assert not any('no-sandbox' in arg or 'ignore-certificate' in arg or 'remote-debugging' in arg or 'kiosk-printing' in arg for arg in args)
    guest.chmod(0o755)
    with pytest.raises(RuntimeError):launcher.private_profile(root,'guest')


def test_launcher_preflights_local_server_before_start_and_never_uses_shell(monkeypatch,tmp_path):
    calls=[];root=tmp_path/'kiosk';monkeypatch.setattr(launcher,'browser_executable',lambda explicit:'/usr/bin/chromium')
    monkeypatch.setattr(launcher,'health_check',lambda origin,wait:calls.append(('health',origin,wait)))
    class Result:returncode=0
    def run(args,**kw):calls.append(('browser',args,kw));return Result()
    monkeypatch.setattr(launcher.subprocess,'run',run)
    assert launcher.main(['guest','--profiles',str(root),'--wait-seconds','1'])==0
    assert calls[0]==('health','http://127.0.0.1:5001',1)
    assert calls[1][1][-1]=='http://127.0.0.1:5001/kiosk/guest' and calls[1][2]=={'check':False}
    calls.clear()
    def unhealthy(*args):raise RuntimeError('unavailable')
    monkeypatch.setattr(launcher,'health_check',unhealthy)
    assert launcher.main(['pos','--profiles',str(root),'--wait-seconds','0'])==1 and not calls
