import pandas as pd

from src.data_preprocessing import ReportError


def load_data(source):
    """
    Loads a CSV, from a path or an open file, into a DataFrame, keeping every value as text.

    Raises ReportError, with a message for the user, when it can't be read.
    """
    # Excel saves CSVs as UTF-8 or, on older Windows setups, as cp1252
    for encoding in ('utf-8-sig', 'cp1252'):
        if hasattr(source, 'seek'):
            source.seek(0)
        try:
            return pd.read_csv(source, dtype=str, encoding=encoding)
        except UnicodeDecodeError:
            continue
        except pd.errors.EmptyDataError:
            raise ReportError('This file is empty.') from None
        except pd.errors.ParserError:
            break
    raise ReportError("This file couldn't be read as a CSV. Export it as CSV and try again.")
