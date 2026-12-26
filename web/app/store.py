"""Everything the app keeps: organisations, people, sign-up links and saved reports."""
import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager

from flask import current_app, g
from werkzeug.security import generate_password_hash

LINK_DAYS = 7
MAX_FAILURES = 10
FAILURE_WINDOW = 15 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS organisations (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations(id),
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    is_owner INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
    token_hash TEXT PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations(id),
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS failures (email TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations(id),
    filename TEXT NOT NULL,
    uploaded INTEGER NOT NULL,
    incidents INTEGER NOT NULL,
    first TEXT NOT NULL,
    last TEXT NOT NULL,
    content BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS muted (user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS emails (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    queued INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS report_links (
    organisation_id INTEGER PRIMARY KEY REFERENCES organisations(id),
    token TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY,
    organisation_id INTEGER NOT NULL REFERENCES organisations(id),
    number INTEGER NOT NULL,
    reported INTEGER NOT NULL,
    happened TEXT NOT NULL,
    type TEXT NOT NULL,
    location TEXT NOT NULL,
    description TEXT NOT NULL,
    reporter TEXT NOT NULL,
    risk TEXT NOT NULL DEFAULT '',
    closed INTEGER,
    UNIQUE (organisation_id, number)
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY,
    incident_id INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    task TEXT NOT NULL,
    owner TEXT NOT NULL,
    due TEXT NOT NULL,
    done INTEGER
);
CREATE INDEX IF NOT EXISTS actions_by_incident ON actions (incident_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    incident_id INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    at INTEGER NOT NULL,
    who TEXT NOT NULL,
    what TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_incident ON events (incident_id);
CREATE INDEX IF NOT EXISTS reports_by_organisation ON reports (organisation_id, uploaded);
"""


def connect(folder):
    db = sqlite3.connect(os.path.join(folder, 'asms.db'), timeout=15, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    db.execute('PRAGMA secure_delete = ON')  # deleted reports are wiped, not just unlinked
    return db


def prepare(folder):
    """Creates the database when it's new. Returns the key that signs sessions."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.close(os.open(os.path.join(folder, 'asms.db'), os.O_CREAT, 0o600))
    with closing(connect(folder)) as db:
        db.executescript(SCHEMA)
        # INSERT OR IGNORE, so workers starting together agree on one key
        db.execute("INSERT OR IGNORE INTO settings VALUES ('secret_key', ?)", (secrets.token_hex(32),))
        return db.execute("SELECT value FROM settings WHERE name = 'secret_key'").fetchone()[0]


def get_db():
    if 'db' not in g:
        g.db = connect(current_app.config['DATA_FOLDER'])
    return g.db


def close_db(_error=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


@contextmanager
def transaction():
    db = get_db()
    db.execute('BEGIN IMMEDIATE')
    try:
        yield db
    except BaseException:
        db.execute('ROLLBACK')
        raise
    db.execute('COMMIT')


# people

def tidy_email(email):
    return email.strip().lower()


def get_user(user_id):
    return get_db().execute(
        'SELECT users.*, organisations.name AS organisation FROM users '
        'JOIN organisations ON organisations.id = organisation_id WHERE users.id = ?', (user_id,)).fetchone()


def get_user_by_email(email):
    return get_db().execute('SELECT * FROM users WHERE email = ?', (tidy_email(email),)).fetchone()


def get_members(organisation_id):
    return get_db().execute('SELECT id, email, is_owner FROM users WHERE organisation_id = ? '
                            'ORDER BY is_owner DESC, email', (organisation_id,)).fetchall()


def remove_member(organisation_id, user_id):
    """Removes a member. Owners can't be removed, so an organisation always has one."""
    return get_db().execute('DELETE FROM users WHERE id = ? AND organisation_id = ? AND is_owner = 0',
                            (user_id, organisation_id)).rowcount


def set_password(user_id, password):
    """Changes a password, and cancels any unused links that could change it again."""
    password_hash = generate_password_hash(password)
    with transaction() as db:
        db.execute('UPDATE users SET password_hash = ? WHERE id = ?', (password_hash, user_id))
        db.execute('DELETE FROM links WHERE user_id = ?', (user_id,))


# failed sign-ins

def too_many_failures(email):
    db = get_db()
    db.execute('DELETE FROM failures WHERE at < ?', (time.time() - FAILURE_WINDOW,))
    count = db.execute('SELECT COUNT(*) FROM failures WHERE email = ?', (tidy_email(email),)).fetchone()[0]
    return count >= MAX_FAILURES


def add_failure(email):
    get_db().execute('INSERT INTO failures VALUES (?, ?)', (tidy_email(email), int(time.time())))


def clear_failures(email):
    get_db().execute('DELETE FROM failures WHERE email = ?', (tidy_email(email),))


# one-time links, to join an organisation or to choose a new password

def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_organisation(name):
    return get_db().execute('INSERT INTO organisations (name) VALUES (?)', (name,)).lastrowid


def create_link(organisation_id, user_id=None):
    """Returns the token. Only its hash is kept, so a link can't be read back later."""
    token = secrets.token_urlsafe(32)
    db = get_db()
    db.execute('DELETE FROM links WHERE expires < ?', (time.time(),))
    db.execute('INSERT INTO links VALUES (?, ?, ?, ?)',
               (_hash(token), organisation_id, user_id, int(time.time()) + LINK_DAYS * 86400))
    return token


def get_link(token):
    return get_db().execute(
        'SELECT links.*, organisations.name AS organisation, users.email FROM links '
        'JOIN organisations ON organisations.id = links.organisation_id '
        'LEFT JOIN users ON users.id = links.user_id '
        'WHERE token_hash = ? AND expires > ?', (_hash(token), time.time())).fetchone()


def use_link(token, email, password):
    """
    Uses up a link: creates the account, or changes the password of the one it is for.
    Returns the user's id, or None when the link has been used or the email is taken.
    """
    password_hash = generate_password_hash(password)
    try:
        with transaction() as db:
            link = get_link(token)
            if link is None:
                return None
            db.execute('DELETE FROM links WHERE token_hash = ?', (link['token_hash'],))
            if link['user_id']:
                db.execute('UPDATE users SET password_hash = ? WHERE id = ?', (password_hash, link['user_id']))
                clear_failures(link['email'])
                return link['user_id']
            first = not get_members(link['organisation_id'])
            return db.execute('INSERT INTO users (organisation_id, email, password_hash, is_owner) '
                              'VALUES (?, ?, ?, ?)',
                              (link['organisation_id'], tidy_email(email), password_hash, first)).lastrowid
    except sqlite3.IntegrityError:
        return None


# saved reports. every query names the organisation, so one can't reach another's

def save_report(organisation_id, filename, content, results):
    report_id = uuid.uuid4().hex
    get_db().execute('INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                     (report_id, organisation_id, filename, int(time.time()), results['total'],
                      results['first'].date().isoformat(), results['last'].date().isoformat(), content))
    return report_id


def get_reports(organisation_id):
    return get_db().execute(
        "SELECT id, filename, incidents, date(uploaded, 'unixepoch') AS uploaded, first, last "
        'FROM reports WHERE organisation_id = ? ORDER BY reports.uploaded DESC, rowid DESC',
        (organisation_id,)).fetchall()


def get_report(organisation_id, report_id):
    return get_db().execute('SELECT * FROM reports WHERE organisation_id = ? AND id = ?',
                            (organisation_id, report_id)).fetchone()


def delete_report(organisation_id, report_id):
    return get_db().execute('DELETE FROM reports WHERE organisation_id = ? AND id = ?',
                            (organisation_id, report_id)).rowcount
