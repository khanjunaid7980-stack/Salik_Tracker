import csv
import hashlib
from pathlib import Path

import pytest

from salik.collector import RAW_COLUMNS
from tools import migrate_legacy as ml

HEADER = ("timestamp,gate_name,current_speed_kmph,freeflow_speed_kmph,tomtom_confidence,"
          "estimated_flow_vph,chargeable_vph,tariff_aed,revenue_run_rate_aed_hr,congestion_ratio")
NAMES = list(ml.GATE_MAP)


def line(ts, name, cur="60", ff="80"):
    if cur == "":
        return f"{ts},{name},,,,,,4.0,,"
    return f"{ts},{name},{cur},{ff},0.99,2000.0,1500.0,4.0,6000.0,0.75"


def write_fixture(path):
    rows = [HEADER]
    rows += [line("2026-12-07 10:03:11 +0400", n) for n in NAMES]            # 8 rows, slot 10:00
    rows += [line("2026-12-07 10:10:05 +0400", n, "55") for n in NAMES]      # same slot: duplicates
    rows += [line("2026-12-07 11:00:30 +0400", "Al Safa", "67", "67"),
             line("2026-12-07 11:00:30 +0400", "Al Mamzar North"),
             line("2026-12-07 11:00:30 +0400", "Jebel Ali", ""),               # failed poll
             line("2026-12-07 11:00:30 +0400", "Al Barsha", "26", "35")]
    path.write_text("\n".join(rows) + "\n")


def test_migrates_20_row_fixture(tmp_path):
    src, dst = tmp_path / "legacy.csv", tmp_path / "out" / "v1.csv"
    write_fixture(src)
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    counts = ml.migrate(src, dst)
    assert counts == {"read": 20, "written": 12, "duplicates_dropped": 8, "null_measurements": 1}
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    rows = list(csv.DictReader(dst.open()))
    assert list(rows[0]) == RAW_COLUMNS
    assert all(r["schema_version"] == "legacy1" and r["zoom"] == "10" for r in rows)
    safa = next(r for r in rows if r["gate_id"] == "G02")
    assert safa["point_id"] == "G02-d1" and safa["pair_id"] == "SAFA"
    first = next(r for r in rows if r["point_id"] == "G01-d1")
    assert first["slot_utc"] == "2026-12-07T06:00:00Z" and first["slot_dubai"] == "2026-12-07T10:00:00+04:00"
    assert first["polled_at_utc"] == "2026-12-07T06:03:11Z" and first["current_speed_kmph"] == "60"  # first poll kept
    assert next(r for r in rows if r["gate_id"] == "G08")["pair_id"] == "MAMZAR"
    nulled = next(r for r in rows if r["gate_id"] == "G04" and r["slot_dubai"].startswith("2026-12-07T11:00"))
    assert nulled["error"] == "legacy: no measurement" and nulled["current_speed_kmph"] == ""
    # measurement fields only: no tariff, window or day type, no flow or revenue
    assert all(r["tariff_aed"] == "" and r["window"] == "" and r["day_type"] == "" for r in rows)


def test_unknown_gate_name_fails(tmp_path):
    src = tmp_path / "l.csv"
    src.write_text(HEADER + "\n" + line("2026-12-07 10:03:11 +0400", "Mystery Gate") + "\n")
    with pytest.raises(ValueError, match="Mystery Gate"):
        ml.migrate(src, tmp_path / "o.csv")


def test_real_legacy_file_migrates_consistently(tmp_path):
    counts = ml.migrate(ml.SRC, tmp_path / "v1.csv")
    assert counts["written"] + counts["duplicates_dropped"] == counts["read"] >= 15384
    ids = {r["point_id"] for r in csv.DictReader((tmp_path / "v1.csv").open())}
    assert ids == {f"{g}-d1" for g in ml.GATE_MAP.values()}
