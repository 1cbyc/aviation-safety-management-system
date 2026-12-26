"""Email alerts, sent through Amazon SES or any other SMTP service.

Emails are queued by the app and sent by `manage.py send`, which runs every minute, so a slow
or broken mail service never gets in the way of someone reporting an incident.
"""
import json
import os
import smtplib
import ssl
import time
from email.message import EmailMessage

from flask import current_app

from .store import get_db

KEEP_TRYING = 2 * 86400


def settings_path():
    return os.path.join(current_app.config['DATA_FOLDER'], 'email.json')


def get_settings():
    """The mail login, or None until `manage.py email` has been run."""
    try:
        with open(settings_path()) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save_settings(settings):
    path = settings_path()
    with os.fdopen(os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as f:
        json.dump(settings, f)
    os.replace(path + '.new', path)


def connect(settings):
    server = smtplib.SMTP(settings['host'], settings['port'], timeout=20)
    try:
        server.starttls(context=ssl.create_default_context())
        server.login(settings['username'], settings['password'])
    except BaseException:
        server.close()
        raise
    return server


def send_one(server, settings, address, subject, body):
    message = EmailMessage()
    message['From'] = f"ASMS <{settings['sender']}>"
    message['To'] = address
    message['Subject'] = subject
    message['Auto-Submitted'] = 'auto-generated'
    message.set_content(body)
    server.send_message(message)


def queue(organisation_id, subject, body):
    """Queues an email to each member who wants alerts. Does nothing until email is set up."""
    if get_settings() is None:
        return 0
    subject = ' '.join(subject.split())
    body += (f"\n\nYou get these because you're on the safety team. "
             f"Turn them off at {current_app.config['SITE_URL']}/team\n")
    return get_db().execute(
        'INSERT INTO emails (user_id, subject, body, queued) SELECT id, ?, ?, ? FROM users '
        'WHERE organisation_id = ? AND id NOT IN (SELECT user_id FROM muted)',
        (subject, body, int(time.time()), organisation_id)).rowcount


def send_queued():
    """Sends what is waiting. Returns (sent, problems). Temporary failures are tried again next time."""
    db = get_db()
    db.execute('DELETE FROM emails WHERE queued < ?', (time.time() - KEEP_TRYING,))
    waiting = db.execute('SELECT emails.*, users.email FROM emails JOIN users ON users.id = user_id '
                         'ORDER BY emails.id LIMIT 200').fetchall()
    settings = get_settings()
    if not waiting or settings is None:
        return 0, []
    sent, problems = 0, []
    server = connect(settings)
    try:
        for row in waiting:
            try:
                send_one(server, settings, row['email'], row['subject'], row['body'])
            except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError) as e:
                codes = [c for c, _ in e.recipients.values()] if hasattr(e, 'recipients') else [e.smtp_code]
                problems.append(f"{row['subject']}: {e}")
                if min(codes) < 500:
                    continue  # a temporary refusal, so it stays queued
                db.execute('DELETE FROM emails WHERE id = ?', (row['id'],))
                continue
            db.execute('DELETE FROM emails WHERE id = ?', (row['id'],))
            sent += 1
    finally:
        server.close()
    return sent, problems


# who gets them

def wants_alerts(user_id):
    return get_db().execute('SELECT 1 FROM muted WHERE user_id = ?', (user_id,)).fetchone() is None


def set_alerts(user_id, on):
    get_db().execute('DELETE FROM muted WHERE user_id = ?' if on else 'INSERT OR IGNORE INTO muted VALUES (?)',
                     (user_id,))


# what they say. the description and the reporter's name stay out, since email isn't private

def tell_about_incident(organisation_id, number, type, location):
    queue(organisation_id, f'New incident {number}: {type}',
          f"{type} at {location} has been reported.\n\n"
          f"Read it and assess the risk:\n{current_app.config['SITE_URL']}/incidents/{number}")


def remind_about_actions():
    """Queues one email for each organisation that has overdue actions."""
    rows = get_db().execute(
        "SELECT organisation_id, number, task, owner, due FROM actions JOIN incidents ON incidents.id = incident_id "
        "WHERE done IS NULL AND due < date('now') ORDER BY organisation_id, due, actions.id").fetchall()
    queued = 0
    for organisation_id in sorted({r['organisation_id'] for r in rows}):
        late = [r for r in rows if r['organisation_id'] == organisation_id]
        count = f"{len(late)} overdue action{'' if len(late) == 1 else 's'}"
        lines = [f"- {r['task']}\n  {r['owner']}, due {r['due']}, incident {r['number']}" for r in late[:30]]
        if len(late) > 30:
            lines.append(f'and {len(late) - 30} more')
        queued += queue(organisation_id, count, '\n'.join(lines)
                        + f"\n\nSee them all:\n{current_app.config['SITE_URL']}/actions")
    return queued
