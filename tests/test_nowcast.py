import math

import pandas as pd
import pytest

from salik.backtest import backtest, summary
from salik.features import load_model_cfg
from salik.nowcast import (calibration, choose_mode, fy_nowcast, last_reported, nowcast_quarter, run,
                           scenario_growth, tilt)
from salik.reported import load_reported, quarter_rows

CFG = load_model_cfg()
REP = load_reported()
Q = quarter_rows(REP)


def test_worked_example_q4_2026():
    r = nowcast_quarter(Q, "Q4-2026", "Q3-2026", CFG)
    assert r["mode"] == "recovery"
    assert r["g_last"]["chargeable"] == pytest.approx(140.8 / 152.2 - 1)
    assert r["g_last"]["toll"] == pytest.approx(607.3 / 655.2 - 1)
    sc = r["scenarios"]
    assert sc["bear"]["chargeable_m"] == pytest.approx(149.66, abs=0.1)
    assert sc["base"]["chargeable_m"] == pytest.approx(162.29, abs=0.1)
    assert sc["base"]["peak_m"] == pytest.approx(60.28, abs=0.1)
    assert sc["base"]["offpeak_m"] == pytest.approx(84.49, abs=0.1)
    assert sc["bull"]["chargeable_m"] == pytest.approx(168.60, abs=0.1)
    assert [sc[s]["toll_trips_path"] for s in ("bear", "base", "bull")] == pytest.approx([645.2, 699.6, 726.9], abs=0.1)
    assert [sc[s]["toll_toll_path"] for s in ("bear", "base", "bull")] == pytest.approx([644.6, 697.5, 724.0], abs=0.1)
    assert r["nontoll_aedm"] == pytest.approx(98.0)
    assert not any(sc[s]["paths_flag"] for s in sc)  # paths within 2%


def test_fy_assembly_uses_9m_row():  # for the 9M total, as released
    res = run(REP, CFG)
    assert res["target"] == "Q4-2026"
    fy = res["fy"]
    assert fy["ytd_reported"] == 2117.3
    assert [fy["total_rev"][s] for s in ("bear", "base", "bull")] == pytest.approx([2860.5, 2914.9, 2942.1], abs=0.1)
    assert fy["base_vs_prior_fy_pct"] == pytest.approx(-5.88, abs=0.05)


def test_fy_incomplete_ytd_raises():
    q = Q[Q["period"] != "Q3-2026"]
    with pytest.raises(ValueError):
        fy_nowcast(REP[REP["period"] != "9M-2026"], q, "Q4-2026", "Q2-2026", CFG)


def test_mode_switching():
    assert choose_mode(-0.01, CFG) == "recovery"
    assert choose_mode(0.01, CFG) == "trend"
    assert choose_mode(0.01, {**CFG, "scenario_mode": "recovery"}) == "recovery"
    g = scenario_growth(0.05, "trend", CFG)
    assert g == pytest.approx({"bear": -0.01, "base": 0.05, "bull": 0.11})
    g = scenario_growth(-0.08, "recovery", CFG)
    assert g["bear"] == pytest.approx(-0.12) and g["base"] == pytest.approx(-0.04) and g["bull"] == pytest.approx(0.0)


def test_last_reported_skips_aggregates():
    assert last_reported(Q) == "Q3-2026"


def test_backtest_values_match_decisions_log():
    bt = backtest(Q, CFG).set_index("period")
    assert list(bt.index) == ["Q2-2026", "Q3-2026"]
    assert bt.loc["Q2-2026", "base"] == pytest.approx(154.2, abs=0.1) and bt.loc["Q2-2026", "actual"] == 132.8
    assert bt.loc["Q3-2026", "base"] == pytest.approx(139.1, abs=0.1)
    assert not bt.loc["Q2-2026", "in_range"] and bt.loc["Q3-2026", "in_range"]
    s = summary(bt.reset_index())
    assert s["n"] == 2 and s["in_range_share"] == 0.5


def test_pre2025_history_backtest_trend_mode():
    h = quarter_rows(load_reported("ref/history_pre2025.csv"))
    bt = backtest(h, CFG, exclude=("Q4-2024",))
    assert list(bt["period"]) == ["Q2-2023", "Q3-2023", "Q4-2023", "Q1-2024", "Q2-2024", "Q3-2024"]
    assert set(bt["mode"]) == {"trend"}  # no split: toll via average revenue per trip, pre-variable pricing
    assert summary(bt)["mape_pct"] < 7
    assert summary(bt)["in_range_share"] >= 0.8  # +/-6pp band (decision 7)


def test_tilt_never_changes_numbers_and_is_flagged_uncalibrated():
    before = run(REP, CFG)
    weekly = pd.DataFrame({"period": pd.to_datetime(["2026-07-06", "2026-07-13", "2026-10-05", "2026-10-12"]).date,
                           "dpi": [100.0, 100.0, 130.0, 130.0]})
    t = tilt(weekly, pd.Timestamp("2026-10-01").date(), pd.Timestamp("2026-07-01").date(), CFG, calibration_overlap=1)
    assert t["label"] == "supports bull" and t["uncalibrated"] and t["changes_numbers"] is False
    assert t["delta_dpi_pct"] == pytest.approx(30.0) and t["weeks_compared"] == 2
    after = run(REP, CFG, t)
    assert after["quarter"] == before["quarter"] and after["fy"] == before["fy"]


def test_tilt_labels_and_no_data():
    d0, d1 = pd.Timestamp("2026-07-01").date(), pd.Timestamp("2026-10-01").date()
    mk = lambda cur: pd.DataFrame({"period": [pd.Timestamp("2026-07-06").date(), pd.Timestamp("2026-10-05").date()],
                                   "dpi": [100.0, cur]})
    assert tilt(mk(103.0), d1, d0, CFG)["label"] == "neutral"
    assert tilt(mk(90.0), d1, d0, CFG)["label"] == "supports bear"
    assert tilt(pd.DataFrame(columns=["period", "dpi"]), d1, d0, CFG)["label"] == "no data"
    assert tilt(None, d1, d0, CFG)["label"] == "no data"


def test_calibration_stub_needs_overlap():
    assert calibration(Q, pd.DataFrame(columns=["period", "dpi"]), CFG) is None
    few = pd.DataFrame({"period": ["Q3-2025", "Q3-2026"], "dpi": [100.0, 90.0]})
    assert calibration(Q, few, CFG) is None  # n < 4
