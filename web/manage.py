"""
Commands run on the server. Set ASMS_DATA and ASMS_URL as the running app has them.

    python web/manage.py invite "Organisation name"   a sign-up link for a new organisation's owner
    python web/manage.py reset someone@example.com    a link to choose a new password
    python web/manage.py backup /path/to/folder       save a copy of the database, keeping the last 14
"""
import gzip
import os
import shutil
import sqlite3
import sys
import time
from contextlib import closing

from run import app
from app import store

BACKUPS_KEPT = 14


def back_up(folder):
    """Saves a checked, compressed copy that is safe to take while the app is running."""
    os.umask(0o077)
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, time.strftime('asms-%Y%m%d-%H%M%S.db.gz', time.gmtime()))
    copy, packed = target + '.copy', target + '.part'
    try:
        with closing(store.connect(app.config['DATA_FOLDER'])) as db:
            db.execute('VACUUM INTO ?', (copy,))
        with closing(sqlite3.connect(copy)) as db:
            result = db.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok':
            sys.exit(f'The backup failed its check: {result}')
        with open(copy, 'rb') as source, gzip.open(packed, 'wb') as out:
            shutil.copyfileobj(source, out)
        os.replace(packed, target)
    finally:
        for leftover in (copy, packed):
            if os.path.exists(leftover):
                os.remove(leftover)
    saved = sorted(f for f in os.listdir(folder) if f.startswith('asms-') and f.endswith('.db.gz'))
    for old in saved[:-BACKUPS_KEPT]:
        os.remove(os.path.join(folder, old))
    return target


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('invite', 'reset', 'backup') or not sys.argv[2].strip():
        sys.exit(__doc__.strip())
    command, value = sys.argv[1], sys.argv[2].strip()
    if command == 'backup':
        print(back_up(value))
        return
    with app.app_context():
        if command == 'invite':
            token = store.create_link(store.create_organisation(value))
        else:
            user = store.get_user_by_email(value)
            if user is None:
                sys.exit(f'No account uses {value}.')
            token = store.create_link(user['organisation_id'], user['id'])
        print(f"{app.config['SITE_URL']}/join/{token}")
        print(f'Works once, for {store.LINK_DAYS} days.', file=sys.stderr)


if __name__ == '__main__':
    main()
