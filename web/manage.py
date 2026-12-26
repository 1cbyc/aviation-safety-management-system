"""
Commands run on the server. Set ASMS_DATA and ASMS_URL as the running app has them.

    python web/manage.py invite "Organisation name"   a sign-up link for a new organisation's owner
    python web/manage.py reset someone@example.com    a link to choose a new password
    python web/manage.py backup /path/to/folder       save a copy of the database, keeping the last 14
    python web/manage.py email                        set up email alerts and send a test
    python web/manage.py send                         send queued emails. run every minute
    python web/manage.py remind                       queue reminders about overdue actions. run daily
"""
import getpass
import gzip
import hashlib
import json
import os
import shutil
import smtplib
import sqlite3
import sys
import time
import urllib.request
from contextlib import closing

from run import app
from app import mail, store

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


def upload(path):
    """Sends a backup off the server, to the Worker in backup-worker/."""
    with open(os.path.join(app.config['DATA_FOLDER'], 'backup-token')) as f:
        token = f.read().strip()
    with open(path, 'rb') as f:
        content = f.read()
    request = urllib.request.Request(
        f"{os.environ['ASMS_BACKUP_URL'].rstrip('/')}/{os.path.basename(path)}", data=content, method='PUT',
        headers={'Authorization': f'Bearer {token}', 'X-SHA256': hashlib.sha256(content).hexdigest(),
                 'Content-Type': 'application/gzip', 'User-Agent': 'asms-backup'})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            size = json.load(response)['size']
    except OSError as e:
        sys.exit(f'Saved here, but the off-server copy failed: {e}')
    if size != len(content):
        sys.exit(f'The off-server copy is {size} bytes, not {len(content)}.')


def set_up_email():
    """Asks for the mail login, and saves it only once a test email has gone out."""
    def ask(question, default):
        return input(f'{question} [{default}]: ').strip() or default

    settings = {
        'host': ask('Mail server', 'email-smtp.eu-west-2.amazonaws.com'),
        'port': int(ask('Port', '587')),
        'sender': ask('Send from', 'asms@nsisong.com'),
        'username': input('SMTP username: ').strip(),
        'password': getpass.getpass('SMTP password (hidden as you type): ').strip(),
    }
    address = input('Send a test to: ').strip()
    try:
        server = mail.connect(settings)
        try:
            mail.send_one(server, settings, address, 'ASMS email alerts work',
                          f"This is a test from {app.config['SITE_URL']}.")
        finally:
            server.close()
    except (OSError, smtplib.SMTPException) as e:
        sys.exit(f'The test failed, so nothing was saved: {e}')
    mail.save_settings(settings)
    print('Test sent. Email alerts are on.')


def main():
    if sys.argv[1:] in (['email'], ['send'], ['remind']):
        with app.app_context():
            if sys.argv[1] == 'email':
                set_up_email()
            elif sys.argv[1] == 'remind':
                print(f'Queued {mail.remind_about_actions()}')
            else:
                try:
                    sent, problems = mail.send_queued()
                except (OSError, smtplib.SMTPException) as e:
                    sys.exit(f'Could not send, will try again: {e}')
                if sent:
                    print(f'Sent {sent}')
                if problems:
                    sys.exit('Refused: ' + '; '.join(problems))
        return
    if len(sys.argv) != 3 or sys.argv[1] not in ('invite', 'reset', 'backup') or not sys.argv[2].strip():
        sys.exit(__doc__.strip())
    command, value = sys.argv[1], sys.argv[2].strip()
    if command == 'backup':
        path = back_up(value)
        print(path)
        if os.environ.get('ASMS_BACKUP_URL'):
            upload(path)
            print('Copied off the server')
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
