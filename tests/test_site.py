import csv
import json
from datetime import datetime

import pytest

from salik import site
from salik.collector import RAW_COLUMNS
from salik.config import DUBAI_TZ, REF_DIR

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=DUBAI_TZ)


def write_day(raw_dir, rows):
    d = raw_dir / "2026" / "12"
    d.mkdir(parents=True)
    with (d / "2026-12-07.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=RAW_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in RAW_COLUMNS})


def row(pid, hh, mm, cur=None, ff=100, error=""):
    return {"slot_utc": f"2026-12-07T{hh - 4:02d}:{mm:02d}:00Z", "slot_dubai": f"2026-12-07T{hh:02d}:{mm:02d}:00+04:00",
            "point_id": pid, "gate_id": pid[:3], "current_speed_kmph": cur if not error else "",
            "freeflow_speed_kmph": ff if not error else "", "error": error, "attempts": 1}


def build(tmp_path, out, raw, **kw):
    """Build with every data source inside ``tmp_path`` (the repo's own data never leaks in)."""
    kw.setdefault("old_dir", tmp_path / "old8")
    kw.setdefault("history", tmp_path / "no-history.csv")
    kw.setdefault("calls_path", tmp_path / "calls.csv")
    return site.build(tmp_path / out, raw_dir=raw, now=NOW, **kw)


def test_build_without_data(tmp_path):
    payload = build(tmp_path, "out", tmp_path / "none")
    html = (tmp_path / "out" / "index.html").read_text()
    assert payload["header"]["live_points"] == 0 and payload["header"]["configured_points"] == 20
    assert "Not enough data" in html and "AED/hr" not in html and "All 8" not in html
    assert "Not investment advice" in html and "does not refresh itself" in html
    assert json.loads((tmp_path / "out" / "data" / "site.json").read_text())["nowcast"]["target"] == "Q4-2026"


def test_build_with_fixture_data_traces_to_json(tmp_path):
    raw = tmp_path / "raw"
    write_day(raw, [row("G01-d1", 8, 0, 40), row("G01-d1", 8, 15, 90), row("G01-d2", 8, 0, error="HTTP 500")])
    payload = build(tmp_path, "out", raw)
    h = payload["health"]
    assert h["errors_7d"] == 1 and h["last_slot_dubai"].startswith("2026-12-07T08:15")
    assert payload["header"]["live_points"] == 1
    g = {x["point_id"]: x for x in payload["gates"]}
    assert g["G01-d1"]["state"] == "free flowing" and g["G01-d2"]["state"] == "no data"
    html = (tmp_path / "out" / "index.html").read_text()
    base = payload["nowcast"]["quarter"]["scenarios"]["base"]
    assert f"{base['chargeable_m']:,.1f}" in html and f"{base['total_rev']:,.0f}" in html
    assert len(h["heatmap"]) == 28 and len(h["heatmap"][0]["hours"]) == 24
    assert "AED/hr" not in html and "All 8" not in html


def test_verified_points_badge(tmp_path):
    payload = build(tmp_path, "o", tmp_path / "n")
    assert payload["header"]["unverified_points"] == 0 and payload["header"]["verified_points"] == 20
    assert "all points verified" in (tmp_path / "o" / "index.html").read_text()


def test_clean_handles_nan_and_dates():
    import numpy as np
    from datetime import date
    assert site._clean({"a": float("nan"), "b": np.float64(1.5), "c": date(2026, 1, 2), "d": [np.int64(3)]}) == \
        {"a": None, "b": 1.5, "c": "2026-01-02", "d": [3]}


def test_empty_states_and_series(tmp_path):
    payload = build(tmp_path, "o", tmp_path / "n")
    html = (tmp_path / "o" / "index.html").read_text()
    assert "No collected data yet" in html and "No calls saved yet" in html
    assert payload["verdict"]["call"] == "Not enough data" and "Not enough data" in html
    assert payload["dow_hour"]["has_data"] is False
    periods = [r["period"] for r in payload["series"]]
    assert periods[0] == "Q1-2022" and periods[-1] == "Q3-2026" and len(periods) == 19 and "Q4-2024" in periods
    regimes = {b["regime"] for b in payload["backtest_all"]}
    assert regimes == {"pre-2025 history, trend mode", "2025+ reported, recovery mode"}
    assert payload["nowcast"]["toll"]["base"] == payload["nowcast"]["quarter"]["scenarios"]["base"]["toll_trips_path"]


def test_heatmap_fills_when_data_exists(tmp_path):
    raw = tmp_path / "raw"
    write_day(raw, [row("G01-d1", 8, 0, 40), row("G01-d1", 8, 15, 90)])  # Mon 08:00 hour: 1 of 2 slots congested
    payload = build(tmp_path, "o", raw)
    dh = payload["dow_hour"]
    assert dh["has_data"] and dh["share"][0][8] == 0.5 and dh["share"][0][9] is None
    assert "No collected data yet" not in (tmp_path / "o" / "index.html").read_text()
    assert next(g for g in payload["gates"] if g["point_id"] == "G01-d1")["segment_group"] == "SZR-d1-A"


def test_call_sits_at_the_top_with_its_evenings(tmp_path):
    payload = site.build(tmp_path / "o", raw_dir=tmp_path / "n", now=NOW, old_dir=tmp_path / "old8",
                         calls_path=tmp_path / "calls.csv")  # the real April to December history
    v, html = payload["verdict"], (tmp_path / "o" / "index.html").read_text()
    assert v["quarter"] == "Q4-2026" and v["compared_with"] == "Q3-2026" and v["series"] == "old8"
    assert f"{v['evenings']} evenings" in html and "8 old points" in html
    assert html.index("class='call") < html.index('class="kpis"')
