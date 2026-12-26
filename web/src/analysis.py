import pandas as pd

from src.data_preprocessing import NOT_RECORDED

# most serious first. labels that aren't listed come after, by count
SEVERITY_ORDER = ['catastrophic', 'fatal', 'critical', 'hazardous', 'severe', 'high', 'major', 'serious',
                  'medium', 'moderate', 'low', 'minor', 'negligible']
MAX_ROWS = 10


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
        return label == NOT_RECORDED, rank, -counts[label], label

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
        'breakdowns': breakdowns,
        'severity_by': severity_by,
    }
