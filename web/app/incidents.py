import csv
import io
from datetime import date, timedelta

import pandas as pd
from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from src.analysis import analyse
from src.data_preprocessing import prepare_reports

from . import incident_store as store
from . import mail, risk
from .auth import owner_only, signed_in
from .store import get_members

incidents = Blueprint('incidents', __name__)

# suggestions, so reports of the same thing are counted together. staff can type their own
TYPES = ['Bird or wildlife strike', 'Runway incursion', 'Runway excursion', 'Ground collision', 'Hard landing',
         'Unstable approach', 'Loss of separation', 'Loss of communication', 'Engine failure', 'System failure',
         'Fuel', 'Smoke or fire', 'Turbulence', 'Ground handling', 'Foreign object debris', 'Injury', 'Security']


def field(name, limit):
    return ' '.join(request.form.get(name, '').split())[:limit]


def read_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def find(number):
    incident = store.get_incident(g.user['organisation_id'], number)
    if incident is None:
        abort(404, "This incident doesn't exist, or it has been deleted.")
    return incident


def find_open(number):
    incident = find(number)
    if incident['closed']:
        abort(400, 'This incident is closed. Reopen it to make changes.')
    return incident


def show(incident, error=None):
    return render_template('incident.html', incident=incident, actions=store.get_actions(incident),
                           events=store.get_events(incident), members=get_members(g.user['organisation_id']),
                           risk=risk, today=date.today().isoformat(), error=error), 400 if error else 200


# reporting, open to anyone with the organisation's link

@incidents.route('/report/<token>', methods=['GET', 'POST'])
def report(token):
    organisation = store.get_organisation_by_token(token)
    if organisation is None:
        abort(404, 'This reporting link no longer works. Ask your safety team for the current one.')
    # a day of slack, for places where it is already tomorrow
    latest = date.today() + timedelta(days=1)
    page = {'organisation': organisation, 'types': TYPES, 'latest': latest.isoformat()}
    if request.method == 'GET':
        return render_template('report.html', form={}, **page)

    happened = read_date(request.form.get('happened', ''))
    description = request.form.get('description', '').strip()
    error = None
    if happened is None or happened > latest or happened.year < 1950:
        error = 'Enter the date it happened. It can\'t be in the future.'
    elif not description:
        error = 'Describe what happened.'
    elif len(description) > 10000:
        error = 'Keep the description under 10,000 characters.'
    elif not field('type', 80) or not field('location', 120):
        error = 'Enter the type of event and where it happened.'
    if error:
        return render_template('report.html', form=request.form, error=error, **page), 400

    number = store.add_incident(organisation['id'], happened.isoformat(), field('type', 80),
                                field('location', 120), description, field('reporter', 120))
    if number is None:
        return render_template('report.html', form=request.form,
                               error='Too many reports have come in this hour. Try again later, '
                                     'or contact your safety team directly.', **page), 429
    mail.tell_about_incident(organisation['id'], number, field('type', 80), field('location', 120))
    return render_template('reported.html', organisation=organisation, number=number, token=token)


# managing, for the organisation's members

@incidents.route('/incidents')
@signed_in
def index():
    every = store.get_incidents(g.user['organisation_id'])
    closed = request.args.get('show') == 'closed'
    shown = [i for i in every if bool(i['closed']) == closed]
    if not closed:
        shown.sort(key=lambda i: risk.order(i['risk']))
    link = current_app.config['SITE_URL'] + url_for('incidents.report',
                                                    token=store.get_report_token(g.user['organisation_id']))
    return render_template('incidents.html', shown=shown, closed=closed, total=len(every),
                           closed_count=sum(bool(i['closed']) for i in every), link=link, risk=risk)


@incidents.route('/incidents/link', methods=['POST'])
@owner_only
def new_link():
    store.replace_report_token(g.user['organisation_id'])
    flash('Reporting link replaced. The old one no longer works.')
    return redirect(url_for('incidents.index'))


@incidents.route('/incidents/<int:number>')
@signed_in
def incident(number):
    return show(find(number))


@incidents.route('/incidents/<int:number>/risk', methods=['POST'])
@signed_in
def assess(number):
    incident = find_open(number)
    index = request.form.get('likelihood', '') + request.form.get('severity', '')
    if not risk.is_index(index):
        return show(incident, 'Choose both a likelihood and a severity.')
    if index != incident['risk']:
        store.set_risk(incident, g.user['email'], index, risk.get_level(index))
    return redirect(url_for('incidents.incident', number=number))


@incidents.route('/incidents/<int:number>/actions', methods=['POST'])
@signed_in
def add_action(number):
    incident = find_open(number)
    task, owner, due = field('task', 500), field('owner', 120), read_date(request.form.get('due', ''))
    if not task or not owner or due is None:
        return show(incident, 'An action needs a task, a person and a due date.')
    store.add_action(incident, g.user['email'], task, owner, due.isoformat())
    return redirect(url_for('incidents.incident', number=number))


@incidents.route('/incidents/<int:number>/actions/<int:action_id>', methods=['POST'])
@signed_in
def update_action(number, action_id):
    store.set_action_done(find_open(number), g.user['email'], action_id, request.form.get('done') == '1')
    return redirect(url_for('incidents.incident', number=number))


@incidents.route('/incidents/<int:number>/close', methods=['POST'])
@signed_in
def close(number):
    incident = find_open(number)
    note = field('note', 1000)
    level = risk.get_level(incident['risk'])
    if level is None:
        return show(incident, 'Assess the risk before closing this incident.')
    if level == 'Intolerable':
        return show(incident, "An intolerable risk can't be closed. Reduce it, then assess the risk again.")
    if not note:
        return show(incident, 'Say why this incident can be closed.')
    if not store.close(incident, g.user['email'], note):
        return show(incident, 'Finish the open actions before closing this incident.')
    flash('Incident closed.')
    return redirect(url_for('incidents.incident', number=number))


@incidents.route('/incidents/<int:number>/reopen', methods=['POST'])
@signed_in
def reopen(number):
    store.reopen(find(number), g.user['email'])
    return redirect(url_for('incidents.incident', number=number))


@incidents.route('/incidents/<int:number>/delete', methods=['POST'])
@owner_only
def delete(number):
    store.delete_incident(find(number))
    flash(f'Incident {number} deleted.')
    return redirect(url_for('incidents.index'))


@incidents.route('/actions')
@signed_in
def actions():
    return render_template('actions.html', actions=store.get_open_actions(g.user['organisation_id']), risk=risk)


# the same analysis as an uploaded file, and a file that can be uploaded or kept

@incidents.route('/incidents/analysis')
@signed_in
def analysis():
    rows = store.get_incidents(g.user['organisation_id'])
    if not rows:
        return redirect(url_for('incidents.index'))
    table = pd.DataFrame([{'number': str(r['number']), 'date': r['happened'], 'type': r['type'],
                           'location': r['location'], 'severity': risk.get_severity(r['risk'])} for r in rows])
    reports, quality = prepare_reports(table)
    return render_template('results.html', filename='Reported incidents', results=analyse(reports),
                           quality=quality, is_incidents=True)


def safe_cell(value):
    """Stops a spreadsheet from running text that someone typed as a formula."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


@incidents.route('/incidents.csv')
@signed_in
def export():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['number', 'incident_date', 'event_type', 'location', 'severity', 'risk_index', 'risk_level',
                     'status', 'description', 'reporter', 'reported_on', 'closed_on', 'open_actions'])
    for r in store.get_incidents(g.user['organisation_id']):
        writer.writerow(map(safe_cell, [
            r['number'], r['happened'], r['type'], r['location'], risk.get_severity(r['risk']), r['risk'],
            risk.get_level(r['risk']) or '', 'Closed' if r['closed'] else 'Open', r['description'], r['reporter'],
            r['reported_on'], r['closed_on'], r['open_actions']]))
    return Response('\ufeff' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=incidents.csv'})
