from datetime import date

import numpy as np
import pandas as pd

from salik.dpi import aggregate, daily_dpi, headline

CFG = {"weight_present_min": 0.6}
W = {"A": 1.0, "B": 1.0, "C": 2.0}  # total 4


def feat(point, d, cm, tti=1.5, day_type="mon_sat", window="peak"):
    return {"point_id": point, "date": d, "window": window, "day_type": day_type,
            "congested_minutes": cm, "mean_tti": tti}


def test_weighted_average_and_weight_present():
    f = pd.DataFrame([feat("A", date(2026, 12, 7), 60), feat("C", date(2026, 12, 7), 120)])
    d = daily_dpi(f, W, CFG).iloc[0]
    assert np.isclose(d["dpi"], (60 * 1 + 120 * 2) / 3)  # weighted by weight, not by count
    assert np.isclose(d["weight_present"], 0.75) and d["points_valid"] == 2


def test_weight_present_below_threshold_is_nan():
    f = pd.DataFrame([feat("A", date(2026, 12, 7), 60), feat("B", date(2026, 12, 7), 60)])  # 2/4 = 0.5
    assert np.isnan(daily_dpi(f, W, CFG).iloc[0]["dpi"])


def test_nan_point_does_not_count_as_present():
    f = pd.DataFrame([feat("A", date(2026, 12, 7), 60), feat("C", date(2026, 12, 7), np.nan)])
    assert np.isnan(daily_dpi(f, W, CFG).iloc[0]["dpi"])  # only 1/4 present


def test_offpeak_ignored_and_day_types_separate():
    f = pd.DataFrame([
        feat("C", date(2026, 12, 7), 100), feat("A", date(2026, 12, 7), 100), feat("B", date(2026, 12, 7), 100),
        feat("C", date(2026, 12, 7), 999, window="offpeak"),
        feat("C", date(2026, 12, 2), 30, day_type="holiday"), feat("A", date(2026, 12, 2), 30, day_type="holiday"),
        feat("B", date(2026, 12, 2), 30, day_type="holiday"),
    ])
    d = daily_dpi(f, W, CFG)
    assert len(d) == 2
    assert d.set_index("day_type")["dpi"].to_dict() == {"mon_sat": 100.0, "holiday": 30.0}
    agg = aggregate(d, "month")
    assert list(headline(agg)["dpi"]) == [100.0]  # headline is mon_sat only


def test_weekly_monthly_quarterly_means():
    days = [date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 14)]  # Mon, Tue, next Mon
    d = pd.DataFrame({"date": days, "day_type": "mon_sat", "dpi": [60.0, 80.0, 100.0],
                      "mean_tti_peak": [1.0, 2.0, 3.0], "weight_present": 1.0, "points_valid": 3})
    wk = aggregate(d, "week")
    assert list(wk["period"]) == [date(2026, 12, 7), date(2026, 12, 14)]
    assert list(wk["dpi"]) == [70.0, 100.0]
    assert list(aggregate(d, "month")["period"]) == ["2026-12"]
    q = aggregate(d, "quarter")
    assert list(q["period"]) == ["Q4-2026"] and np.isclose(q["dpi"].iloc[0], 80.0) and q["valid_days"].iloc[0] == 3


def test_nan_days_excluded_from_aggregates():
    d = pd.DataFrame({"date": [date(2026, 12, 7), date(2026, 12, 8)], "day_type": "mon_sat",
                      "dpi": [60.0, np.nan], "mean_tti_peak": [1.0, np.nan], "weight_present": 1.0, "points_valid": 3})
    assert aggregate(d, "month")["dpi"].iloc[0] == 60.0
