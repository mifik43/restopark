"""Consistent protected SQLite backup, independent of RestoPark app imports.

Run before fetching any deletion of the historical tracked DB. The script
never changes the source or prints its content, and refuses an absent DB.
"""
import argparse
from contextlib import closing
import os
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime, timezone

def backup(source,folder):
    source=source.expanduser().resolve(strict=True)
    if not source.is_file():raise ValueError('Source database is not a regular file')
    folder=folder.expanduser().resolve()
    # Must be completely outside project tree; source is instance/restopark.db.
    project=source.parent.parent
    if folder==project or project in folder.parents:raise ValueError('Backup directory must be outside the project')
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    if folder.stat().st_mode & 0o077:raise ValueError('Backup directory must not be accessible to other users (chmod 700)')
    fd,tmp=tempfile.mkstemp(prefix='restopark-',suffix='.db.tmp',dir=folder)
    os.close(fd)
    destination=Path(tmp)
    final=folder/('restopark-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+destination.name.split('-')[-1].removesuffix('.db.tmp')+'.db')
    try:
        # URI read-only mode prevents a typo from creating a new empty database.
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as original, closing(sqlite3.connect(destination)) as target:
            original.backup(target)
            checks=target.execute('PRAGMA quick_check').fetchall()
            if checks!=[('ok',)]:raise ValueError('Backup failed SQLite quick_check')
        os.chmod(destination,0o600)
        # mkstemp provides a unique suffix; never overwrite another backup.
        os.link(destination,final)
        return final
    finally:
        destination.unlink(missing_ok=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=Path('instance/restopark.db'))
    parser.add_argument('--output-dir',type=Path,default=Path.home()/'restopark-backups')
    args=parser.parse_args()
    try:print('Verified SQLite backup:',backup(args.source,args.output_dir))
    except (ValueError,OSError,sqlite3.Error) as exc:raise SystemExit('Backup stopped: '+str(exc))
