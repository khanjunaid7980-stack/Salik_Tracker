from datetime import date, timedelta

import pandas as pd
import pytest

from salik import verdict
from salik.calendar import make_calendar
from salik.features import load_model_cfg
from salik.reported import load_reported

CFG = load_model_cfg()
W = {"A": 3.0, "B": 1.0}


def readings(start, days, speeds, point="A", freeflow=100.0, hour=17):
    """``days`` weekdays from ``start``; ``speeds`` cycle one per day."""
    out, d, i = [], start, 0
    while i < days:
        if d.weekday() < 5:
            out.append({"point_id": point, "time": pd.Timestamp(d.year, d.month, d.day, hour),
                        "speed": float(speeds[i % len(speeds)]), "freeflow": freeflow})
            i += 1
        d += timedelta(days=1)
    return pd.DataFrame(out)


def evening(*frames):
    return verdict.evening_readings(pd.concat(frames, ignore_index=True), make_calendar(), 0.7)


def both(q3, q4, days=12, **kw):
    frames = [f for p in W for f in (readings(date(2026, 9, 1), days, q3, p, **kw),
                                     readings(date(2026, 10, 1), days, q4, p, **kw))]
    return verdict.compare(evening(*frames), W, "Q4-2026", "Q3-2026", CFG)


def test_rising_falling_flat():
    r = both([90, 90], [90, 50])
    assert r["call"] == "Rising" and (r["slow_pct_prior"], r["slow_pct"]) == (0, 50) and r["speed_chg_pct"] < 0
    assert both([90, 50], [90, 90])["call"] == "Falling"
    assert both([90, 80], [89, 80])["call"] == "Flat"
    assert r["evenings"] == r["evenings_prior"] == 12


def test_too_few_evenings_is_not_enough_data():
    r = both([90], [50], days=9)
    assert r["call"] == "Not enough data" and r["evenings"] == 9


def test_only_the_same_point_and_hour_are_compared():
    frames = [readings(date(2026, 9, 1), 12, [90], "A", hour=16), readings(date(2026, 10, 1), 12, [50], "A", hour=18)]
    assert verdict.compare(evening(*frames), {"A": 1.0}, "Q4-2026", "Q3-2026", CFG)["call"] == "Not enough data"


def test_a_re_mapped_road_is_dropped():
    frames = [readings(date(2026, 9, 1), 12, [90], freeflow=100), readings(date(2026, 10, 1), 12, [30], freeflow=60)]
    assert verdict.compare(evening(*frames), {"A": 1.0}, "Q4-2026", "Q3-2026", CFG)["call"] == "Not enough data"


def test_abnormal_weeks_weekends_and_other_hours_are_left_out():
    cal = make_calendar(school_breaks=[(date(2026, 10, 7), date(2026, 10, 7))])
    raw = pd.concat([readings(date(2026, 10, 1), 10, [50]), readings(date(2026, 10, 1), 3, [50], hour=12)])
    raw = pd.concat([raw, pd.DataFrame([{"point_id": "A", "time": pd.Timestamp(2026, 10, 3, 17),
                                         "speed": 50.0, "freeflow": 100.0}])])  # a Saturday
    r = verdict.evening_readings(raw, cal, 0.7)
    assert set(r["date"]) == {date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 12),
                              date(2026, 10, 13), date(2026, 10, 14)}


def test_gate_points_answer_once_they_can_otherwise_the_old_points():
    full = evening(*(readings(d, 12, [s], p) for p in W
                     for d, s in ((date(2026, 9, 1), 90), (date(2026, 10, 1), 50))))
    empty = evening(readings(date(2026, 10, 1), 2, [50]))
    assert verdict.call_for({"gates": (empty, W), "old8": (full, W)}, "Q4-2026", CFG)["series"] == "old8"
    assert verdict.call_for({"gates": (full, W), "old8": (empty, W)}, "Q4-2026", CFG)["series"] == "gates"


def test_scoring_against_salik_paid_trips():
    rep = load_reported()
    assert verdict.reported_change(rep, "Q3-2026", CFG) == (pytest.approx(6.02, abs=0.01), "Rising")
    assert verdict.reported_change(rep, "Q4-2026", CFG) == (None, None)
    calls = pd.DataFrame([{"quarter": "Q3-2026", "call": "Rising"}, {"quarter": "Q4-2026", "call": "Rising"},
                          {"quarter": "Q2-2026", "call": "Flat"}, {"quarter": "Q1-2026", "call": "Not enough data"}])
    assert [r["result"] for r in verdict.scored(calls, rep, CFG)] == ["hit", "pending", "miss", "no call"]


def test_save_rewrites_only_its_own_quarter(tmp_path):
    path = tmp_path / "calls.csv"
    kw = dict(history=tmp_path / "none.csv", raw_dir=tmp_path / "raw", old_dir=tmp_path / "old8")
    verdict.save(path, quarter="Q3-2026", basis="backfill", **kw)
    before = path.read_text().splitlines()[1]
    verdict.save(path, quarter="Q4-2026", **kw)
    verdict.save(path, quarter="Q4-2026", **kw)
    lines = path.read_text().splitlines()
    assert len(lines) == 3 and lines[1] == before and lines[2].startswith("Q4-2026,Q3-2026,old8,Not enough data")
