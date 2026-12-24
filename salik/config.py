"""Paths, constants and loaders for the ``ref/`` configuration files.

Nothing here runs at import time except defining constants.
"""

from __future__ import annotations

from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REF_DIR = REPO_ROOT / "ref"
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
#: The 8 points of the April to December 2026 collector. A separate series: never mixed with RAW_DIR.
OLD_RAW_DIR = DATA_DIR / "old8"
CALLS_CSV = DATA_DIR / "calls.csv"

#: Dubai is fixed UTC+4 with no DST.
DUBAI_TZ = timezone(timedelta(hours=4))
UTC = timezone.utc

SLOT_MINUTES = 15
#: TomTom's free tier is 20,000 Flow Segment Data calls a month. Counted per Dubai calendar month,
#: retries included. No run starts at or above the soft cap; no call is made at the hard cap.
MONTHLY_SOFT_CAP = 19_000
MONTHLY_HARD_CAP = 20_000
RAW_SCHEMA_VERSION = "1"


def load_yaml(path: Path) -> Any:
    """Load a YAML file and return the parsed object."""
    with Path(path).open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)
