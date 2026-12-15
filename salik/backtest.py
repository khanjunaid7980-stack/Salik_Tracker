"""Rolling-origin backtest: forecast each reported quarter Q from Q-1 with the same rules."""

from __future__ import annotations

import pandas as pd

from salik.nowcast import SCENARIOS, nowcast_quarter
from salik.reported import prior_year, shift_quarter


def backtest(q: pd.DataFrame, cfg: dict, metric: str = "chargeable_m", exclude: tuple[str, ...] = ()) -> pd.DataFrame:
    """One row per forecastable quarter. ``q`` = single-quarter rows (see ``reported.quarter_rows``).

    ``metric`` is ``chargeable_m`` (trips, millions) or ``toll_trips_path`` (AED m).
    ``exclude`` skips quarters distorted by a network change (for example new gates).
    Columns: period, mode, actual, bear, base, bull, error_pct (base), in_range.
    Large errors in a shock quarter are information, not a bug.
    """
    actual_col = {"chargeable_m": "chargeable_trips", "toll_trips_path": "toll_rev"}[metric]
    have = set(q.loc[q["chargeable_trips"].notna() & q["toll_rev"].notna(), "period"])
    recs = []
    for p in q["period"]:
        last = shift_quarter(p, -1)
        if p in exclude or p not in have or last not in have or prior_year(p) not in have or prior_year(last) not in have:
            continue
        nq = nowcast_quarter(q, p, last, cfg)
        act = float(q.loc[q["period"] == p, actual_col].iloc[0])
        v = {s: nq["scenarios"][s][metric] for s in SCENARIOS}
        lo, hi = min(v.values()), max(v.values())
        recs.append({"period": p, "mode": nq["mode"], "actual": act, **v,
                     "error_pct": (v["base"] / act - 1) * 100, "in_range": lo <= act <= hi})
    return pd.DataFrame(recs, columns=["period", "mode", "actual", "bear", "base", "bull", "error_pct", "in_range"])


def summary(bt: pd.DataFrame) -> dict[str, float]:
    """MAPE of the base case and share of quarters inside the bear-bull range."""
    if bt.empty:
        return {"n": 0, "mape_pct": float("nan"), "in_range_share": float("nan"), "bias_pct": float("nan")}
    return {"n": len(bt), "mape_pct": float(bt["error_pct"].abs().mean()),
            "bias_pct": float(bt["error_pct"].mean()), "in_range_share": float(bt["in_range"].mean())}
