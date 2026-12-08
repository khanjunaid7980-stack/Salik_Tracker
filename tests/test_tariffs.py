from datetime import date, datetime, timezone

import pytest

from salik.calendar import make_calendar
from salik.tariffs import day_type, tariff_aed, window
from tests.conftest import dubai

CASES = [
    ("Mon 08:00", (2026, 12, 7, 8, 0), 6),
    ("Mon 09:59", (2026, 12, 7, 9, 59), 6),
    ("Mon 10:00", (2026, 12, 7, 10, 0), 4),
    ("Mon 15:59", (2026, 12, 7, 15, 59), 4),
    ("Mon 16:00", (2026, 12, 7, 16, 0), 6),
    ("Mon 19:59", (2026, 12, 7, 19, 59), 6),
    ("Mon 20:00", (2026, 12, 7, 20, 0), 4),
    ("Mon 00:30", (2026, 12, 7, 0, 30), 4),
    ("Mon 01:00", (2026, 12, 7, 1, 0), 0),
    ("Mon 05:59", (2026, 12, 7, 5, 59), 0),
    ("Mon 06:00", (2026, 12, 7, 6, 0), 6),
    ("Sat 08:00", (2026, 12, 5, 8, 0), 6),
    ("Sun 08:00", (2026, 12, 6, 8, 0), 4),
    ("Sun 17:00", (2026, 12, 6, 17, 0), 4),
    ("Sun 03:00", (2026, 12, 6, 3, 0), 0),
    ("Sun 00:30", (2026, 12, 6, 0, 30), 4),
    ("Ramadan Mon 01:30", (2030, 1, 7, 1, 30), 4),
    ("Ramadan Mon 02:00", (2030, 1, 7, 2, 0), 0),
    ("Ramadan Mon 06:59", (2030, 1, 7, 6, 59), 0),
    ("Ramadan Mon 07:00", (2030, 1, 7, 7, 0), 4),
    ("Ramadan Mon 09:00", (2030, 1, 7, 9, 0), 6),
    ("Ramadan Mon 16:59", (2030, 1, 7, 16, 59), 6),
    ("Ramadan Mon 17:00", (2030, 1, 7, 17, 0), 4),
    ("Ramadan Sun 10:00", (2030, 1, 13, 10, 0), 4),
    ("Ramadan Sun 01:30", (2030, 1, 13, 1, 30), 4),
    ("Ramadan Sun 03:00", (2030, 1, 13, 3, 0), 0),
    ("Holiday Sun 08:00", (2030, 1, 27, 8, 0), 6),
    ("Holiday Sun 12:00", (2030, 1, 27, 12, 0), 4),
    ("V0 Mon 03:00", (2025, 1, 27, 3, 0), 4),
    ("V0 Mon 08:00", (2025, 1, 27, 8, 0), 4),
    ("V1 first day Fri 08:00", (2025, 1, 31, 8, 0), 6),
]


@pytest.mark.parametrize("label,args,expected", CASES, ids=[c[0] for c in CASES])
def test_tariff_boundaries(cal, label, args, expected):
    assert tariff_aed(dubai(*args), cal) == expected


def test_window_labels(cal):
    assert window(dubai(2026, 12, 7, 8), cal) == "peak"
    assert window(dubai(2026, 12, 7, 12), cal) == "offpeak"
    assert window(dubai(2026, 12, 7, 3), cal) == "free"


def test_day_types(cal):
    assert day_type(dubai(2026, 12, 7, 8), cal) == "mon_sat"
    assert day_type(dubai(2026, 12, 6, 8), cal) == "sunday"
    assert day_type(dubai(2030, 1, 27, 8), cal) == "holiday"
    assert day_type(dubai(2030, 1, 7, 8), cal) == "ramadan_mon_sat"
    assert day_type(dubai(2030, 1, 13, 8), cal) == "ramadan_sunday"


def test_ramadan_sunday_that_is_also_a_holiday_uses_ramadan_mon_sat():
    cal2 = make_calendar(
        ramadan=[(date(2030, 1, 7), date(2030, 1, 20))],
        holidays=[date(2030, 1, 13)],  # a Sunday inside Ramadan
    )
    assert day_type(dubai(2030, 1, 13, 10), cal2) == "ramadan_mon_sat"
    assert tariff_aed(dubai(2030, 1, 13, 10), cal2) == 6  # 09:00-17:00 peak


def test_holiday_on_weekday_is_normal_schedule(cal):
    cal2 = make_calendar(holidays=[date(2026, 12, 8)])  # a Tuesday
    assert tariff_aed(dubai(2026, 12, 8, 8), cal2) == 6


def test_timezone_conversion_and_naive_input(cal):
    utc_ts = datetime(2026, 12, 7, 4, 0, tzinfo=timezone.utc)  # 08:00 Dubai
    assert tariff_aed(utc_ts, cal) == 6
    assert tariff_aed(datetime(2026, 12, 7, 8, 0), cal) == 6  # naive = Dubai
    # 21:00 UTC Sunday is 01:00 Dubai Monday: free
    assert tariff_aed(datetime(2026, 12, 6, 21, 0, tzinfo=timezone.utc), cal) == 0
