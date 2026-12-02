import re
from datetime import date, datetime

_BOOL_TRUE = {"true", "yes", "1", "on", "y"}
_BOOL_FALSE = {"false", "no", "0", "off", "n"}

_DATE_FORMATS = [
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%m-%d-%Y",
    "%Y/%m/%d",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d %B %Y",
    "%d-%b-%Y",
]

_DATETIME_FORMATS = [
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
]

_CURRENCY_STRIP_RE = re.compile(r"[$€£¥₹,\s]")


def _try_bool(val: str) -> bool | None:
    v = val.strip().lower()
    if v in _BOOL_TRUE:
        return True
    if v in _BOOL_FALSE:
        return False
    return None


def _try_number(val: str) -> float | None:
    v = _CURRENCY_STRIP_RE.sub("", val.strip()).rstrip("%")
    try:
        return float(v)
    except ValueError:
        return None


def _try_date(val: str) -> date | None:
    v = val.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def _try_datetime(val: str) -> datetime | None:
    v = val.strip()
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            pass
    return None


def infer_field_type(values: list) -> str:
    """
    Infer the best field_type for a list of raw string values.
    All non-empty values must successfully parse for a type to be chosen.
    Returns one of: 'boolean', 'number', 'date', 'datetime', 'text'.
    """
    non_empty = [str(v) for v in values if v is not None and str(v).strip() != ""]
    if not non_empty:
        return "text"

    if all(_try_bool(v) is not None for v in non_empty):
        return "boolean"

    if all(_try_number(v) is not None for v in non_empty):
        return "number"

    if all(_try_datetime(v) is not None for v in non_empty):
        return "datetime"

    if all(_try_date(v) is not None for v in non_empty):
        return "date"

    return "text"


def coerce_value(val, field_type: str):
    """Coerce a raw string value to the appropriate Python type for storage."""
    if val is None or str(val).strip() == "":
        return None
    v = str(val)
    if field_type == "boolean":
        return _try_bool(v)
    if field_type == "number":
        return _try_number(v)
    if field_type == "datetime":
        return _try_datetime(v)
    if field_type == "date":
        # Accept plain dates and datetime-local strings (e.g. "2026-04-17T13:21") by taking the date part
        result = _try_date(v)
        if result is None:
            dt = _try_datetime(v)
            if dt is not None:
                result = dt.date()
        return result
    return val
