"""When each point is polled. All times are Dubai time.

* Nothing before 06:00 or from 22:00.
* Weekends (Sat, Sun) and public holidays: every point hourly.
* Working days, busy gates: every 15 minutes at peak, every 30 minutes otherwise.
* Working days, other gates: every 30 minutes at peak, hourly otherwise.
* Peak is 06-10 and 16-20; in Ramadan it is 09-17.
* The old 8 points (separate series): every 30 minutes, working days, 16-20.
"""

from __future__ import annotations

from datetime import date, datetime

from salik.calendar import Calendar
from salik.gates import Point
from salik.tariffs import to_dubai

OPEN_HOUR, CLOSE_HOUR = 6, 22
PEAKS = ((6, 10), (16, 20))
RAMADAN_PEAKS = ((9, 17),)


def is_working_day(day: date, cal: Calendar) -> bool:
    return day.weekday() < 5 and not cal.is_holiday(day)


def interval_minutes(slot: datetime, busy: bool, cal: Calendar) -> int | None:
    """Minutes between polls for a gate point at ``slot``, or None outside collection hours."""
    t = to_dubai(slot)
    if not OPEN_HOUR <= t.hour < CLOSE_HOUR:
        return None
    if not is_working_day(t.date(), cal):
        return 60
    peaks = RAMADAN_PEAKS if cal.is_ramadan(t.date()) else PEAKS
    peak = any(a <= t.hour < b for a, b in peaks)
    if busy:
        return 15 if peak else 30
    return 30 if peak else 60


def due_points(slot: datetime, points: list[Point], cal: Calendar) -> list[Point]:
    """Gate points to record at ``slot``.

    A shared road stretch (``poll_group``) is polled once, so when any of its points is due the
    others are recorded too: the copy costs no call.
    """
    minute = to_dubai(slot).minute
    due = []
    for p in points:
        every = interval_minutes(slot, p.busy, cal)
        if every is not None and minute % every == 0:
            due.append(p)
    ids = {p.point_id for p in due}
    groups = {p.poll_group for p in due if p.poll_group}
    return [p for p in points if p.point_id in ids or p.poll_group in groups]


def old_points_due(slot: datetime, cal: Calendar) -> bool:
    t = to_dubai(slot)
    return is_working_day(t.date(), cal) and 16 <= t.hour < 20 and t.minute % 30 == 0
