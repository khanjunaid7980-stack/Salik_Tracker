"""Versioned Salik tariff engine.

Amounts are Salik revenue per trip in AED, excluding VAT.

Schedules (Dubai local time, half-open ``[start, end)`` hour intervals):

* V0, before 2025-01-31: flat AED 4 at all hours (``verified: false``, source
  is the user's notes; only relevant for backtests before 2025).
* V1, from 2025-01-31: variable pricing, see the tables below.

Precedence for V1 (highest first): Ramadan, holiday/event, Sunday, Mon-Sat.
A holiday or event on any weekday, Sunday included, uses the Mon-Sat table.
On a Ramadan Sunday that is also a holiday, the Ramadan Mon-Sat table applies.
"""

from __future__ import annotations

from datetime import date, datetime

from salik.calendar import Calendar
from salik.config import DUBAI_TZ

V1_START = date(2025, 1, 31)

DAY_TYPES = ("mon_sat", "sunday", "holiday", "ramadan_mon_sat", "ramadan_sunday")

Table = tuple[tuple[int, int, int], ...]  # (start_hour, end_hour, aed)

_MON_SAT: Table = ((0, 1, 4), (1, 6, 0), (6, 10, 6), (10, 16, 4), (16, 20, 6), (20, 24, 4))
_SUNDAY: Table = ((0, 1, 4), (1, 6, 0), (6, 24, 4))
_RAMADAN_MON_SAT: Table = ((0, 2, 4), (2, 7, 0), (7, 9, 4), (9, 17, 6), (17, 24, 4))
_RAMADAN_SUNDAY: Table = ((0, 2, 4), (2, 7, 0), (7, 24, 4))

_V1_TABLES: dict[str, Table] = {
    "mon_sat": _MON_SAT,
    # A holiday uses the normal Mon-Sat schedule, whatever the weekday.
    "holiday": _MON_SAT,
    "sunday": _SUNDAY,
    "ramadan_mon_sat": _RAMADAN_MON_SAT,
    "ramadan_sunday": _RAMADAN_SUNDAY,
}

_WINDOW = {6: "peak", 4: "offpeak", 0: "free"}


def to_dubai(ts: datetime) -> datetime:
    """Return ``ts`` in Dubai time. Naive datetimes are taken as Dubai time."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=DUBAI_TZ)
    return ts.astimezone(DUBAI_TZ)


def day_type(ts: datetime, cal: Calendar) -> str:
    """Classify the Dubai calendar day of ``ts`` into one of ``DAY_TYPES``."""
    d = to_dubai(ts).date()
    sunday = d.weekday() == 6
    holiday = cal.is_holiday(d)
    if cal.is_ramadan(d):
        return "ramadan_sunday" if sunday and not holiday else "ramadan_mon_sat"
    if holiday:
        return "holiday"
    return "sunday" if sunday else "mon_sat"


def tariff_aed(ts: datetime, cal: Calendar) -> int:
    """Tariff in AED (6, 4 or 0) that applies at ``ts``."""
    t = to_dubai(ts)
    if t.date() < V1_START:
        return 4  # V0: flat AED 4, all hours
    table = _V1_TABLES[day_type(t, cal)]
    for start, end, aed in table:
        if start <= t.hour < end:
            return aed
    raise AssertionError(f"tariff table gap at hour {t.hour}")  # pragma: no cover


def window(ts: datetime, cal: Calendar) -> str:
    """Window label: ``peak`` (AED 6), ``offpeak`` (AED 4) or ``free`` (AED 0)."""
    return _WINDOW[tariff_aed(ts, cal)]
