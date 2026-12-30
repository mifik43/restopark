#!/usr/bin/env python3
"""Launch one local RestoPark browser terminal (no server/DB changes)."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

MODES = {'guest': '/kiosk/guest', 'pos': '/kiosk/pos'}
LAN_NETWORKS = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','fc00::/7'))


def local_origin(value):
    """Only a literal loopback or explicit RFC1918/ULA HTTPS origin."""
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ('','/') or parsed.query or parsed.fragment or port == 0
                or any(c.isspace() for c in value) or '%' in parsed.hostname):
            raise ValueError()
        if parsed.hostname == 'localhost':
            host = 'localhost'
        else:
            address = ipaddress.ip_address(parsed.hostname)
            if not address.is_loopback and (parsed.scheme != 'https' or not any(address in net for net in LAN_NETWORKS)):
                raise ValueError()
            host = f'[{address}]' if address.version == 6 else str(address)
        return f'{parsed.scheme}://{host}'+(f':{port}' if port is not None else '')
    except (ValueError,TypeError) as exc:
        raise ValueError('Укажите http://127.0.0.1:5001 или HTTPS с явным частным IP ресторана (без пути, логина и QR).') from exc


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def health_check(origin, wait_seconds=15):
    # No system proxy, no redirect, no disabled TLS verification. The local
    # health endpoint checks the server's own database without creating rows.
    opener = build_opener(ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            with opener.open(origin+'/healthz',timeout=3) as response:
                if response.status == 200 and json.loads(response.read(4096)).get('status') == 'ok':
                    return
        except (URLError,OSError,ValueError,AttributeError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError('Локальный RestoPark не готов: проверьте /healthz, адрес, сертификат и запущенный сервер.')
        time.sleep(1)


def browser_executable(explicit=None):
    names = (explicit,) if explicit else ('chromium','chromium-browser','google-chrome-stable','google-chrome')
    for name in names:
        binary = shutil.which(name)
        if binary and Path(binary).is_file() and os.access(binary,os.X_OK):
            return binary
    raise RuntimeError('Chromium/Chrome не найден. Установите его локально или укажите --browser /путь/к/chromium.')


def private_profile(root, mode):
    # Separate persistent profiles preserve their own frozen order drafts,
    # but staff authentication never leaks into the guest terminal profile.
    root = Path(root).expanduser().absolute()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    profile = root / mode
    for path in (root,profile):
        if path == profile:
            path.mkdir(mode=0o700,exist_ok=True)
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode)&0o077:
            raise RuntimeError('Каталог профиля должен принадлежать пользователю, быть обычной папкой и иметь права 0700.')
    return profile


def command(binary, origin, mode, profile):
    return [binary, '--kiosk', '--no-first-run', '--no-default-browser-check',
            '--disable-background-networking', '--disable-sync',
            f'--user-data-dir={profile}', origin+MODES[mode]]


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=MODES)
    parser.add_argument('--server',default='http://127.0.0.1:5001')
    parser.add_argument('--browser',help='Путь к локальному Chromium/Chrome')
    parser.add_argument('--profiles',type=Path,default=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'restopark-kiosk')
    parser.add_argument('--wait-seconds',type=int,default=15)
    args=parser.parse_args(argv)
    if not 0<=args.wait_seconds<=120:
        parser.error('--wait-seconds: от 0 до 120')
    try:
        origin=local_origin(args.server)
        binary=browser_executable(args.browser)
        health_check(origin,args.wait_seconds)
        profile=private_profile(args.profiles,args.mode)
        return subprocess.run(command(binary,origin,args.mode,profile),check=False).returncode
    except (RuntimeError,ValueError,OSError) as exc:
        print(f'RestoPark kiosk: {exc}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
