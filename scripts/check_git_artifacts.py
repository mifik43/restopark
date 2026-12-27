"""Reject runtime/sensitive file names from the full Git tree (not checkout)."""
import argparse
import subprocess
from pathlib import PurePosixPath


def forbidden(path):
    parts=PurePosixPath(path.casefold()).parts
    if not parts:return False
    name=parts[-1]
    if any(p in ('__pycache__','instance','node_modules','uploads') for p in parts):
        return True
    if name.startswith('.env') and name!='.env.example':
        return True
    if name=='cameras_config.py':
        return True
    return name.endswith(('.db','.sqlite','.sqlite3','.db-wal','.db-shm','.sqlite-wal','.sqlite-shm',
                          '.sqlite3-wal','.sqlite3-shm','.dump','.log','.bak','.pyc','.pyo','.pem','.key','.p12','.pfx'))


def check(ref):
    # Sparse checkouts still expose all names in the commit's tree; no blob
    # is downloaded/read, particularly not a database or credentials file.
    names=subprocess.check_output(['git','ls-tree','-r','--name-only','-z',ref]).split(b'\0')
    return [p.decode('utf-8','surrogateescape') for p in names if p and forbidden(p.decode('utf-8','surrogateescape'))]


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--ref',default='HEAD')
    args=parser.parse_args()
    blocked=check(args.ref)
    if blocked:
        print('Forbidden runtime/credential artifact paths:',len(blocked))
        for p in blocked:print(repr(p))
        raise SystemExit(1)
    print('Git tree artifact gate: passed')
