from datetime import date

from salik.calendar import load_calendar


def test_ref_calendar_loads_and_is_flagged_unverified():
    cal = load_calendar()
    assert cal.is_ramadan(date(2026, 3, 1))
    assert cal.is_ramadan(date(2027, 2, 8)) and not cal.is_ramadan(date(2027, 3, 10))
    assert cal.is_holiday(date(2026, 12, 2)) and cal.is_holiday(date(2026, 12, 3))
    assert not cal.is_holiday(date(2026, 12, 4))
    assert cal.unverified_count() == 4


def test_stdlib_calendar_not_shadowed():
    import calendar as stdlib_calendar

    assert hasattr(stdlib_calendar, "monthrange")
