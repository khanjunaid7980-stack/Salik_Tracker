"""Salik reported quarterly disclosures (``ref/reported.csv``) and identity checks.

Units: trips in millions, revenue in AED millions. ``derived=true`` rows are
backed out from reported YoY percentages or subtraction; ``basis=press`` means
the figure comes from news coverage and must be confirmed against Salik IR.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pandas as pd

from salik.config import REF_DIR

NUMERIC_COLS = [
    "total_trips", "chargeable_trips", "peak_trips", "offpeak_trips",
    "zero_trips", "toll_rev", "total_rev",
]
#: Relative tolerance for toll = 6*peak + 4*offpeak.
TOLL_TOLERANCE = 0.005
#: Absolute tolerance (millions) for chargeable = peak + offpeak + zero.
SPLIT_TOLERANCE = 0.1 + 1e-6  # the epsilon absorbs float noise, e.g. 419.4 - 419.3

_QUARTER_RE = re.compile(r"^Q([1-4])-(\d{4})$")


def load_reported(path: Path | None = None) -> pd.DataFrame:
    """Load reported.csv with parsed dates, numeric columns and boolean ``derived``."""
    df = pd.read_csv(Path(path) if path else REF_DIR / "reported.csv")
    for col in NUMERIC_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["start"] = pd.to_datetime(df["start"]).dt.date
    df["end"] = pd.to_datetime(df["end"]).dt.date
    df["derived"] = df["derived"].astype(str).str.lower().eq("true")
    df["note"] = df["note"].fillna("")
    return df


def parse_quarter(label: str) -> tuple[int, int]:
    """``"Q3-2026"`` -> ``(2026, 3)``. Raises ValueError for non-quarter labels."""
    m = _QUARTER_RE.match(label)
    if not m:
        raise ValueError(f"not a quarter label: {label!r}")
    return int(m.group(2)), int(m.group(1))


def quarter_label(year: int, q: int) -> str:
    """``(2026, 3)`` -> ``"Q3-2026"``."""
    return f"Q{q}-{year}"


def quarter_of(day: date) -> str:
    """Quarter label of a calendar date."""
    return quarter_label(day.year, (day.month - 1) // 3 + 1)


def shift_quarter(label: str, n: int) -> str:
    """Move ``n`` quarters (negative for earlier). ``shift_quarter("Q1-2026", -1) == "Q4-2025"``."""
    year, q = parse_quarter(label)
    idx = year * 4 + (q - 1) + n
    return quarter_label(idx // 4, idx % 4 + 1)


def prior_year(label: str) -> str:
    """Same quarter one year earlier (T-4)."""
    return shift_quarter(label, -4)


def quarter_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Only single-quarter rows (drops FY and 9M aggregates), ordered by time."""
    mask = df["period"].str.match(_QUARTER_RE)
    out = df[mask].copy()
    out["_k"] = out["period"].map(lambda p: parse_quarter(p)[0] * 4 + parse_quarter(p)[1])
    return out.sort_values("_k").drop(columns="_k").reset_index(drop=True)


def check_identities(df: pd.DataFrame) -> pd.DataFrame:
    """Per-row identity checks, one output row per applicable check.

    * ``toll``: ``toll_rev`` vs ``6*peak + 4*offpeak``, relative gap within 0.5%
      (needs peak, offpeak and toll_rev).
    * ``split``: ``chargeable`` vs ``peak + offpeak + zero``, absolute gap within
      0.1 million (needs all four).

    Columns: period, check, expected, reported, gap, gap_pct, passed.
    """
    recs = []
    for _, r in df.iterrows():
        if pd.notna(r.peak_trips) and pd.notna(r.offpeak_trips) and pd.notna(r.toll_rev):
            exp = 6 * r.peak_trips + 4 * r.offpeak_trips
            gap_pct = (exp / r.toll_rev - 1) * 100
            recs.append((r.period, "toll", exp, r.toll_rev, exp - r.toll_rev, gap_pct,
                         abs(gap_pct) <= TOLL_TOLERANCE * 100))
        if all(pd.notna(r[c]) for c in ("chargeable_trips", "peak_trips", "offpeak_trips", "zero_trips")):
            exp = r.peak_trips + r.offpeak_trips + r.zero_trips
            gap = exp - r.chargeable_trips
            recs.append((r.period, "split", exp, r.chargeable_trips, gap,
                         gap / r.chargeable_trips * 100, abs(gap) <= SPLIT_TOLERANCE))
    return pd.DataFrame(recs, columns=["period", "check", "expected", "reported", "gap", "gap_pct", "passed"])
