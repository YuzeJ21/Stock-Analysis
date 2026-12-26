"""US equity session dates and completed price checks for local holding comparisons."""
from datetime import datetime, time, timedelta

from src.holdings_events import _MARKET

# Full-day US equity closures. Early closes still count. See the dated NYSE Group
# schedules and the one-off 2025-01-09 closure linked in the portfolio guide.
_CLOSED = {
    2025: {101, 109, 120, 217, 418, 526, 619, 704, 901, 1127, 1225},
    2026: {101, 119, 216, 403, 525, 619, 703, 907, 1126, 1225},
    2027: {101, 118, 215, 326, 531, 618, 705, 906, 1125, 1224},
    2028: {117, 221, 414, 529, 619, 704, 904, 1123, 1225},
    2029: {101, 115, 219, 330, 528, 619, 704, 903, 1122, 1225},
}
_EARLY = {"2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24", "2027-11-26",
          "2028-07-03", "2028-11-24", "2029-07-03", "2029-11-23", "2029-12-24"}


def supported_year(day):
    return day.year in _CLOSED


def trading_day(day):
    return supported_year(day) and day.weekday() < 5 and day.month * 100 + day.day not in _CLOSED[day.year]


def adjacent_session(day, step):
    if step not in (-1, 1):
        raise ValueError("Choose the previous or next trading session.")
    while True:
        day += timedelta(days=step)
        if day.year not in _CLOSED:
            return None
        if trading_day(day):
            return day


def close_time(day):
    return datetime.combine(day, time(13 if str(day) in _EARLY else 16), tzinfo=_MARKET)


def observed_close(day, observed, cutoff):
    """A regular close must already have occurred when its source was observed."""
    return bool(day and observed and trading_day(day) and close_time(day) <= observed <= cutoff)


def trailing_sessions(day, count):
    if not day or not trading_day(day):
        return ()
    dates = [str(day)]
    while len(dates) < count:
        day = adjacent_session(day, -1)
        if not day:
            return ()
        dates.append(str(day))
    return tuple(reversed(dates))


def matches_dates(series, stamps):
    return series is not None and tuple(series.loc[stamps[0]:stamps[-1]].index) == stamps
