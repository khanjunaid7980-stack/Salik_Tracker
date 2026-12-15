"""Network Demand Pressure Index (DPI).

Daily DPI is the weight-averaged peak-window ``congested_minutes`` across points
with valid data; NaN when the weight present is below ``weight_present_min`` of
the total configured weight. Weekly, monthly and quarterly values are plain means
of valid daily values, kept separate per ``day_type``. The headline is ``mon_sat``.

Points that share a TomTom segment (``poll_group``) each keep their own weight: a
gate's weight stands for its own trips, even if its speed signal is shared.
"""

from __future__ import annotations

import pandas as pd

from salik.reported import quarter_of

HEADLINE_DAY_TYPE = "mon_sat"


def daily_dpi(features: pd.DataFrame, weights: dict[str, float], cfg: dict) -> pd.DataFrame:
    """Daily DPI and peak TTI per (date, day_type).

    ``weights`` maps point_id -> weight for every configured point (the total).
    Columns: date, day_type, dpi, mean_tti_peak, weight_present, points_valid.
    """
    cols = ["date", "day_type", "dpi", "mean_tti_peak", "weight_present", "points_valid"]
    peak = features[features["window"] == "peak"]
    if peak.empty:
        return pd.DataFrame(columns=cols)
    total = float(sum(weights.values()))
    recs = []
    for (d, dt), g in peak.groupby(["date", "day_type"]):
        g = g.assign(w=g["point_id"].map(weights).astype(float))
        v = g[g["congested_minutes"].notna() & g["w"].notna()]
        wp = float(v["w"].sum()) / total if total else 0.0
        if wp < cfg["weight_present_min"] or v.empty:
            dpi = tti = float("nan")
        else:
            dpi = float((v["congested_minutes"] * v["w"]).sum() / v["w"].sum())
            vt = v[v["mean_tti"].notna()]
            tti = float((vt["mean_tti"] * vt["w"]).sum() / vt["w"].sum()) if not vt.empty else float("nan")
        recs.append((d, dt, dpi, tti, wp, len(v)))
    return pd.DataFrame(recs, columns=cols)


def aggregate(daily: pd.DataFrame, freq: str) -> pd.DataFrame:
    """Mean of valid daily DPI per period and day_type. ``freq`` is ``week``, ``month`` or ``quarter``.

    Columns: period, day_type, dpi, mean_tti_peak, valid_days.
    """
    cols = ["period", "day_type", "dpi", "mean_tti_peak", "valid_days"]
    v = daily[daily["dpi"].notna()].copy()
    if v.empty:
        return pd.DataFrame(columns=cols)
    ts = pd.to_datetime(v["date"])
    if freq == "week":
        v["period"] = (ts - pd.to_timedelta(ts.dt.day_of_week, unit="D")).dt.date  # Monday start
    elif freq == "month":
        v["period"] = ts.dt.strftime("%Y-%m")
    elif freq == "quarter":
        v["period"] = v["date"].map(quarter_of)
    else:
        raise ValueError(f"unknown freq {freq!r}")
    out = (v.groupby(["period", "day_type"])
            .agg(dpi=("dpi", "mean"), mean_tti_peak=("mean_tti_peak", "mean"), valid_days=("dpi", "size"))
            .reset_index())
    return out[cols]


def headline(agg: pd.DataFrame) -> pd.DataFrame:
    """Headline series: ``mon_sat`` only."""
    return agg[agg["day_type"] == HEADLINE_DAY_TYPE].reset_index(drop=True)
