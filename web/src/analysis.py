import pandas as pd

from src.data_preprocessing import NOT_RECORDED

# most serious first. labels that aren't listed come after, by count
SEVERITY_ORDER = ['catastrophic', 'fatal', 'critical', 'hazardous', 'severe', 'high', 'major', 'serious',
                  'medium', 'moderate', 'low', 'minor', 'negligible']
MAX_ROWS = 10

# the colour class each severity gets in the charts. other labels share the "other" shades
SEVERITY_TONES = {
    'catastrophic': 'sev-1', 'fatal': 'sev-1', 'critical': 'sev-2', 'hazardous': 'sev-2',
    'severe': 'sev-3', 'high': 'sev-3', 'major': 'sev-4', 'serious': 'sev-4',
    'medium': 'sev-5', 'moderate': 'sev-5', 'low': 'sev-6', 'minor': 'sev-6', 'negligible': 'sev-7',
}
OTHER_TONES = ['other-1', 'other-2', 'other-3', 'other-4', 'other-5']


def get_safety_trends(reports):
    """Counts incidents per month, with 0 for months that had none."""
    months = reports['incident_date'].dt.to_period('M')
    counts = months.value_counts()
    return counts.reindex(pd.period_range(months.min(), months.max(), freq='M'), fill_value=0)


def get_breakdown(reports, field):
    """Counts incidents for each value of a field, as rows of label, count and percent."""
    counts = reports[field].value_counts()

    def order(label):
        rank = len(SEVERITY_ORDER)
        if field == 'severity' and label.lower() in SEVERITY_ORDER:
            rank = SEVERITY_ORDER.index(label.lower())
        # letter or number scales, such as A to E, keep their own order
        scale = label if field == 'severity' and len(label) == 1 else ''
        return label == NOT_RECORDED, rank, scale, -counts[label], label

    return [{'label': label, 'count': int(counts[label]), 'percent': 100 * counts[label] / len(reports)}
            for label in sorted(counts.index, key=order)]


def get_severity_by(reports, field):
    """Counts each severity within each value of a field, busiest values first."""
    severities = [row['label'] for row in get_breakdown(reports, 'severity')]
    table = pd.crosstab(reports[field], reports['severity'])
    rows = [{'label': row['label'], 'total': row['count'],
             'counts': [int(table.at[row['label'], s]) for s in severities]}
            for row in get_breakdown(reports, field)]
    return {'severities': severities, 'rows': rows[:MAX_ROWS], 'hidden': max(0, len(rows) - MAX_ROWS)}


def get_monthly(reports, trends):
    """Splits each month's count by severity, most serious first, for the chart."""
    severities = [row['label'] for row in get_breakdown(reports, 'severity')] if 'severity' in reports else []
    months = reports['incident_date'].dt.to_period('M')
    table = pd.crosstab(months, reports['severity']) if severities else None
    return [{'month': month, 'total': int(total),
             'counts': [int(table.at[month, s]) if month in table.index else 0 for s in severities]}
            for month, total in trends.items()]


def get_tones(labels):
    """Picks a chart colour class for each severity label."""
    tones, others = {}, 0
    for label in labels:
        if label == NOT_RECORDED:
            tones[label] = 'none'
        elif label.lower() in SEVERITY_TONES:
            tones[label] = SEVERITY_TONES[label.lower()]
        else:
            tones[label] = OTHER_TONES[others % len(OTHER_TONES)]
            others += 1
    return tones


def analyse(reports):
    """Everything the results page shows."""
    trends = get_safety_trends(reports)
    breakdowns = {}
    for field in ('severity', 'type', 'location'):
        if field in reports:
            rows = get_breakdown(reports, field)
            shown = rows if field == 'severity' else rows[:MAX_ROWS]
            breakdowns[field] = {'rows': shown, 'hidden': len(rows) - len(shown)}
    severity_by = {}
    if 'severity' in reports:
        severity_by = {f: get_severity_by(reports, f) for f in ('type', 'location') if f in reports}
    return {
        'total': len(reports),
        'first': reports['incident_date'].min(),
        'last': reports['incident_date'].max(),
        'busiest': [str(m.strftime('%B %Y')) for m in trends.index[trends == trends.max()]],
        'busiest_count': int(trends.max()),
        'trends': trends,
        'monthly': get_monthly(reports, trends),
        'tones': get_tones([row['label'] for row in breakdowns['severity']['rows']] if 'severity' in breakdowns else []),
        'breakdowns': breakdowns,
        'severity_by': severity_by,
    }
