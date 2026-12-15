from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from salik.config import DUBAI_TZ
from salik.features import compute_features, expected_slot_counts

CFG = {"r_threshold": 0.7, "coverage_min": 0.6, "weight_present_min": 0.6}
DAY = date(2026, 12, 7)  # Monday, normal Mon-Sat: peak 06-10 and 16-20 = 32 slots, offpeak 00-01,10-16,20-24 = 44


def rows(point, day, hours, speeds, ff=100.0, cur_tt=None, ff_tt=None, error=""):
    """One row per 15-min slot starting at ``hours`` (list of (hour, minute)), speeds cycling."""
    out = []
    for i, (h, m) in enumerate(hours):
        t = datetime(day.year, day.month, day.day, h, m, tzinfo=DUBAI_TZ)
        sp = speeds[i % len(speeds)]
        out.append({"point_id": point, "gate_id": point[:3], "slot_dubai": t.isoformat(),
                    "current_speed_kmph": sp, "freeflow_speed_kmph": ff, "current_tt_s": cur_tt,
                    "freeflow_tt_s": ff_tt, "road_closure": 0, "error": error})
    return out


def slots(start_h, n):
    """n consecutive 15-minute (hour, minute) slots from start_h:00."""
    t = datetime(2000, 1, 1, start_h)
    return [((t + timedelta(minutes=15 * i)).hour, (t + timedelta(minutes=15 * i)).minute) for i in range(n)]


def peak_slots(n):
    """First n of the 32 Mon-Sat peak slots (06:00-10:00 then 16:00-20:00)."""
    return (slots(6, 16) + slots(16, 16))[:n]


def test_expected_slot_counts(cal):
    assert expected_slot_counts(DAY, cal) == {"peak": 32, "offpeak": 44, "free": 20}
    # Ramadan Monday: peak 09-17 = 32, free 02-07 = 20
    assert expected_slot_counts(date(2030, 1, 7), cal) == {"peak": 32, "offpeak": 44, "free": 20}
    assert expected_slot_counts(date(2026, 12, 6), cal)["peak"] == 0  # Sunday has no peak


def test_threshold_counting_by_hand(cal):
    # 20 of 32 peak slots observed (62.5% >= 60%): 8 slots at r=0.5 (<0.7), 12 at r=0.9, r=0.7 exactly is NOT congested
    sp = [50.0] * 8 + [90.0] * 11 + [70.0]
    raw = pd.DataFrame(rows("G01-d1", DAY, peak_slots(20), sp))
    f = compute_features(raw, cal, CFG)
    p = f[f["window"] == "peak"].iloc[0]
    assert p["expected_slots"] == 32 and p["observed_slots"] == 20
    assert p["coverage"] == 20 / 32
    assert p["congested_minutes"] == 8 * 15  # not scaled up for the 12 missing slots
    assert np.isclose(p["mean_r"], (8 * 0.5 + 11 * 0.9 + 0.7) / 20)


def test_coverage_gate_sets_nan(cal):
    raw = pd.DataFrame(rows("G01-d1", DAY, peak_slots(19), [50.0]))  # 19/32 = 0.594 < 0.6
    p = compute_features(raw, cal, CFG).query("window == 'peak'").iloc[0]
    assert p["observed_slots"] == 19
    assert np.isnan(p["congested_minutes"]) and np.isnan(p["mean_r"]) and np.isnan(p["mean_tti"])


def test_invalid_rows_not_observed_and_r_capped(cal):
    good = rows("G01-d1", DAY, peak_slots(20), [130.0], cur_tt=40.0, ff_tt=50.0)  # speed above free-flow
    bad = rows("G01-d1", DAY, [(9, 0), (9, 15)], [10.0], error="HTTP 500")
    raw = pd.DataFrame(good + bad)
    p = compute_features(raw, cal, CFG).query("window == 'peak'").iloc[0]
    assert p["observed_slots"] == 20  # error rows excluded
    assert p["mean_r"] == 1.0  # capped
    assert np.isclose(p["mean_tti"], 0.8)


def test_duplicate_slots_counted_once(cal):
    one = rows("G01-d1", DAY, peak_slots(20), [50.0])
    p = compute_features(pd.DataFrame(one + one), cal, CFG).query("window == 'peak'").iloc[0]
    assert p["observed_slots"] == 20


def test_day_type_and_free_slots_excluded(cal):
    sunday = date(2026, 12, 6)
    raw = pd.DataFrame(rows("G01-d1", sunday, slots(2, 8), [50.0]))  # 02:00-04:00 is free on Sunday
    f = compute_features(raw, cal, CFG)
    assert f.empty
    raw = pd.DataFrame(rows("G01-d1", sunday, slots(10, 30), [50.0]))
    f = compute_features(raw, cal, CFG)
    assert set(f["day_type"]) == {"sunday"} and set(f["window"]) == {"offpeak"}


def test_empty_input(cal):
    assert compute_features(pd.DataFrame(), cal, CFG).empty
