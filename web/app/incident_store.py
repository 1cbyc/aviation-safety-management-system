"""Incidents reported by staff, their corrective actions and their history."""
import secrets
import time

from .store import get_db, transaction

MAX_PER_HOUR = 60


# the link staff use to report. it doesn't need an account, so the token is what protects it

def get_report_token(organisation_id):
    db = get_db()
    db.execute('INSERT OR IGNORE INTO report_links VALUES (?, ?)', (organisation_id, secrets.token_urlsafe(16)))
    return db.execute('SELECT token FROM report_links WHERE organisation_id = ?', (organisation_id,)).fetchone()[0]


def replace_report_token(organisation_id):
    get_db().execute('INSERT OR REPLACE INTO report_links VALUES (?, ?)',
                     (organisation_id, secrets.token_urlsafe(16)))


def get_organisation_by_token(token):
    return get_db().execute('SELECT organisations.* FROM report_links '
                            'JOIN organisations ON organisations.id = organisation_id WHERE token = ?',
                            (token,)).fetchone()


# incidents. each is found by its organisation and its number there

def add_incident(organisation_id, happened, type, location, description, reporter):
    """Returns the new incident's number, or None when too many have come in this hour."""
    now = int(time.time())
    with transaction() as db:
        recent = db.execute('SELECT COUNT(*) FROM incidents WHERE organisation_id = ? AND reported > ?',
                            (organisation_id, now - 3600)).fetchone()[0]
        if recent >= MAX_PER_HOUR:
            return None
        number = db.execute('SELECT COALESCE(MAX(number), 0) + 1 FROM incidents WHERE organisation_id = ?',
                            (organisation_id,)).fetchone()[0]
        incident_id = db.execute(
            'INSERT INTO incidents (organisation_id, number, reported, happened, type, location, description, reporter) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (organisation_id, number, now, happened, type, location, description, reporter)).lastrowid
        add_event(incident_id, reporter or 'Anonymous', 'Reported the incident')
        return number


def get_incidents(organisation_id):
    return get_db().execute(
        "SELECT *, date(reported, 'unixepoch') AS reported_on, date(closed, 'unixepoch') AS closed_on, "
        '(SELECT COUNT(*) FROM actions WHERE incident_id = incidents.id AND done IS NULL) AS open_actions '
        'FROM incidents WHERE organisation_id = ? ORDER BY number DESC', (organisation_id,)).fetchall()


def get_incident(organisation_id, number):
    return get_db().execute(
        "SELECT *, date(reported, 'unixepoch') AS reported_on FROM incidents "
        'WHERE organisation_id = ? AND number = ?', (organisation_id, number)).fetchone()


def set_risk(incident, who, index, level):
    with transaction() as db:
        db.execute('UPDATE incidents SET risk = ? WHERE id = ?', (index, incident['id']))
        before = f" (was {incident['risk']})" if incident['risk'] else ''
        add_event(incident['id'], who, f'Assessed the risk as {index}, {level.lower()}{before}')


def close(incident, who, note):
    with transaction() as db:
        # checked again here, in case someone added an action in the meantime
        changed = db.execute(
            'UPDATE incidents SET closed = ? WHERE id = ? AND closed IS NULL '
            'AND NOT EXISTS (SELECT 1 FROM actions WHERE incident_id = incidents.id AND done IS NULL)',
            (int(time.time()), incident['id'])).rowcount
        if changed:
            add_event(incident['id'], who, f'Closed the incident: {note}')
        return changed


def reopen(incident, who):
    with transaction() as db:
        if db.execute('UPDATE incidents SET closed = NULL WHERE id = ? AND closed IS NOT NULL',
                      (incident['id'],)).rowcount:
            add_event(incident['id'], who, 'Reopened the incident')


def delete_incident(incident):
    get_db().execute('DELETE FROM incidents WHERE id = ?', (incident['id'],))


# corrective actions

def add_action(incident, who, task, owner, due):
    with transaction() as db:
        db.execute('INSERT INTO actions (incident_id, task, owner, due) VALUES (?, ?, ?, ?)',
                   (incident['id'], task, owner, due))
        add_event(incident['id'], who, f'Added an action for {owner}, due {due}: {task}')


def set_action_done(incident, who, action_id, done):
    """Marks an action done or not done. Returns whether anything changed."""
    with transaction() as db:
        changed = db.execute('UPDATE actions SET done = ? WHERE id = ? AND incident_id = ? AND (done IS NULL) = ?',
                             (int(time.time()) if done else None, action_id, incident['id'], done)).rowcount
        if changed:
            task = db.execute('SELECT task FROM actions WHERE id = ?', (action_id,)).fetchone()[0]
            add_event(incident['id'], who, f"Marked an action {'done' if done else 'not done'}: {task}")
        return changed


def get_actions(incident):
    return get_db().execute(
        "SELECT *, date(done, 'unixepoch') AS done_on, done IS NULL AND due < date('now') AS overdue "
        'FROM actions WHERE incident_id = ? ORDER BY done IS NOT NULL, due', (incident['id'],)).fetchall()


def get_open_actions(organisation_id):
    return get_db().execute(
        "SELECT actions.*, incidents.number, incidents.risk, due < date('now') AS overdue FROM actions "
        'JOIN incidents ON incidents.id = incident_id '
        'WHERE organisation_id = ? AND done IS NULL ORDER BY due, actions.id', (organisation_id,)).fetchall()


# history

def add_event(incident_id, who, what):
    get_db().execute('INSERT INTO events (incident_id, at, who, what) VALUES (?, ?, ?, ?)',
                     (incident_id, int(time.time()), who, what))


def get_events(incident):
    return get_db().execute("SELECT *, strftime('%Y-%m-%d %H:%M', at, 'unixepoch') AS time FROM events "
                            'WHERE incident_id = ? ORDER BY id DESC', (incident['id'],)).fetchall()
