from datetime import date

from salik.calendar import load_calendar


def test_ref_calendar_loads_and_flags_estimates():
    cal = load_calendar()
    assert cal.is_ramadan(date(2026, 3, 1))
    assert cal.is_ramadan(date(2027, 2, 8)) and not cal.is_ramadan(date(2027, 3, 10))
    assert cal.is_holiday(date(2026, 12, 2)) and cal.is_holiday(date(2026, 12, 3))
    assert not cal.is_holiday(date(2026, 12, 4))
    assert cal.is_school_break(date(2026, 12, 14)) and cal.is_school_break(date(2027, 1, 3))
    assert not cal.is_school_break(date(2026, 12, 11)) and not cal.is_school_break(date(2027, 1, 4))
    assert cal.unverified_count() > 0  # 2027 moon-dependent dates are estimates


def test_normal_weeks():
    cal = load_calendar()
    assert cal.is_normal_week(date(2026, 9, 15)) and cal.is_normal_week(date(2026, 12, 13))
    assert not cal.is_normal_week(date(2026, 11, 30))  # holidays on 2 and 3 December
    assert not cal.is_normal_week(date(2026, 12, 15))  # winter break
    assert not cal.is_normal_week(date(2027, 2, 16))   # Ramadan


def test_stdlib_calendar_not_shadowed():
    import calendar as stdlib_calendar

    assert hasattr(stdlib_calendar, "monthrange")
