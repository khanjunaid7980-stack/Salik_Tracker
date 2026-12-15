"""Per point, per Dubai date, per window (peak, offpeak) congestion features.

Rules (PROMPT.md Phase 3):

* ``expected_slots`` comes from the tariff engine, ``observed_slots`` counts valid
  measurements only (no error, positive current and free-flow speed).
* ``coverage = observed / expected``. Below ``coverage_min`` every metric of that
  window is NaN. Raw snapshots are never summed and never scaled by poll counts.
* ``r = min(current / freeflow, 1)``, ``tti = current_tt / freeflow_tt``.
* ``congested_minutes = 15 * count(r < r_threshold)`` over observed slots.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from salik.calendar import Calendar
from salik.config import DUBAI_TZ, RAW_DIR, SLOT_MINUTES, load_yaml, REF_DIR
from salik.tariffs import day_type, window

WINDOWS = ("peak", "offpeak")
FEATURE_COLUMNS = [
    "point_id", "gate_id", "date", "window", "day_type", "expected_slots", "observed_slots",
    "coverage", "congested_minutes", "mean_r", "mean_tti", "closure_slots",
]


def load_model_cfg(path: Path | None = None) -> dict:
    """Load ``ref/model.yaml``."""
    return load_yaml(Path(path) if path else REF_DIR / "model.yaml")


def load_raw(raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Concatenate every ``data/raw/YYYY/MM/*.csv`` (empty frame if none)."""
    files = sorted(Path(raw_dir).glob("*/*/*.csv"))
    if not files:
        return pd.DataFrame()
    return pd.concat((pd.read_csv(f, dtype={"zoom": "Int64"}) for f in files), ignore_index=True)


def expected_slot_counts(day: date, cal: Calendar) -> dict[str, int]:
    """Number of 15-minute Dubai slots per window on ``day`` (peak, offpeak, free)."""
    out = {"peak": 0, "offpeak": 0, "free": 0}
    t = datetime(day.year, day.month, day.day, tzinfo=DUBAI_TZ)
    for _ in range(24 * 60 // SLOT_MINUTES):
        out[window(t, cal)] += 1
        t += timedelta(minutes=SLOT_MINUTES)
    return out


def _prepare(raw: pd.DataFrame, cal: Calendar) -> pd.DataFrame:
    df = raw.copy()
    slot = pd.to_datetime(df["slot_dubai"].str[:19])
    df["date"] = slot.dt.date
    for c in ("current_speed_kmph", "freeflow_speed_kmph", "current_tt_s", "freeflow_tt_s", "road_closure"):
        df[c] = pd.to_numeric(df.get(c), errors="coerce")
    err = df["error"].astype("object").fillna("").astype(str) if "error" in df else pd.Series("", index=df.index)
    df["valid"] = (err == "") & (df["current_speed_kmph"] > 0) & (df["freeflow_speed_kmph"] > 0)
    # Re-derive the window from the tariff engine so legacy rows (no window column) work.
    df["window"] = [window(s.to_pydatetime().replace(tzinfo=DUBAI_TZ), cal) for s in slot]
    df["r"] = np.where(df["valid"], np.minimum(df["current_speed_kmph"] / df["freeflow_speed_kmph"], 1.0), np.nan)
    df["tti"] = np.where(df["valid"] & (df["freeflow_tt_s"] > 0),
                         df["current_tt_s"] / df["freeflow_tt_s"], np.nan)
    return df


def compute_features(raw: pd.DataFrame, cal: Calendar, cfg: dict) -> pd.DataFrame:
    """Features per (point, date, window). Windows below ``coverage_min`` get NaN metrics.

    Only dates and points that appear in ``raw`` are returned (a date with no
    polls at all has no row; the DPI treats it as missing).
    """
    if raw.empty:
        return pd.DataFrame(columns=FEATURE_COLUMNS)
    thr, cov_min = cfg["r_threshold"], cfg["coverage_min"]
    df = _prepare(raw, cal)
    df = df[df["window"].isin(WINDOWS)]
    exp_cache: dict[date, dict[str, int]] = {}
    recs = []
    for (pid, gid, d, w), g in df.groupby(["point_id", "gate_id", "date", "window"], sort=True):
        exp = exp_cache.setdefault(d, expected_slot_counts(d, cal))[w]
        v = g[g["valid"]].drop_duplicates("slot_dubai")
        obs = len(v)
        cov = obs / exp if exp else float("nan")
        ok = cov >= cov_min
        recs.append({
            "point_id": pid, "gate_id": gid, "date": d, "window": w,
            "day_type": day_type(datetime(d.year, d.month, d.day, tzinfo=DUBAI_TZ), cal),
            "expected_slots": exp, "observed_slots": obs, "coverage": cov,
            "congested_minutes": SLOT_MINUTES * int((v["r"] < thr).sum()) if ok else np.nan,
            "mean_r": float(v["r"].mean()) if ok else np.nan,
            "mean_tti": float(v["tti"].mean()) if ok and v["tti"].notna().any() else np.nan,
            "closure_slots": int((v["road_closure"] > 0).sum()) if ok else np.nan,
        })
    return pd.DataFrame(recs, columns=FEATURE_COLUMNS)
