"""The example risk matrix from ICAO Doc 9859, 4th edition, section 2.5 (tables 1 to 4)."""

LIKELIHOODS = {
    5: ('Frequent', 'likely to happen many times'),
    4: ('Occasional', 'likely to happen sometimes'),
    3: ('Remote', 'unlikely, but possible'),
    2: ('Improbable', 'very unlikely, not known to have happened'),
    1: ('Extremely improbable', 'almost inconceivable'),
}
SEVERITIES = {
    'A': ('Catastrophic', 'deaths, aircraft or equipment destroyed'),
    'B': ('Hazardous', 'serious injury, major damage, large loss of safety margin'),
    'C': ('Major', 'injury, serious incident, significant loss of safety margin'),
    'D': ('Minor', 'nuisance, operating limits, minor incident'),
    'E': ('Negligible', 'few consequences'),
}
INTOLERABLE = {'5A', '5B', '5C', '4A', '4B', '3A'}
ACCEPTABLE = {'3E', '2D', '2E', '1B', '1C', '1D', '1E'}


def get_level(index):
    """'Intolerable', 'Tolerable' or 'Acceptable' for an index such as '4B'. None when not assessed."""
    if not index:
        return None
    if index in INTOLERABLE:
        return 'Intolerable'
    return 'Acceptable' if index in ACCEPTABLE else 'Tolerable'


def is_index(index):
    return len(index) == 2 and index[0] in '12345' and index[1] in SEVERITIES


def get_severity(index):
    return SEVERITIES[index[1]][0] if index else ''


def order(index):
    """Sorts the most pressing first: not assessed, then by level, then by index."""
    level = [None, 'Intolerable', 'Tolerable', 'Acceptable'].index(get_level(index))
    return level, index[1] if index else '', -int(index[0]) if index else 0
