# ASMS - Web App

Decided to take it to the next level by making it a web app that any aviation org can get to use to upload their safety reports and then use it to get proper safety analytics.

## running it
```bash
pip install -r web/requirements.txt
python web/run.py
```
then open http://127.0.0.1:5000. set `FLASK_DEBUG=1` while developing, never on a public server.

## accounts
people need an account to upload. each organisation only sees its own reports, and can delete them.

create an organisation and get a one-time sign-up link for its owner:
```bash
python web/manage.py invite "Organisation name"
```
owners invite their own team from the Team page. for a lost password, `python web/manage.py reset someone@example.com` prints a link to choose a new one.

settings, as environment variables:
- `ASMS_DATA`: folder for the database, which holds the accounts and saved reports. defaults to `web/instance`. back this up.
- `ASMS_URL`: the public address, such as `https://asms.nsisong.com`. used in links, and turns on https-only cookies.

## incidents
each organisation has a reporting link on its Incidents page. staff use it to report without an account, by name or anonymously.

signed-in members score the risk with the example matrix in ICAO Doc 9859 (4th edition, section 2.5), add corrective actions with a person and due date, and close the incident once the actions are done and the risk is not intolerable. every change is kept in the incident's history.

## email alerts
the safety team is emailed about new incidents, and once a day while actions are overdue. each person can turn this off on the Team page. it works with amazon ses, or any smtp service with starttls.

```bash
python web/manage.py email
```
asks for the smtp login, sends a test, and saves the login in the `ASMS_DATA` folder. nothing is emailed until this is done. then run `manage.py send` every minute and `manage.py remind` once a day.

## backups
```bash
python web/manage.py backup /path/to/folder
```
saves a checked copy while the app is running and keeps the last 14. run it daily.

with `ASMS_BACKUP_URL` set, each backup is also sent off the server to the cloudflare worker in `backup-worker/`, which stores it in a private r2 bucket and keeps 14 days. the server needs the upload token in `$ASMS_DATA/backup-token`; the worker only has its sha-256 hash. the worker can't read or delete backups, so download one from the cloudflare dashboard (r2, `asms-backups`) to restore it.

to restore: stop the app, then
```bash
gunzip -c asms-YYYYMMDD-HHMMSS.db.gz > "$ASMS_DATA/asms.db"
```
and start it again.

## what the csv needs
- a date column, such as `incident_date` or `date`.
- optional: severity (`severity`, `incident_severity`), type (`EventType`, `category`) and location (`location`, `airport`). each one you include gets its own breakdown.

if dates like 03/04/2024 could be read either way, they are read as day/month/year and the results page says so.

## tests
```bash
python -m unittest discover -s web/tests
```
