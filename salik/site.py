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
    err = df["error"].astype("object").fillna("").astype(str)
    df["ok"] = (err == "") & pd.to_numeric(df["current_speed_kmph"], errors="coerce").notna()
    today = now.astimezone(DUBAI_TZ).date()
    ok = df[df["ok"]]
    if not ok.empty:
        out["last_slot_dubai"] = str(ok["slot_dubai"].max())
    week = df[df["date"] > today - timedelta(days=7)]
    out["errors_7d"] = int((week["error"].astype("object").fillna("").astype(str) != "").sum())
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
        v = raw[(raw["error"].astype("object").fillna("").astype(str) == "")
                & pd.to_numeric(raw["current_speed_kmph"], errors="coerce").notna()]
        if not v.empty:
            latest = {pid: g.sort_values("slot_utc").iloc[-1] for pid, g in v.groupby("point_id")}
    out = []
    for p in points:
        r = latest.get(p.point_id)
        rec = {"point_id": p.point_id, "gate": p.gate_name, "direction": p.direction_label or p.direction,
               "verified": bool(p.verified), "segment_group": p.poll_group, "state": "no data", "tti": None,
               "current_kmph": None, "freeflow_kmph": None, "slot_dubai": None}
        if r is not None:
            cur, ff = float(r["current_speed_kmph"]), float(r["freeflow_speed_kmph"])
            ratio = min(cur / ff, 1.0) if ff > 0 else float("nan")
            rec["state"] = "congested" if ratio < 0.7 else "slow" if ratio < 0.85 else "free flowing"
            ctt, ftt = pd.to_numeric(r.get("current_tt_s"), errors="coerce"), pd.to_numeric(r.get("freeflow_tt_s"), errors="coerce")
            rec["tti"] = float(ctt / ftt) if pd.notna(ctt) and pd.notna(ftt) and ftt > 0 else None
            rec["freeflow_kmph"], rec["current_kmph"] = ff, cur
            rec["slot_dubai"] = str(r["slot_dubai"])
        out.append(rec)
    return out


def dow_hour(raw: pd.DataFrame, cfg: dict) -> dict[str, Any]:
    """Share of valid slots with r below the threshold, by weekday (Mon=0) and Dubai hour."""
    out: dict[str, Any] = {"has_data": False, "share": [[None] * 24 for _ in range(7)],
                           "starts": "every 3 hours, at :17 past, UTC"}
    if raw.empty:
        return out
    cur = pd.to_numeric(raw["current_speed_kmph"], errors="coerce")
    ff = pd.to_numeric(raw["freeflow_speed_kmph"], errors="coerce")
    ok = (raw["error"].astype("object").fillna("").astype(str) == "") & (cur > 0) & (ff > 0)
    if not ok.any():
        return out
    slot = pd.to_datetime(raw.loc[ok, "slot_dubai"].str[:19])
    cong = (np.minimum(cur[ok] / ff[ok], 1.0) < cfg["r_threshold"]).astype(float)
    g = cong.groupby([slot.dt.day_of_week, slot.dt.hour]).mean()
    for (d, hr), v in g.items():
        out["share"][int(d)][int(hr)] = float(v)
    out["has_data"] = True
    return out


def quarterly_series(rep: pd.DataFrame, hist: pd.DataFrame) -> list[dict[str, Any]]:
    """Reported quarters, pre-2025 history first, then reported.csv (which wins on overlap)."""
    rows: dict[str, dict[str, Any]] = {}
    for src, df in (("history", hist), ("reported", rep)):
        for _, r in quarter_rows(df).iterrows():
            rows[r["period"]] = {"period": r["period"], "toll": r["toll_rev"], "chargeable": r["chargeable_trips"], "source": src}
    return [rows[k] for k in sorted(rows, key=lambda p: (nowcast.parse_quarter(p)[0], nowcast.parse_quarter(p)[1]))]


def build_payload(raw: pd.DataFrame, legacy: pd.DataFrame, rep: pd.DataFrame, points, cal: Calendar,
                  cfg: dict, now: datetime, hist: pd.DataFrame | None = None) -> dict[str, Any]:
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
    sc = res["quarter"]["scenarios"]
    res["toll"] = {s: sc[s]["toll_trips_path"] for s in sc}
    res["trips"] = {s: sc[s]["chargeable_m"] for s in sc}
    hist = hist if hist is not None else pd.DataFrame(columns=rep.columns)
    bt = bt_mod.backtest(q, cfg)
    bt_all = pd.concat([bt_mod.backtest(quarter_rows(hist), cfg, exclude=("Q4-2024",)).assign(regime="pre-2025 history, trend mode"),
                        bt.assign(regime="2025+ reported, recovery mode")], ignore_index=True) if len(hist) else bt.assign(regime="reported")
    health = data_health(raw, now, len(points), cal)
    live = int(sum(1 for g in gate_status(points, raw) if g["state"] != "no data"))
    return _clean({
        "generated_at_utc": now.isoformat(),
        "header": {"last_slot_dubai": health["last_slot_dubai"], "coverage_7d_pct": health["coverage_7d_pct"],
                   "live_points": live, "configured_points": len(points),
                   "unverified_points": int(sum(1 for p in points if not p.verified)),
                   "verified_points": int(sum(1 for p in points if p.verified))},
        "nowcast": res, "backtest": bt.to_dict("records"), "backtest_summary": bt_mod.summary(bt),
        "backtest_all": bt_all.to_dict("records"), "backtest_summary_all": bt_mod.summary(bt_all),
        "series": quarterly_series(rep, hist), "dow_hour": dow_hour(raw, cfg),
        "reported": rep.drop(columns=["start", "end"]).to_dict("records"),
        "identities": check_identities(rep).to_dict("records"),
        "dpi_weekly": weekly.to_dict("records"), "dpi_legacy_weekly": legacy_weekly.to_dict("records"),
        "gates": gate_status(points, raw), "health": health,
    })


def _f(x, nd=1, pre="", suf=""):
    return "n/a" if x is None else f"{pre}{x:,.{nd}f}{suf}"


def _pct(x):
    return "n/a" if x is None else f"{x:+.1f}%"


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#14181f;--mute:#5d6674;--line:#e3e6ea;--accent:#0b5f8a;--accent2:#7fb4d1;
--bad:#b4442c;--good:#2a7a4b;--amber:#a86a00;--grid:#e8ebef}
@media (prefers-color-scheme:dark){:root{--bg:#0f1319;--card:#171c24;--ink:#e8ebf0;--mute:#9aa4b2;--line:#262d38;
--accent:#5fb0dc;--accent2:#2d5f7d;--bad:#e5836c;--good:#6cc08f;--amber:#e0a84a;--grid:#232a34}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,"Segoe UI",Inter,Roboto,sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:20px 16px 48px}
header h1{font-size:22px;margin:0;letter-spacing:-.01em}header p{margin:2px 0 0;color:var(--mute);font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:18px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi .l{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute)}
.kpi .v{font-size:26px;font-weight:650;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.kpi .s{font-size:12px;color:var(--mute);font-variant-numeric:tabular-nums}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:14px 0}
section h2{font-size:15px;margin:0 0 2px}section .sub{color:var(--mute);font-size:12.5px;margin:0 0 10px}
.chart{position:relative;height:280px}.chart.sm{height:220px}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
.tw{overflow-x:auto}th{font-weight:600;color:var(--mute);text-align:right;font-size:11px;text-transform:uppercase;letter-spacing:.05em}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}th:first-child,td:first-child,td.l,th.l{text-align:left}
tr:last-child td{border-bottom:0}.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:11px;border:1px solid var(--line)}
.ok{color:var(--good);border-color:var(--good)}.warn{color:var(--amber);border-color:var(--amber)}.bad{color:var(--bad);border-color:var(--bad)}
.dim{color:var(--mute)}.empty{border:1px dashed var(--line);border-radius:8px;padding:18px;color:var(--mute);text-align:center;font-size:13px}
.hm{display:grid;grid-template-columns:34px repeat(24,1fr);gap:2px;font-size:10px;color:var(--mute)}
.hm div.c{height:18px;border-radius:2px}.cols{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.cols>*{min-width:0}@media(max-width:760px){.cols{grid-template-columns:1fr}.kpi .v{font-size:22px}.chart{height:240px}}
ul.m{margin:6px 0 0;padding-left:18px;color:var(--mute);font-size:13px}ul.m li{margin:3px 0}ul.m b{color:var(--ink)}
footer{color:var(--mute);font-size:12px;margin-top:18px}
"""

JS = """
const D=JSON.parse(document.getElementById('d').textContent);
const css=getComputedStyle(document.documentElement),C=n=>css.getPropertyValue(n).trim();
Chart.defaults.font.family='-apple-system,Segoe UI,Inter,sans-serif';Chart.defaults.font.size=11;Chart.defaults.color=C('--mute');
const grid={color:C('--grid')},base={responsive:true,maintainAspectRatio:false,plugins:{legend:{labels:{boxWidth:10,boxHeight:10}}}};
function qchart(id,key,unit,nc){
  const rows=D.series,labels=rows.map(r=>r.period).concat([D.nowcast.target]);
  const rep=rows.map(r=>r[key]).concat([null]);
  const lo=rows.map(()=>null).concat([nc.bear]),hi=rows.map(()=>null).concat([nc.bull]);
  const range=labels.map((_,i)=>i<rows.length?null:[nc.bear,nc.bull]);
  const bs=labels.map((_,i)=>i<rows.length?null:nc.base);
  new Chart(document.getElementById(id),{data:{labels,datasets:[
    {type:'bar',label:'Reported',data:rep,backgroundColor:C('--accent2'),borderRadius:2,order:2},
    {type:'bar',label:'Nowcast bear to bull',data:range,backgroundColor:C('--accent'),borderRadius:2,order:2},
    {type:'line',label:'Nowcast base',data:bs,borderColor:C('--ink'),backgroundColor:C('--ink'),pointStyle:'rectRot',pointRadius:6,showLine:false,order:1}]},
    options:{...base,scales:{x:{grid:{display:false},ticks:{maxRotation:60,autoSkip:true,maxTicksLimit:12}},y:{grid,title:{display:true,text:unit},beginAtZero:false}}}});}
qchart('c1','toll','AED m',D.nowcast.toll);qchart('c2','chargeable','million trips',D.nowcast.trips);
const bt=D.backtest_all;
new Chart(document.getElementById('c3'),{type:'bar',data:{labels:bt.map(b=>b.period),datasets:[
 {label:'Base error %',data:bt.map(b=>b.error_pct),backgroundColor:bt.map(b=>Math.abs(b.error_pct)>6?C('--bad'):C('--accent')),borderRadius:2}]},
 options:{...base,plugins:{legend:{display:false},tooltip:{callbacks:{afterLabel:i=>bt[i.dataIndex].regime}}},
 scales:{x:{grid:{display:false}},y:{grid,title:{display:true,text:'% error of base case'},suggestedMin:-10,suggestedMax:20}}}});
if(D.dpi_weekly.length){new Chart(document.getElementById('c4'),{type:'line',data:{labels:D.dpi_weekly.map(r=>r.period),datasets:[
 {label:'DPI Mon-Sat',data:D.dpi_weekly.map(r=>r.dpi),borderColor:C('--accent'),tension:.25,pointRadius:2},
 {label:'Legacy, biased sampling',data:D.dpi_legacy_weekly.map(r=>r.dpi),borderColor:C('--mute'),borderDash:[3,3],pointRadius:0}]},
 options:{...base,scales:{x:{grid:{display:false}},y:{grid,title:{display:true,text:'congested minutes per peak window'}}}}});}
"""


def _kpis(p: dict[str, Any]) -> str:
    nc, h = p["nowcast"], p["header"]
    fy, qn = nc["fy"], nc["quarter"]["scenarios"]
    tl = nc["tilt"] or {}
    prior = fy["prior_fy_total"]
    yoy = {s: None if not prior else (fy["total_rev"][s] / prior - 1) * 100 for s in ("bear", "base", "bull")}
    fresh = h["last_slot_dubai"]
    cells = [
        (f"FY-{fy['year']} revenue nowcast", f"AED {_f(fy['total_rev']['base'], 0)}m",
         f"bear {_f(fy['total_rev']['bear'], 0)} to bull {_f(fy['total_rev']['bull'], 0)}"),
        (f"vs FY-{fy['year'] - 1}", _pct(yoy["base"]), f"range {_pct(yoy['bear'])} to {_pct(yoy['bull'])}"),
        (f"{nc['target']} chargeable trips", f"{_f(qn['base']['chargeable_m'])}m",
         f"bear {_f(qn['bear']['chargeable_m'])} to bull {_f(qn['bull']['chargeable_m'])}"),
        ("Traffic tilt", html.escape(str(tl.get("label", "no data")).title()),
         "uncalibrated, label only" if tl.get("uncalibrated", True) else "calibrated"),
        ("Data freshness", html.escape(fresh[5:16].replace("T", " ")) if fresh else "Awaiting first run",
         f"{h['live_points']} of {h['configured_points']} points live"),
    ]
    return "".join(f'<div class="kpi"><div class="l">{a}</div><div class="v">{b}</div><div class="s">{c}</div></div>'
                   for a, b, c in cells)


def _bt_table(p: dict[str, Any]) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(b['period'])}</td><td class='dim'>{html.escape(b['regime'])}</td><td>{_f(b['actual'])}</td>"
        f"<td>{_f(b['bear'])}</td><td>{_f(b['base'])}</td><td>{_f(b['bull'])}</td><td>{_pct(b['error_pct'])}</td>"
        f"<td><span class='pill {'ok' if b['in_range'] else 'bad'}'>{'inside' if b['in_range'] else 'outside'}</span></td></tr>"
        for b in p["backtest_all"])
    return ("<div class='tw'><table><tr><th class='l'>Quarter</th><th class='l'>Regime</th><th>Actual</th><th>Bear</th><th>Base</th>"
            f"<th>Bull</th><th>Base error</th><th>Range</th></tr>{rows}</table></div>")


def _heatmap(p: dict[str, Any]) -> str:
    g = p["dow_hour"]
    if not g["has_data"]:
        return ("<div class='empty'>No collected data yet. The collector runs from the default branch on a schedule "
                f"(scheduled {html.escape(g['starts'])}). This map fills in once raw slots exist; "
                "legacy data is too sparse to use.</div>")
    out = ['<div class="hm"><div></div>' + "".join(f"<div>{h}</div>" if h % 3 == 0 else "<div></div>" for h in range(24))]
    for d, name in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
        out.append(f"<div>{name}</div>")
        for h in range(24):
            v = g["share"][d][h]
            bg = "transparent" if v is None else f"color-mix(in srgb,var(--accent) {int(12 + 88 * min(v / 0.5, 1))}%,transparent)"
            out.append(f"<div class='c' style='background:{bg}' title='{'' if v is None else f'{v:.0%} of slots congested'}'></div>")
    return "".join(out) + "</div>"


def _gates(p: dict[str, Any]) -> str:
    rows = ""
    for g in p["gates"]:
        v = f"<span class='pill {'ok' if g['verified'] else 'warn'}'>{'verified' if g['verified'] else 'unverified'}</span>"
        last = "no reading yet" if g["state"] == "no data" else (
            f"{g['state']} &middot; {_f(g['current_kmph'], 0)} of {_f(g['freeflow_kmph'], 0)} km/h")
        rows += (f"<tr><td class='l'>{html.escape(g['point_id'])}</td><td class='l'>{html.escape(g['gate'])}</td>"
                 f"<td class='l dim'>{html.escape(str(g['direction']))}</td><td>{v}</td>"
                 f"<td class='dim'>{html.escape(g['segment_group'] or 'own segment')}</td><td class='l'>{last}</td></tr>")
    return ("<div class='tw'><table><tr><th class='l'>Point</th><th class='l'>Gate</th><th class='l'>Direction</th><th>Status</th>"
            f"<th>Shared segment</th><th class='l'>Last reading</th></tr>{rows}</table></div>")


def render_html(p: dict[str, Any]) -> str:
    """Render the payload to a single static page (light and dark aware, no backend)."""
    nc, h, hd = p["nowcast"], p["header"], p["health"]
    unv = f"<span class='pill warn'>{h['unverified_points']} unverified</span>" if h["unverified_points"] else \
        "<span class='pill ok'>all points verified</span>"
    dpi_block = ("<div class='chart sm'><canvas id='c4'></canvas></div>" if p["dpi_weekly"] else
                 "<div class='empty'>No DPI yet. A week needs at least 60% slot coverage on at least 60% of gate weight. "
                 "The first weekly point appears after the first full Mon-Sat week of collection.</div>")
    payload = json.dumps({k: p[k] for k in ("series", "nowcast", "backtest_all", "dpi_weekly", "dpi_legacy_weekly")}
                         ).replace("</", "<\\/")
    qn = nc["quarter"]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><title>Salik revenue nowcast</title><script src="{CHARTJS}"></script><style>{CSS}</style></head>
<body><div class="wrap">
<header><h1>Salik (DFM: SALIK) revenue nowcast</h1>
<p>Anchored on reported quarters, adjusted by a traffic congestion signal. Ranges, not point claims. Built {html.escape(p['generated_at_utc'][:16])} UTC; this page does not refresh itself.</p></header>
<div class="kpis">{_kpis(p)}</div>
<section><h2>Quarterly toll revenue, reported vs nowcast</h2><p class="sub">AED m, Q1-2022 onward. Bar is reported; the dark bar is the {html.escape(nc['target'])} bear to bull range with the base case marked. Variable tariff from 31 Jan 2025.</p>
<div class="chart"><canvas id="c1"></canvas></div></section>
<section><h2>Quarterly chargeable trips, reported vs nowcast</h2><p class="sub">Million trips. Break at 2025: earlier quarters are revenue-generating trips, later ones the wider chargeable definition. Do not read growth across the break.</p>
<div class="chart"><canvas id="c2"></canvas></div></section>
<section><h2>{html.escape(nc['target'])} and FY-{nc['fy']['year']} scenarios</h2><p class="sub">Mode: {html.escape(qn['mode'])}. Anchor {html.escape(qn['last_reported'])} growth {qn['g_last']['chargeable']:+.1%} chargeable, {qn['g_last']['toll']:+.1%} toll, applied to {html.escape(nowcast.prior_year(nc['target']))}.</p>
<div class="tw"><table><tr><th class="l">Scenario</th><th>Chargeable m</th><th>AED 6 m</th><th>AED 4 m</th><th>Toll, trips path</th><th>Toll, toll path</th><th>Total revenue</th><th>FY total revenue</th></tr>
{"".join(f"<tr><td class='l'>{s}</td><td>{_f(qn['scenarios'][s]['chargeable_m'])}</td><td>{_f(qn['scenarios'][s]['peak_m'])}</td><td>{_f(qn['scenarios'][s]['offpeak_m'])}</td><td>{_f(qn['scenarios'][s]['toll_trips_path'], 0)}</td><td>{_f(qn['scenarios'][s]['toll_toll_path'], 0)}</td><td>{_f(qn['scenarios'][s]['total_rev'], 0)}</td><td>{_f(nc['fy']['total_rev'][s], 0)}</td></tr>" for s in ('bear', 'base', 'bull'))}
</table></div></section>
<section><h2>Back-test</h2><p class="sub">Each quarter forecast from the previous one with the same rules. Red bars are errors above 6%, the width of the trend-mode band (&plusmn;6pp of growth). The 2025+ quarters are the shock period, so large misses are information. Mean absolute error: {_f(p['backtest_summary_all']['mape_pct'])}% over {p['backtest_summary_all']['n']} quarters.</p>
<div class="cols"><div class="chart sm"><canvas id="c3"></canvas></div><div>{_bt_table(p)}</div></div></section>
<section><h2>Demand Pressure Index</h2><p class="sub">Weekly, Mon-Sat. Minutes of peak-window congestion (speed below 70% of free flow), weight-averaged across points that pass the 60% coverage gate.</p>{dpi_block}
<h2 style="margin-top:16px">Congestion by weekday and hour</h2><p class="sub">Share of valid slots below 70% of free flow, all points, Dubai time.</p>{_heatmap(p)}</section>
<section><h2>Gates and points</h2><p class="sub">10 gates, 20 points. {unv} Points on the same segment return the same TomTom reading, so there are fewer independent signals than points.</p>{_gates(p)}</section>
<section><h2>Data health</h2><p class="sub">7-day slot coverage {_f(h['coverage_7d_pct'], 0, suf='%')}. API errors last 7 days: {hd['errors_7d']}. Quota used today: {hd['quota_used_today']} of {hd['quota_budget']}.</p></section>
<section><h2>Method and caveats</h2><ul class="m">
<li><b>Anchor and adjust.</b> Last reported year-on-year growth is applied to the same quarter a year earlier, so seasonality, Ramadan timing and the tariff regime carry over. Recovery mode closes part of the gap (bear -50%, base 50%, bull 100%); trend mode uses &plusmn;6pp.</li>
<li><b>Traffic is a tilt, not a driver.</b> TomTom gives speed, not vehicle counts, and speed stays near free flow below capacity. The tilt label never changes a number until a calibration is approved.</li>
<li><b>Shared segments.</b> Segments run 3 to 20 km and several gates share one, so independent signals are far fewer than 20.</li>
<li><b>Variable tariff.</b> AED 6 peak, AED 4 off-peak, free overnight; Ramadan and holiday schedules differ. Toll = 6 x peak + 4 x off-peak trips, cross-checked against reported toll revenue.</li>
<li><b>Sources.</b> Reported figures come from press coverage and derivations and must be confirmed against Salik investor relations. Pre-2025 history is from a separate workbook with a different trip measure.</li></ul></section>
<footer>Not investment advice.</footer></div>
<script type="application/json" id="d">{payload}</script><script>{JS}</script></body></html>"""


def build(out_dir: Path | None = None, raw_dir: Path = RAW_DIR, now: datetime | None = None,
          legacy_path: Path = LEGACY_CSV, ref_dir: Path = REF_DIR) -> dict[str, Any]:
    """Build ``index.html`` and ``data/site.json`` into ``out_dir`` (default ``public/``)."""
    out = Path(out_dir) if out_dir else REPO_ROOT / "public"
    now = now or datetime.now(DUBAI_TZ)
    cfg = features.load_model_cfg(ref_dir / "model.yaml")
    legacy = pd.read_csv(legacy_path) if Path(legacy_path).exists() else pd.DataFrame()
    hist_path = ref_dir / "history_pre2025.csv"
    payload = build_payload(features.load_raw(raw_dir), legacy, load_reported(ref_dir / "reported.csv"),
                            load_points(ref_dir / "gates.yaml"), load_calendar(ref_dir), cfg, now,
                            load_reported(hist_path) if hist_path.exists() else None)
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
