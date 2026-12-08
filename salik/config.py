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

#: Dubai is fixed UTC+4 with no DST.
DUBAI_TZ = timezone(timedelta(hours=4))
UTC = timezone.utc

SLOT_MINUTES = 15
#: Hard cap on TomTom calls per Dubai calendar day (free tier is 2,500).
DAILY_CALL_BUDGET = 2300
RAW_SCHEMA_VERSION = "1"


def load_yaml(path: Path) -> Any:
    """Load a YAML file and return the parsed object."""
    with Path(path).open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)
