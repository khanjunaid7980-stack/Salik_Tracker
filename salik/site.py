"""Static dashboard: ``public/index.html`` plus ``public/data/*.json``.

Every number on the page comes from ``public/data/site.json`` (written by the same
build), so it can be traced. No vehicle counts, no revenue per hour, no claim of
auto-refresh. Run: ``python -m salik.site`` from the repo root.
"""

from __future__ import annotations

import html
import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from salik import backtest as bt_mod
from salik import dpi as dpi_mod
from salik import features, nowcast
from salik.calendar import Calendar, load_calendar
from salik.config import DAILY_CALL_BUDGET, DATA_DIR, DUBAI_TZ, RAW_DIR, REPO_ROOT, REF_DIR
from salik.gates import load_points
from salik.reported import check_identities, load_reported, quarter_rows

CHARTJS = "https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"
LEGACY_CSV = DATA_DIR / "legacy" / "traffic_log_v1.csv"


def _clean(o: Any) -> Any:
    """JSON-safe copy: NaN to None, numpy and date types to plain Python."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if math.isnan(o) or math.isinf(o) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (date, datetime, pd.Timestamp)):
        return o.isoformat()
    return o


def data_health(raw: pd.DataFrame, now: datetime, n_points: int, cal: Calendar) -> dict[str, Any]:
    """Last slot, 7-day coverage, error count, quota used today and a 28 x 24 slot-coverage grid."""
    out: dict[str, Any] = {"last_slot_dubai": None, "coverage_7d_pct": None, "errors_7d": 0,
                           "quota_used_today": 0, "quota_budget": DAILY_CALL_BUDGET, "heatmap": []}
    if raw.empty:
        return out
    df = raw.copy()
    slot = pd.to_datetime(df["slot_dubai"].str[:19])
    df["date"], df["hour"] = slot.dt.date, slot.dt.hour
    err = df["error"].fillna("").astype(str)
    df["ok"] = (err == "") & pd.to_numeric(df["current_speed_kmph"], errors="coerce").notna()
    today = now.astimezone(DUBAI_TZ).date()
    ok = df[df["ok"]]
    if not ok.empty:
        out["last_slot_dubai"] = str(ok["slot_dubai"].max())
    week = df[df["date"] > today - timedelta(days=7)]
    out["errors_7d"] = int((week["error"].fillna("").astype(str) != "").sum())
    att = pd.to_numeric(df.loc[df["date"] == today, "attempts"], errors="coerce").fillna(1)
    out["quota_used_today"] = int(att.sum())
    # coverage: observed (slot, point) pairs over expected pairs, tolling windows only
    exp_total = obs_total = 0
    for i in range(7):
        d = today - timedelta(days=i)
        e = features.expected_slot_counts(d, cal)
        exp_total += (e["peak"] + e["offpeak"]) * n_points
        obs_total += len(ok[ok["date"] == d].drop_duplicates(["slot_dubai", "point_id"]))
    out["coverage_7d_pct"] = 100.0 * obs_total / exp_total if exp_total else None
    grid = []
    for i in range(27, -1, -1):
        d = today - timedelta(days=i)
        day_ok = ok[ok["date"] == d].drop_duplicates(["slot_dubai", "point_id"])
        per_hour = day_ok.groupby("hour").size()
        grid.append({"date": d.isoformat(),
                     "hours": [min(1.0, float(per_hour.get(h, 0)) / (4 * n_points)) if n_points else 0.0
                               for h in range(24)]})
    out["heatmap"] = grid
    return out


def gate_status(points, raw: pd.DataFrame) -> list[dict[str, Any]]:
    """Latest valid reading per point: congestion state, TTI, free-flow speed, verified badge."""
    latest: dict[str, pd.Series] = {}
    if not raw.empty:
        v = raw[(raw["error"].fillna("").astype(str) == "")
                & pd.to_numeric(raw["current_speed_kmph"], errors="coerce").notna()]
        if not v.empty:
            latest = {pid: g.sort_values("slot_utc").iloc[-1] for pid, g in v.groupby("point_id")}
    out = []
    for p in points:
        r = latest.get(p.point_id)
        rec = {"point_id": p.point_id, "gate": p.gate_name, "direction": p.direction_label or p.direction,
               "verified": bool(p.verified), "state": "no data", "tti": None, "freeflow_kmph": None, "slot_dubai": None}
        if r is not None:
            cur, ff = float(r["current_speed_kmph"]), float(r["freeflow_speed_kmph"])
            ratio = min(cur / ff, 1.0) if ff > 0 else float("nan")
            rec["state"] = "congested" if ratio < 0.7 else "slow" if ratio < 0.85 else "free flowing"
            ctt, ftt = pd.to_numeric(r.get("current_tt_s"), errors="coerce"), pd.to_numeric(r.get("freeflow_tt_s"), errors="coerce")
            rec["tti"] = float(ctt / ftt) if pd.notna(ctt) and pd.notna(ftt) and ftt > 0 else None
            rec["freeflow_kmph"] = ff
            rec["slot_dubai"] = str(r["slot_dubai"])
        out.append(rec)
    return out


def build_payload(raw: pd.DataFrame, legacy: pd.DataFrame, rep: pd.DataFrame, points, cal: Calendar,
                  cfg: dict, now: datetime) -> dict[str, Any]:
    """Assemble every number the page shows."""
    weights = {p.point_id: p.weight for p in points}
    feat = features.compute_features(raw, cal, cfg)
    daily = dpi_mod.daily_dpi(feat, weights, cfg)
    weekly = dpi_mod.headline(dpi_mod.aggregate(daily, "week"))
    legacy_weekly = pd.DataFrame(columns=["period", "dpi"])
    if not legacy.empty:
        lw = {pid: 1.0 for pid in legacy["point_id"].unique()}
        lf = features.compute_features(legacy, cal, cfg)
        ld = dpi_mod.daily_dpi(lf, lw, cfg)
        legacy_weekly = dpi_mod.headline(dpi_mod.aggregate(ld, "week"))
    q = quarter_rows(rep)
    last = nowcast.last_reported(q)
    target = nowcast.shift_quarter(last, 1)
    qstart = date(*[int(x) for x in [nowcast.parse_quarter(target)[0], 3 * (nowcast.parse_quarter(target)[1] - 1) + 1, 1]])
    lstart = date(*[int(x) for x in [nowcast.parse_quarter(last)[0], 3 * (nowcast.parse_quarter(last)[1] - 1) + 1, 1]])
    tl = nowcast.tilt(weekly, qstart, lstart, cfg)
    res = nowcast.run(rep, cfg, tl)
    bt = bt_mod.backtest(q, cfg)
    health = data_health(raw, now, len(points), cal)
    live = int(sum(1 for g in gate_status(points, raw) if g["state"] != "no data"))
    return _clean({
        "generated_at_utc": now.isoformat(),
        "header": {"last_slot_dubai": health["last_slot_dubai"], "coverage_7d_pct": health["coverage_7d_pct"],
                   "live_points": live, "configured_points": len(points),
                   "unverified_points": int(sum(1 for p in points if not p.verified)),
                   "verified_points": int(sum(1 for p in points if p.verified))},
        "nowcast": res, "backtest": bt.to_dict("records"), "backtest_summary": bt_mod.summary(bt),
        "reported": rep.drop(columns=["start", "end"]).to_dict("records"),
        "identities": check_identities(rep).to_dict("records"),
        "dpi_weekly": weekly.to_dict("records"), "dpi_legacy_weekly": legacy_weekly.to_dict("records"),
        "gates": gate_status(points, raw), "health": health,
    })


def _f(x, nd=1, pre="", suf=""):
    return "n/a" if x is None else f"{pre}{x:,.{nd}f}{suf}"


def render_html(p: dict[str, Any]) -> str:
    """Render the payload to a single static page."""
    e = html.escape
    h, nc = p["header"], p["nowcast"]
    qn, fy, tl = nc["quarter"], nc["fy"], nc["tilt"] or {}
    amber = ' class="amber"' if h["unverified_points"] else ""
    rows = ""
    for s in ("bear", "base", "bull"):
        v = qn["scenarios"][s]
        rows += (f"<tr><td>{s}</td><td>{_f(v['chargeable_m'])}</td><td>{_f(v['peak_m'])}</td><td>{_f(v['offpeak_m'])}</td>"
                 f"<td>{_f(v['toll_trips_path'], 0)}</td><td>{_f(v['toll_toll_path'], 0)}</td><td>{_f(v['total_rev'], 0)}</td>"
                 f"<td>{_f(fy['total_rev'][s], 0)}</td></tr>")
    rep = ""
    for r in p["reported"]:
        it = " class='derived'" if r["derived"] else ""
        rep += (f"<tr{it}><td>{e(r['period'])}</td><td>{_f(r['total_trips'])}</td><td>{_f(r['chargeable_trips'])}</td>"
                f"<td>{_f(r['toll_rev'])}</td><td>{_f(r['total_rev'])}</td></tr>")
    ident = "".join(f"<li>{e(i['period'])} {e(i['check'])}: gap {_f(i['gap_pct'], 2, suf='%')} ({'pass' if i['passed'] else 'FAIL'})</li>"
                    for i in p["identities"])
    bt = "".join(f"<tr><td>{e(b['period'])}</td><td>{e(b['mode'])}</td><td>{_f(b['actual'])}</td><td>{_f(b['bear'])}</td>"
                 f"<td>{_f(b['base'])}</td><td>{_f(b['bull'])}</td><td>{_f(b['error_pct'], 1, suf='%')}</td>"
                 f"<td>{'yes' if b['in_range'] else 'no'}</td></tr>" for b in p["backtest"])
    gates = "".join(f"<tr><td>{e(g['point_id'])}</td><td>{e(g['gate'])}</td><td>{e(str(g['direction']))}</td><td>{e(g['state'])}</td>"
                    f"<td>{_f(g['tti'], 2)}</td><td>{_f(g['freeflow_kmph'], 0)}</td>"
                    f"<td>{'verified' if g['verified'] else 'unverified'}</td></tr>" for g in p["gates"])
    hm = p["health"]["heatmap"]
    heat = "".join("<tr><th>" + e(r["date"][5:]) + "</th>" + "".join(
        f"<td style='background:rgba(31,119,180,{0.1 + 0.9 * c:.2f})' title='{c:.0%}'></td>" for c in r["hours"]) + "</tr>"
        for r in hm)
    hd = p["health"]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Salik nowcast</title><script src="{CHARTJS}"></script>
<style>body{{font:15px system-ui;margin:0 auto;max-width:960px;padding:12px}}table{{border-collapse:collapse;width:100%;overflow-x:auto;display:block}}
td,th{{border:1px solid #ddd;padding:4px 8px;text-align:right}}td:first-child,th:first-child{{text-align:left}}.amber{{color:#b36b00;font-weight:600}}
.derived{{font-style:italic}}.heat td{{width:14px;height:12px;padding:0;border:0}}.badge{{background:#eee;padding:2px 6px;border-radius:4px}}</style></head><body>
<h1>Salik revenue nowcast</h1>
<p>Last successful slot (Dubai): {e(str(h['last_slot_dubai'] or 'none yet'))}. 7-day slot coverage: {_f(h['coverage_7d_pct'], 0, suf='%')}.
Live points: {h['live_points']} of {h['configured_points']}. <span{amber}>Unverified points: {h['unverified_points']}</span>.
Built {e(p['generated_at_utc'][:16])} UTC; this page does not refresh itself.</p>
<h2>Nowcast: {e(nc['target'])} and FY-{fy['year']}</h2>
<p>Anchor-and-adjust: {e(qn['last_reported'])} year-on-year growth ({qn['g_last']['chargeable']:+.1%} chargeable, mode {e(qn['mode'])}) applied to {e(nowcast.prior_year(nc['target']))}. Trips in millions, money in AED millions.</p>
<table><tr><th>Scenario</th><th>Chargeable</th><th>AED 6 trips</th><th>AED 4 trips</th><th>Toll (trips path)</th><th>Toll (toll path)</th><th>Total revenue</th><th>FY total revenue</th></tr>{rows}</table>
<p>Traffic tilt: <b>{e(str(tl.get('label', 'no data')))}</b> <span class="badge">{'uncalibrated' if tl.get('uncalibrated', True) else 'calibrated'}</span> ({e(str(tl.get('basis', '')))}). It never changes the numbers above.</p>
<h2>Reported vs model</h2>
<table><tr><th>Period</th><th>Total trips</th><th>Chargeable</th><th>Toll</th><th>Total revenue</th></tr>{rep}</table><p>Italic rows are derived.</p>
<ul>{ident}</ul>
<table><tr><th>Quarter</th><th>Mode</th><th>Actual</th><th>Bear</th><th>Base</th><th>Bull</th><th>Base error</th><th>In range</th></tr>{bt}</table>
<h2>Demand Pressure Index, weekly, Mon-Sat</h2><canvas id="dpi" height="120"></canvas>
<p>Minutes of congestion per peak window, weight-averaged across points with at least 60% slot coverage. The dotted legacy series has biased sampling and is shown separately.</p>
<h2>Gate status</h2><table><tr><th>Point</th><th>Gate</th><th>Direction</th><th>State</th><th>TTI</th><th>Free-flow km/h</th><th>Verified</th></tr>{gates}</table>
<h2>Data health</h2><p>API errors, last 7 days: {hd['errors_7d']}. Quota used today: {hd['quota_used_today']} of {hd['quota_budget']}.</p>
<table class="heat">{heat}</table><p>Rows are the last 28 days, columns hours 0 to 23 (Dubai); darker means more of the expected slots observed.</p>
<h2>Methodology and limitations</h2>
<ul><li>TomTom gives speeds, not vehicle counts, so speed cannot be turned into trips. Reported quarterly figures are the anchor; traffic only adds a tilt label.</li>
<li>Reported figures come from press coverage and must be confirmed against Salik investor relations. Segments are long and shared between gates, so fewer than 20 independent signals exist.</li>
<li>Back-test errors are shown as they are; a shock quarter produces large errors.</li></ul><p>Not investment advice.</p>
<script>const P={json.dumps({'w': p['dpi_weekly'], 'l': p['dpi_legacy_weekly']})};
const d=(a)=>a.map(r=>({{x:r.period,y:r.dpi}}));
new Chart(document.getElementById('dpi'),{{type:'line',data:{{datasets:[{{label:'DPI (Mon-Sat)',data:d(P.w),borderColor:'#1f77b4'}},
{{label:'Legacy (biased sampling)',data:d(P.l),borderColor:'#999',borderDash:[3,3]}}]}},options:{{parsing:false,scales:{{x:{{type:'category'}}}}}}}});</script>
</body></html>"""


def build(out_dir: Path | None = None, raw_dir: Path = RAW_DIR, now: datetime | None = None,
          legacy_path: Path = LEGACY_CSV, ref_dir: Path = REF_DIR) -> dict[str, Any]:
    """Build ``index.html`` and ``data/site.json`` into ``out_dir`` (default ``public/``)."""
    out = Path(out_dir) if out_dir else REPO_ROOT / "public"
    now = now or datetime.now(DUBAI_TZ)
    cfg = features.load_model_cfg(ref_dir / "model.yaml")
    legacy = pd.read_csv(legacy_path) if Path(legacy_path).exists() else pd.DataFrame()
    payload = build_payload(features.load_raw(raw_dir), legacy, load_reported(ref_dir / "reported.csv"),
                            load_points(ref_dir / "gates.yaml"), load_calendar(ref_dir), cfg, now)
    (out / "data").mkdir(parents=True, exist_ok=True)
    (out / "data" / "site.json").write_text(json.dumps(payload, indent=2))
    (out / "data" / "nowcast.json").write_text(json.dumps(
        {"nowcast": payload["nowcast"], "backtest": payload["backtest"]}, indent=2))
    (out / "index.html").write_text(render_html(payload), encoding="utf-8")
    return payload


def main() -> int:
    """CLI entry: build into ``public/``."""
    build()
    print("built public/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
