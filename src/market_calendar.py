"""NSE trading-day calendar helpers.

Holiday dates come from the ``nse_holidays`` config list (``YYYY-MM-DD``).
Update that list whenever NSE publishes the next year's holiday calendar.
"""
from datetime import date, datetime
from typing import Iterable, Optional, Set, Union

DateLike = Union[date, datetime, str]


def to_date(value: DateLike) -> Optional[date]:
    """Best-effort conversion of a date/datetime/ISO string to ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def parse_holidays(values: Optional[Iterable[DateLike]]) -> Set[date]:
    """Parse a list of holiday entries, silently ignoring malformed ones."""
    holidays: Set[date] = set()
    for value in values or []:
        day = to_date(value)
        if day is not None:
            holidays.add(day)
    return holidays


def is_trading_day(
    day: Optional[DateLike] = None,
    holidays: Optional[Iterable[DateLike]] = None,
    skip_weekends: bool = True,
) -> bool:
    """Return True when ``day`` (default: today) is an NSE trading day."""
    target = to_date(day) if day is not None else date.today()
    if target is None:
        return True
    if skip_weekends and target.weekday() >= 5:
        return False
    return target not in parse_holidays(holidays)
