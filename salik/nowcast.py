"""Anchor-and-adjust revenue nowcast (PROMPT.md Phase 4, DECISIONS.md item 5).

Target quarter T is the first quarter with no reported data; L is the last
reported quarter. Scenario growth is applied to the same quarter a year earlier
(T-4), so seasonality, Ramadan timing and the tariff regime are inherited from the
base quarter rather than modelled. Traffic data (DPI) only produces a *tilt label*;
it never changes a number. Every output is a range, never a point claim.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from salik.reported import parse_quarter, prior_year, quarter_label, shift_quarter

SCENARIOS = ("bear", "base", "bull")
PEAK_AED, OFFPEAK_AED = 6.0, 4.0


def _row(q: pd.DataFrame, period: str) -> pd.Series | None:
    m = q[q["period"] == period]
    return None if m.empty else m.iloc[0]


def _yoy(q: pd.DataFrame, period: str, col: str) -> float:
    cur, base = _row(q, period), _row(q, prior_year(period))
    if cur is None or base is None or pd.isna(cur[col]) or pd.isna(base[col]) or base[col] == 0:
        raise ValueError(f"cannot compute YoY of {col} for {period}")
    return float(cur[col] / base[col] - 1)


def last_reported(q: pd.DataFrame) -> str:
    """Latest quarter with both chargeable trips and toll revenue."""
    ok = q[q["chargeable_trips"].notna() & q["toll_rev"].notna()]
    return str(ok.iloc[-1]["period"])


def choose_mode(g_last: float, cfg: dict) -> str:
    """``auto`` -> recovery if the last YoY is negative, else trend."""
    mode = cfg["scenario_mode"]
    if mode == "auto":
        return "recovery" if g_last < 0 else "trend"
    return mode


def scenario_growth(g_last: float, mode: str, cfg: dict) -> dict[str, float]:
    """Growth per scenario. Recovery: ``g_s = g_last * (1 - closure_s)``. Trend: ``g_last +/- spread``."""
    if mode == "recovery":
        return {s: g_last * (1 - cfg["recovery"][f"{s}_closure"]) for s in SCENARIOS}
    if mode == "trend":
        sp = cfg["trend"]["spread_pp"] / 100.0
        return {"bear": g_last - sp, "base": g_last, "bull": g_last + sp}
    raise ValueError(f"unknown scenario mode {mode!r}")


def mix_from(row: pd.Series | None) -> dict[str, float] | None:
    """Peak/offpeak/zero shares of chargeable trips, or None if the split is not reported."""
    if row is None or any(pd.isna(row[c]) for c in ("chargeable_trips", "peak_trips", "offpeak_trips")):
        return None
    ch = float(row["chargeable_trips"])
    peak, off = float(row["peak_trips"]) / ch, float(row["offpeak_trips"]) / ch
    return {"peak": peak, "offpeak": off, "zero": 1 - peak - off}


def nowcast_quarter(q: pd.DataFrame, target: str, last: str, cfg: dict) -> dict[str, Any]:
    """Scenario nowcast of one target quarter anchored on ``last``. ``q`` = single-quarter rows."""
    g_ch, g_toll = _yoy(q, last, "chargeable_trips"), _yoy(q, last, "toll_rev")
    mode = choose_mode(g_ch, cfg)
    gs_ch, gs_toll = scenario_growth(g_ch, mode, cfg), scenario_growth(g_toll, mode, cfg)
    base, lrow = _row(q, prior_year(target)), _row(q, last)
    if base is None or pd.isna(base["chargeable_trips"]) or pd.isna(base["toll_rev"]):
        raise ValueError(f"no reported base quarter {prior_year(target)} for {target}")
    mix = mix_from(_row(q, prior_year(target))) if cfg["mix_source"] == "same_quarter_prior_year" else None
    mix_src = prior_year(target) if mix else last
    mix = mix or mix_from(lrow)
    nontoll = float(lrow["total_rev"] - lrow["toll_rev"]) if pd.notna(lrow["total_rev"]) else None
    out: dict[str, Any] = {"target": target, "last_reported": last, "mode": mode,
                           "g_last": {"chargeable": g_ch, "toll": g_toll},
                           "mix_source": mix_src if mix else "average_revenue_per_trip",
                           "nontoll_aedm": nontoll, "scenarios": {}}
    for s in SCENARIOS:
        ch = float(base["chargeable_trips"]) * (1 + gs_ch[s])
        if mix:
            peak, off = ch * mix["peak"], ch * mix["offpeak"]
            toll_trips = PEAK_AED * peak + OFFPEAK_AED * off
        else:  # pre-variable-pricing history: no split, use last quarter's AED per chargeable trip
            peak = off = float("nan")
            toll_trips = ch * float(lrow["toll_rev"] / lrow["chargeable_trips"])
        toll_toll = float(base["toll_rev"]) * (1 + gs_toll[s])
        out["scenarios"][s] = {
            "growth_chargeable": gs_ch[s], "growth_toll": gs_toll[s],
            "chargeable_m": ch, "peak_m": peak, "offpeak_m": off,
            "toll_trips_path": toll_trips, "toll_toll_path": toll_toll,
            "paths_gap_pct": (toll_trips / toll_toll - 1) * 100,
            "paths_flag": abs(toll_trips / toll_toll - 1) > 0.02,
            "total_rev": None if nontoll is None else toll_trips + nontoll,
        }
    return out


def fy_nowcast(rep: pd.DataFrame, q: pd.DataFrame, target: str, last: str, cfg: dict) -> dict[str, Any]:
    """Full-year total revenue: reported YTD (9M row if quarters are incomplete) + nowcast of the rest."""
    year, tq = parse_quarter(target)
    fy = {s: 0.0 for s in SCENARIOS}
    done = [quarter_label(year, k) for k in range(1, tq)]
    ytd_row = _row(rep.set_index("period", drop=False).reset_index(drop=True), f"9M-{year}") if tq == 4 else None
    if ytd_row is not None and pd.notna(ytd_row["total_rev"]):
        ytd = float(ytd_row["total_rev"])
    else:
        vals = [(_row(q, p)["total_rev"] if _row(q, p) is not None else float("nan")) for p in done]
        if any(math.isnan(v) for v in vals):
            raise ValueError(f"reported total revenue incomplete for year-to-date before {target}")
        ytd = float(sum(vals))
    for s in SCENARIOS:
        fy[s] = ytd
    detail = {}
    for k in range(tq, 5):
        p = quarter_label(year, k)
        nq = nowcast_quarter(q, p, last, cfg)
        detail[p] = nq
        if nq["nontoll_aedm"] is None:
            raise ValueError(f"no reported non-toll revenue in {last}; cannot assemble FY total revenue")
        for s in SCENARIOS:
            fy[s] += nq["scenarios"][s]["total_rev"]
    prev = _row(rep, f"FY-{year - 1}")
    prev_total = float(prev["total_rev"]) if prev is not None and pd.notna(prev["total_rev"]) else None
    return {"year": year, "ytd_reported": ytd, "total_rev": fy, "quarters": detail, "prior_fy_total": prev_total,
            "base_vs_prior_fy_pct": None if prev_total is None else (fy["base"] / prev_total - 1) * 100}


def tilt(weekly_headline: pd.DataFrame, target_start, last_start, cfg: dict,
         calibration_overlap: int = 0) -> dict[str, Any]:
    """Tilt label from quarter-to-date DPI vs the same number of weeks at the start of L.

    ``weekly_headline`` has columns ``period`` (Monday date) and ``dpi``. The label
    is informational only; it NEVER changes a number, calibrated or not.
    """
    thr = cfg["tilt_threshold_pct"]
    uncal = calibration_overlap < cfg["min_overlap_quarters_for_calibration"]
    res: dict[str, Any] = {"label": "no data", "delta_dpi_pct": None, "weeks_compared": 0,
                           "uncalibrated": uncal, "changes_numbers": False,
                           "basis": "QoQ, not seasonally adjusted"}
    if weekly_headline is None or weekly_headline.empty:
        return res
    w = weekly_headline.dropna(subset=["dpi"]).sort_values("period")
    cur = w[w["period"] >= target_start]
    if cur.empty:
        return res
    n = len(cur)
    old = w[(w["period"] >= last_start) & (w["period"] < target_start)].head(n)
    if len(old) < n or old["dpi"].mean() == 0:
        return res
    delta = (cur["dpi"].mean() / old["dpi"].mean() - 1) * 100
    label = "supports bull" if delta > thr else "supports bear" if delta < -thr else "neutral"
    res.update(label=label, delta_dpi_pct=float(delta), weeks_compared=n)
    return res


def calibration(q_reported: pd.DataFrame, q_dpi: pd.DataFrame, cfg: dict) -> dict[str, float] | None:
    """OLS of YoY chargeable growth on YoY DPI growth. None until enough overlap.

    Not used for any number until the user approves.
    """
    if q_dpi is None or q_dpi.empty:
        return None
    rows = []
    for p in q_dpi["period"]:
        try:
            gy = _yoy(q_reported, p, "chargeable_trips")
        except ValueError:
            continue
        d, d0 = q_dpi.set_index("period")["dpi"], None
        base = prior_year(p)
        if base in d.index and d[base] > 0 and pd.notna(d[p]):
            rows.append((d[p] / d[base] - 1, gy))
    if len(rows) < cfg["min_overlap_quarters_for_calibration"]:
        return None
    x, y = zip(*rows)
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    if sxx == 0:
        return None
    slope = sum((a - mx) * (b - my) for a, b in zip(x, y)) / sxx
    icpt = my - slope * mx
    ss_res = sum((b - (icpt + slope * a)) ** 2 for a, b in zip(x, y))
    ss_tot = sum((b - my) ** 2 for b in y)
    return {"slope": slope, "intercept": icpt, "r2": 1 - ss_res / ss_tot if ss_tot else float("nan"), "n": n}


def run(rep: pd.DataFrame, cfg: dict, tilt_info: dict | None = None) -> dict[str, Any]:
    """Quarter and FY nowcast for the first unreported quarter."""
    from salik.reported import quarter_rows
    q = quarter_rows(rep)
    last = last_reported(q)
    target = shift_quarter(last, 1)
    return {"target": target, "quarter": nowcast_quarter(q, target, last, cfg),
            "fy": fy_nowcast(rep, q, target, last, cfg), "tilt": tilt_info}


def render_markdown(res: dict[str, Any], bt: pd.DataFrame) -> str:
    """One-page analyst summary."""
    qn, fy, t = res["quarter"], res["fy"], res["tilt"] or {}
    sc = qn["scenarios"]
    lines = [f"# Salik nowcast: {res['target']}", "",
             f"Anchor: {qn['last_reported']} reported. Mode: {qn['mode']}. "
             f"YoY chargeable {qn['g_last']['chargeable']:+.1%}, toll {qn['g_last']['toll']:+.1%}.", "",
             "| Scenario | Chargeable (m) | Peak (m) | Offpeak (m) | Toll, trips path (AED m) | Toll, toll path (AED m) | Total revenue (AED m) |",
             "|---|---|---|---|---|---|---|"]
    for s in SCENARIOS:
        v = sc[s]
        lines.append(f"| {s} | {v['chargeable_m']:.1f} | {v['peak_m']:.1f} | {v['offpeak_m']:.1f} | "
                     f"{v['toll_trips_path']:.0f} | {v['toll_toll_path']:.0f} | {v['total_rev']:.0f} |")
    lines += ["", f"FY-{fy['year']} total revenue (AED m): bear {fy['total_rev']['bear']:.0f}, "
              f"base {fy['total_rev']['base']:.0f}, bull {fy['total_rev']['bull']:.0f} "
              f"(base vs FY-{fy['year'] - 1}: {fy['base_vs_prior_fy_pct']:+.1f}%).",
              f"Tilt: {t.get('label', 'no data')} ({'uncalibrated, ' if t.get('uncalibrated', True) else ''}"
              "informational only, no number depends on it).", "",
              "## Backtest (base case, chargeable trips)", "",
              "| Quarter | Mode | Actual | Bear | Base | Bull | Base error | Inside range |", "|---|---|---|---|---|---|---|---|"]
    for _, r in bt.iterrows():
        lines.append(f"| {r.period} | {r['mode']} | {r.actual:.1f} | {r.bear:.1f} | {r.base:.1f} | {r.bull:.1f} | "
                     f"{r.error_pct:+.1f}% | {'yes' if r.in_range else 'no'} |")
    lines += ["", "**What would change my mind:** a Q4 print outside the bear-bull range, a change in the peak/offpeak "
              "mix of more than a few points, or a sustained move in weekly DPI of more than "
              "the tilt threshold once the DPI series is calibrated."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Write ``public/data/nowcast.json`` and ``reports/nowcast.md`` from ref/ data."""
    import json
    from pathlib import Path
    from salik.backtest import backtest
    from salik.config import REPO_ROOT
    from salik.features import load_model_cfg
    from salik.reported import load_reported, quarter_rows
    rep, cfg = load_reported(), load_model_cfg()
    res = run(rep, cfg, tilt(None, None, None, cfg))
    bt = backtest(quarter_rows(rep), cfg)
    (REPO_ROOT / "public" / "data").mkdir(parents=True, exist_ok=True)
    (REPO_ROOT / "reports").mkdir(exist_ok=True)
    payload = {"nowcast": res, "backtest": bt.to_dict("records"),
               "generated_at": pd.Timestamp.now(tz="UTC").isoformat()}
    (REPO_ROOT / "public" / "data" / "nowcast.json").write_text(json.dumps(payload, indent=2, default=float))
    (REPO_ROOT / "reports" / "nowcast.md").write_text(render_markdown(res, bt))
    print(f"wrote nowcast for {res['target']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
