"""Convert the legacy ``data/traffic_log.csv`` into raw-schema rows.

Output: ``data/legacy/traffic_log_v1.csv`` with ``schema_version=legacy1`` and
measurement fields only (speeds and confidence; the legacy flow, revenue and
tariff columns are dropped). The legacy file is only ever READ.

* The legacy gate "Al Safa" maps to G02-d1 (assumed; unverified).
* The legacy poll time is floored to a 15-minute slot. Where legacy polls share
  a slot, the first VALID one is kept; a null row is kept only if the slot has
  no valid row (dedupe on slot_utc + point_id).
* Legacy used zoom 10.

Run from the repo root: ``python -m tools.migrate_legacy``.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

from salik.collector import RAW_COLUMNS, iso_dubai, iso_utc, slot_floor
from salik.config import DATA_DIR, REF_DIR, load_yaml

LEGACY_SCHEMA = "legacy1"
LEGACY_ZOOM = 10
GATE_MAP = {
    "Al Barsha": "G01", "Al Safa": "G02", "Jebel Ali": "G04", "Al Garhoud Bridge": "G05",
    "Al Maktoum Bridge": "G06", "Airport Tunnel": "G07", "Al Mamzar North": "G08",
    "Al Mamzar South": "G09",
}
SRC = DATA_DIR / "traffic_log.csv"
DST = DATA_DIR / "legacy" / "traffic_log_v1.csv"


def migrate(src: Path = SRC, dst: Path = DST, gates_path: Path = REF_DIR / "gates.yaml") -> dict:
    """Write the migrated file and return counts.

    Where several legacy polls share a (slot, point), keep the first VALID one;
    keep a null row only if the slot has no valid row. Output keeps the original
    row order.
    """
    pair = {g["gate_id"]: g["pair_id"] or "" for g in load_yaml(gates_path)["gates"]}
    rows: list[dict] = []
    chosen: dict[tuple[str, str], int] = {}  # key -> index into rows
    with src.open(newline="", encoding="utf-8") as fin:
        for r in csv.DictReader(fin):
            gate_id = GATE_MAP.get(r["gate_name"])
            if gate_id is None:
                raise ValueError(f"unknown legacy gate name: {r['gate_name']!r}")
            polled = datetime.strptime(r["timestamp"], "%Y-%m-%d %H:%M:%S %z")
            slot = slot_floor(polled)
            key = (iso_utc(slot), f"{gate_id}-d1")
            row = {c: "" for c in RAW_COLUMNS}
            row.update(schema_version=LEGACY_SCHEMA, slot_utc=key[0], slot_dubai=iso_dubai(slot),
                       polled_at_utc=iso_utc(polled), point_id=key[1], gate_id=gate_id,
                       pair_id=pair[gate_id], zoom=LEGACY_ZOOM)
            valid = bool(r["current_speed_kmph"])
            if valid:
                row.update(current_speed_kmph=r["current_speed_kmph"],
                           freeflow_speed_kmph=r["freeflow_speed_kmph"],
                           confidence=r["tomtom_confidence"])
            else:
                row["error"] = "legacy: no measurement"
            rows.append(row)
            prev = chosen.get(key)
            if prev is None:
                chosen[key] = len(rows) - 1
            elif rows[prev]["error"] and valid:  # earlier row was null, this one is valid
                chosen[key] = len(rows) - 1
    keep = sorted(chosen.values())
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", newline="", encoding="utf-8") as fout:
        w = csv.DictWriter(fout, fieldnames=RAW_COLUMNS, lineterminator="\n")
        w.writeheader()
        for i in keep:
            w.writerow(rows[i])
    return {
        "read": len(rows),
        "written": len(keep),
        "duplicates_dropped": len(rows) - len(keep),
        "null_measurements": sum(1 for i in keep if rows[i]["error"]),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", type=Path, default=SRC)
    ap.add_argument("--dst", type=Path, default=DST)
    args = ap.parse_args(argv)
    print(migrate(args.src, args.dst))
    return 0


if __name__ == "__main__":
    sys.exit(main())
