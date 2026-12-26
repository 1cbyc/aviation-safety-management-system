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

## what the csv needs
- a date column, such as `incident_date` or `date`.
- optional: severity (`severity`, `incident_severity`), type (`EventType`, `category`) and location (`location`, `airport`). each one you include gets its own breakdown.

if dates like 03/04/2024 could be read either way, they are read as day/month/year and the results page says so.

## tests
```bash
python -m unittest discover -s web/tests
```
