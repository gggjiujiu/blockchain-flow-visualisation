"""UTC time helpers shared by the engine and its command lines.

Block timestamps are seconds since the epoch; query windows are given as
UTC dates. Both conversions live here so every module agrees on what a
window covers and on how a timestamp is printed.
"""

from datetime import date, datetime, timedelta, timezone


def midnight_utc(day: date) -> int:
    """Timestamp of the day's UTC midnight, the instant the day begins."""
    return int(datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc).timestamp())


def utc_day(timestamp: int) -> str:
    """The UTC date a timestamp falls on, as 2009-01-09."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()


def utc_time(timestamp: int) -> str:
    """The UTC date and time a timestamp falls on, as 2009-01-09 14:22:03."""
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def window_end_bound(end: date | None) -> int | None:
    """The exclusive upper bound of a window ending on `end`. The end date
    counts as part of the window, so the bound is the following midnight.
    None passes through, meaning the window runs to the end of the data."""
    return midnight_utc(end + timedelta(days=1)) if end is not None else None


def window_bounds(start: date, end: date | None) -> tuple[int, int | None]:
    """Both bounds of a query window given as dates: the start date's
    midnight, and window_end_bound's exclusive upper bound."""
    return midnight_utc(start), window_end_bound(end)
