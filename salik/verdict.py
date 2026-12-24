"""Is Salik traffic rising or falling this quarter, against the last one?

Like for like only: same point, same hour, weekdays 16:00-20:00, normal weeks (no school
break, public holiday or Ramadan). The measure is the share of readings below 70% of free
flow, confirmed by speed. Two series are never mixed: the 20 gate points, and the old 8
points with their April to December 2026 history. The gate points answer once they have both
quarters; until then the old points do.

Each quarter's call is saved in ``data/calls.csv`` and scored against Salik's reported paid
trips. Run ``python -m salik.verdict`` to print the current call.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from salik.calendar import Calendar, load_calendar
from salik.config import CALLS_CSV, DATA_DIR, OLD_RAW_DIR, RAW_DIR, REF_DIR
from salik.features import load_model_cfg, load_raw
from salik.gates import Point, load_old_points, load_points
from salik.reported import load_reported, quarter_of, shift_quarter
from salik.tariffs import to_dubai

HISTORY_CSV = DATA_DIR / "traffic_log.csv"  # read only
HOURS = (16, 20)
NOT_ENOUGH = "Not enough data"
SERIES_LABEL = {"gates": "20 gate points", "old8": "8 old points"}
READING_COLUMNS = ["point_id", "time", "speed", "freeflow"]
CALL_COLUMNS = [
    "quarter", "compared_with", "series", "call", "evenings", "evenings_prior",
    "slow_pct", "slow_pct_prior", "speed_chg_pct", "as_of", "basis",
]


def _readings(df: pd.DataFrame, point_id, time, speed, freeflow) -> pd.DataFrame:
    return pd.DataFrame({
        "point_id": point_id, "time": time,
        "speed": pd.to_numeric(df[speed], errors="coerce"),
        "freeflow": pd.to_numeric(df[freeflow], errors="coerce"),
    })


def from_raw(raw: pd.DataFrame) -> pd.DataFrame:
    """Readings from collector rows (``data/raw`` or ``data/old8``)."""
    if raw.empty:
        return pd.DataFrame(columns=READING_COLUMNS)
    raw = raw[raw["error"].astype("object").fillna("").astype(str) == ""]
    return _readings(raw, raw["point_id"], pd.to_datetime(raw["slot_dubai"].str[:19]),
                     "current_speed_kmph", "freeflow_speed_kmph")


def from_history(path: Path, points: list[Point]) -> pd.DataFrame:
    """Readings from the April to December 2026 log, keyed by the old point ids."""
    if not Path(path).exists():
        return pd.DataFrame(columns=READING_COLUMNS)
    df = pd.read_csv(path)
    ids = df["gate_name"].map({p.gate_name: p.point_id for p in points})
    return _readings(df, ids, pd.to_datetime(df["timestamp"].str[:19]),
                     "current_speed_kmph", "freeflow_speed_kmph").dropna(subset=["point_id"])


def evening_readings(readings: pd.DataFrame, cal: Calendar, slow_ratio: float) -> pd.DataFrame:
    """Valid weekday 16-20 readings in normal weeks, one per point and half hour."""
    r = readings[(readings["speed"] > 0) & (readings["freeflow"] > 0)].copy()
    if not r.empty:
        t = r["time"].dt
        r = r[(t.day_of_week < 5) & (t.hour >= HOURS[0]) & (t.hour < HOURS[1])]
    if not r.empty:
        normal = {d: cal.is_normal_week(d) for d in set(r["time"].dt.date)}
        r = r[r["time"].dt.date.map(normal)]
    if r.empty:
        return r.assign(date=[], hour=[], quarter=[], slow=[])
    r = r.sort_values("time")
    r = r[~r.assign(half=r["time"].dt.floor("30min")).duplicated(["point_id", "half"])]
    r["date"], r["hour"] = r["time"].dt.date, r["time"].dt.hour
    r["quarter"] = r["date"].map(quarter_of)
    r["slow"] = (r["speed"] / r["freeflow"] < slow_ratio).astype(float)
    return r


def compare(readings: pd.DataFrame, weights: dict[str, float], quarter: str, prior: str,
            cfg: dict) -> dict:
    """One like-for-like comparison of ``quarter`` with ``prior``. ``readings`` = evening readings."""
    c = cfg["verdict"]
    out = {"quarter": quarter, "compared_with": prior, "call": NOT_ENOUGH,
           "evenings": int(readings.loc[readings["quarter"] == quarter, "date"].nunique()),
           "evenings_prior": int(readings.loc[readings["quarter"] == prior, "date"].nunique()),
           "slow_pct": None, "slow_pct_prior": None, "speed_chg_pct": None}
    r = readings[readings["quarter"].isin([quarter, prior]) & readings["point_id"].isin(weights)]
    if r.empty:
        return out
    # each evening counts once per point and hour, however often it was polled
    day = r.groupby(["point_id", "hour", "quarter", "date"])[["slow", "speed", "freeflow"]].mean()
    cell = day.groupby(["point_id", "hour", "quarter"]).agg(
        slow=("slow", "mean"), speed=("speed", "mean"), freeflow=("freeflow", "median"), n=("slow", "size"))
    cell = cell[cell["n"] >= c["min_cell_evenings"]]
    if not {quarter, prior} <= set(cell.index.get_level_values("quarter")):
        return out
    pair = cell.xs(quarter, level="quarter").join(
        cell.xs(prior, level="quarter").add_suffix("_prior"), how="inner")
    if pair.empty:
        return out
    pt = pair.groupby(level="point_id")[["slow", "slow_prior", "speed", "speed_prior",
                                         "freeflow", "freeflow_prior"]].mean()
    pt = pt[(pt["freeflow"] / pt["freeflow_prior"] - 1).abs() <= c["freeflow_tolerance"]]
    if pt.empty:
        return out
    w = pt.index.map(weights).to_numpy(dtype=float)

    def mean(s):
        return float((s * w).sum() / w.sum())

    used = day.reset_index().merge(pair.index.to_frame(index=False), on=["point_id", "hour"])
    used = used[used["point_id"].isin(pt.index)]
    evenings = used.groupby("quarter")["date"].nunique()
    out.update(evenings=int(evenings.get(quarter, 0)), evenings_prior=int(evenings.get(prior, 0)),
               slow_pct=100 * mean(pt["slow"]), slow_pct_prior=100 * mean(pt["slow_prior"]),
               speed_chg_pct=100 * mean(pt["speed"] / pt["speed_prior"] - 1))
    if (min(out["evenings"], out["evenings_prior"]) < c["min_evenings"]
            or w.sum() / sum(weights.values()) < cfg["weight_present_min"]):
        return out
    moved = out["slow_pct"] - out["slow_pct_prior"]
    if moved >= c["share_band_pp"] and out["speed_chg_pct"] < 0:
        out["call"] = "Rising"
    elif moved <= -c["share_band_pp"] and out["speed_chg_pct"] > 0:
        out["call"] = "Falling"
    else:
        out["call"] = "Flat"
    return out


def weights_for(points: list[Point]) -> dict[str, float]:
    """Gate trips split evenly over a gate's points (old points carry their own weight)."""
    per_gate: dict[str, int] = {}
    for p in points:
        per_gate[p.gate_id or p.point_id] = per_gate.get(p.gate_id or p.point_id, 0) + 1
    return {p.point_id: p.weight / per_gate[p.gate_id or p.point_id] for p in points}


def load_series(cal: Calendar, cfg: dict, *, raw_dir: Path = RAW_DIR, old_dir: Path = OLD_RAW_DIR,
                history: Path = HISTORY_CSV, ref_dir: Path = REF_DIR) -> dict[str, tuple]:
    """``{series: (evening readings, weights)}``, each series kept apart."""
    gates, old = load_points(ref_dir / "gates.yaml"), load_old_points(ref_dir / "old_points.yaml")
    parts = [p for p in (from_history(history, old), from_raw(load_raw(old_dir))) if not p.empty]
    old_readings = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=READING_COLUMNS)
    return {
        "gates": (evening_readings(from_raw(load_raw(raw_dir)), cal, cfg["r_threshold"]), weights_for(gates)),
        "old8": (evening_readings(old_readings, cal, cfg["r_threshold"]), weights_for(old)),
    }


def call_for(series: dict[str, tuple], quarter: str, cfg: dict) -> dict:
    """The call for ``quarter``: the gate points if they can answer, otherwise the old points."""
    prior = shift_quarter(quarter, -1)
    results = {name: compare(r, w, quarter, prior, cfg) for name, (r, w) in series.items()}
    name = "gates" if results["gates"]["call"] != NOT_ENOUGH else "old8"
    return {**results[name], "series": name}


def reported_change(reported: pd.DataFrame, quarter: str, cfg: dict) -> tuple[float | None, str | None]:
    """Salik's paid trips, ``quarter`` on the one before: (percent, Rising/Flat/Falling)."""
    trips = reported.set_index("period")["chargeable_trips"]
    prior = shift_quarter(quarter, -1)
    if quarter not in trips.index or prior not in trips.index or pd.isna(trips[[quarter, prior]]).any():
        return None, None
    pct = 100 * (trips[quarter] / trips[prior] - 1)
    band = cfg["verdict"]["reported_band_pct"]
    return float(pct), "Rising" if pct > band else "Falling" if pct < -band else "Flat"


def load_calls(path: Path = CALLS_CSV) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=CALL_COLUMNS)
    return pd.read_csv(path)


def scored(calls: pd.DataFrame, reported: pd.DataFrame, cfg: dict) -> list[dict]:
    """Saved calls with Salik's reported change and hit, miss, pending or no call."""
    out = []
    for rec in calls.to_dict("records"):
        pct, actual = reported_change(reported, rec["quarter"], cfg)
        result = ("no call" if rec["call"] == NOT_ENOUGH else "pending" if actual is None
                  else "hit" if actual == rec["call"] else "miss")
        out.append({**rec, "reported_chg_pct": pct, "reported_call": actual, "result": result})
    return out


def save(path: Path = CALLS_CSV, *, now: datetime | None = None, quarter: str | None = None,
         basis: str = "live", **series_kwargs) -> dict:
    """Write the call for ``quarter`` (default: the current one). Other quarters are never rewritten."""
    ref = series_kwargs.get("ref_dir", REF_DIR)
    cfg, cal = load_model_cfg(ref / "model.yaml"), load_calendar(ref)
    today = to_dubai(now or datetime.now().astimezone()).date()
    res = call_for(load_series(cal, cfg, **series_kwargs), quarter or quarter_of(today), cfg)
    row = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in res.items()}
    row.update(as_of=today.isoformat(), basis=basis)
    calls = load_calls(path)
    rows = [r for r in calls.to_dict("records") if r["quarter"] != row["quarter"]] + [row]
    rows.sort(key=lambda r: (r["quarter"][-4:], r["quarter"][:2]))
    pd.DataFrame(rows, columns=CALL_COLUMNS).to_csv(path, index=False, lineterminator="\n")
    return row


def main() -> int:
    cfg, cal = load_model_cfg(), load_calendar()
    quarter = quarter_of(to_dubai(datetime.now().astimezone()).date())
    res = call_for(load_series(cal, cfg), quarter, cfg)
    print(res)
    print(scored(load_calls(), load_reported(), cfg))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
