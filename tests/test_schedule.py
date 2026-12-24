from calendar import monthrange
from datetime import timedelta

import pytest

from salik import schedule
from salik.calendar import load_calendar, make_calendar
from salik.gates import load_old_points, load_points
from tests.conftest import dubai

POINTS = load_points()


@pytest.mark.parametrize("hh,mm,busy,every", [
    (5, 45, True, None), (22, 0, True, None),
    (6, 0, True, 15), (9, 45, True, 15), (10, 0, True, 30), (16, 0, True, 15), (20, 0, True, 30),
    (6, 0, False, 30), (10, 0, False, 60), (19, 45, False, 30), (21, 0, False, 60),
])
def test_working_day_intervals(cal, hh, mm, busy, every):
    assert schedule.interval_minutes(dubai(2026, 12, 7, hh, mm), busy, cal) == every


def test_weekends_and_holidays_are_hourly_for_every_gate(cal):
    for day in (dubai(2026, 12, 12, 8), dubai(2026, 12, 13, 8), dubai(2030, 1, 27, 8)):
        assert schedule.interval_minutes(day, True, cal) == 60 == schedule.interval_minutes(day, False, cal)
    assert not schedule.old_points_due(dubai(2026, 12, 12, 17), cal)


def test_ramadan_moves_the_peak(cal):
    at = lambda hh: schedule.interval_minutes(dubai(2030, 1, 8, hh), True, cal)
    assert (at(8), at(9), at(16), at(17), at(19)) == (30, 15, 15, 30, 30)


def test_a_shared_stretch_is_recorded_for_all_its_points(cal):
    # 10:30: busy gates due, quiet ones not, but Jebel Ali d2 rides on Al Barsha's call
    ids = {p.point_id for p in schedule.due_points(dubai(2026, 12, 7, 10, 30), POINTS, cal)}
    assert "G04-d2" in ids and "G04-d1" not in ids and "G06-d1" not in ids


def month_total(year, month, cal):
    old = len(load_old_points())
    total, day = 0, dubai(year, month, 1, 0)
    for _ in range(monthrange(year, month)[1] * 96):
        due = schedule.due_points(day, POINTS, cal)
        total += len({p.poll_group or p.point_id for p in due})
        total += old if schedule.old_points_due(day, cal) else 0
        day += timedelta(minutes=15)
    return total


@pytest.mark.parametrize("year,month", [(2026, 12)] + [(2027, m) for m in range(1, 13)])
def test_every_month_fits_about_16000_calls(year, month):
    assert 12_000 < month_total(year, month, load_calendar()) <= 16_000


def test_heaviest_possible_month_leaves_room_below_the_soft_cap():
    assert month_total(2027, 3, make_calendar()) <= 16_000  # 31 days, 23 weekdays, no holidays
