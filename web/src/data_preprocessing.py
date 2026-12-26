import re

import pandas as pd

NOT_RECORDED = 'Not recorded'

# headers we accept for each field, compared in lower case with only letters
COLUMN_NAMES = {
    'incident_date': ['incidentdate', 'date', 'eventdate', 'occurrencedate', 'dateofincident',
                      'dateofoccurrence', 'reportdate'],
    'severity': ['severity', 'incidentseverity', 'eventseverity', 'severitylevel'],
    'type': ['eventtype', 'incidenttype', 'occurrencetype', 'type', 'eventcategory',
             'incidentcategory', 'category'],
    'location': ['location', 'incidentlocation', 'eventlocation', 'airport', 'station', 'place'],
}

SLASH_DATE = re.compile(r'^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b')


class ReportError(ValueError):
    """A problem with the uploaded file, worded for the person who uploaded it."""


def find_columns(columns):
    """Matches the file's headers to our fields. Returns {field: header}."""
    by_key = {}
    for column in columns:
        by_key.setdefault(re.sub(r'[^a-z]', '', str(column).lower()), column)
    found = {}
    for field, names in COLUMN_NAMES.items():
        for name in names:
            if name in by_key:
                found[field] = by_key[name]
                break
    return found


def _to_dates(text, **options):
    return pd.to_datetime(text, errors='coerce', utc=True, **options).dt.tz_localize(None)


def parse_dates(text):
    """
    Parses a column of date text. Returns (dates, note).

    Dates like 03/04/2024 can be read two ways, so the whole column is read
    one way: the way that fits more of its rows, or day first on a tie.
    """
    dates = _to_dates(text, format='ISO8601')
    note = None

    slashed = dates.isna() & text.str.match(SLASH_DATE).fillna(False).astype(bool)
    if slashed.any():
        parts = text[slashed].str.extract(SLASH_DATE)
        normal = parts[0] + '/' + parts[1] + '/' + parts[2]
        day_first = _to_dates(normal, format='%d/%m/%Y')
        month_first = _to_dates(normal, format='%m/%d/%Y')
        use_month = month_first.notna().sum() > day_first.notna().sum()
        dates[slashed] = month_first if use_month else day_first
        order = 'month/day/year' if use_month else 'day/month/year'
        note = f'Dates such as {text[slashed].iloc[0]} were read as {order}.'

    # what is left is wording such as "10 Jan 2024"
    left = dates.isna() & text.notna() & ~slashed & text.str.contains('[A-Za-z]', na=False)
    if left.any():
        dates[left] = _to_dates(text[left], format='mixed')
    return dates, note


def tidy_labels(values):
    """Trims labels and joins ones that differ only in case or spacing."""
    text = values.fillna('').astype(str).str.split().str.join(' ')
    first_seen = {}
    for label in text:
        first_seen.setdefault(label.casefold(), label)
    return text.map(lambda label: first_seen[label.casefold()] or NOT_RECORDED)


def prepare_reports(df):
    """
    Turns an uploaded file into one row per incident, with a date and whichever
    of severity, type and location the file has.

    Returns (reports, quality). `quality` says what was left out and why.
    """
    columns = find_columns(df.columns)
    if 'incident_date' not in columns:
        raise ReportError('No date column was found. Name it "incident_date" or "date". '
                          f'This file has: {", ".join(map(str, df.columns))}.')

    rows = len(df)
    df = df.dropna(how='all')
    blank = rows - len(df)
    unique = df.drop_duplicates()

    dates, note = parse_dates(unique[columns['incident_date']].astype('object').where(
        unique[columns['incident_date']].notna()).astype('string').str.strip())
    reports = pd.DataFrame({'incident_date': dates})
    for field in ('severity', 'type', 'location'):
        if field in columns:
            reports[field] = tidy_labels(unique[columns[field]])
    dated = reports[reports['incident_date'].notna()].reset_index(drop=True)
    if dated.empty:
        raise ReportError(f'No usable dates were found in the "{columns["incident_date"]}" column. '
                          'Use dates such as 2024-01-31.')

    quality = {
        'rows': rows - blank,
        'duplicates': len(df) - len(unique),
        'undated': len(reports) - len(dated),
        'date_note': note,
        'missing': [f for f in ('severity', 'type', 'location') if f not in columns],
    }
    return dated, quality
