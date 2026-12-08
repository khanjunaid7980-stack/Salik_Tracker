"""Probe every non-null gate point at zoom 10 and 22 and write ``probe_report.md``.

The report is for a human to verify gate coordinates on a map: it shows the
snapped road segment (FRC, free-flow speed, geometry, bearing), Google Maps
links, and PASS/FAIL against the sanity thresholds in ``ref/gates.yaml``.

Run from the repo root: ``python -m tools.probe_gates --out probe_report.md``.
Needs ``TOMTOM_API_KEY``. Probe calls are NOT counted by the collector's daily
quota guard (about 2 calls per non-null point per run).
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path
from typing import Callable

from salik import tomtom
from salik.config import REF_DIR
from salik.gates import Point, load_gates_config, points_from_config

ZOOMS = (10, 22)
#: Roads where TomTom should return a motorway/trunk class segment (FRC0-FRC2).
FRC_EXPECTED_ROADS = {"Sheikh Zayed Road", "Al Ittihad Road", "Al Khail Road"}
FRC_OK = {"FRC0", "FRC1", "FRC2"}

Fetch = Callable[[float, float, int], dict]


def maps_link(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps?q={lat:.6f},{lon:.6f}"


def segment_length_m(r: dict) -> float | None:
    """Chord length between the first and last segment coordinates (haversine), metres."""
    vals = [r.get(k) for k in ("seg_start_lat", "seg_start_lon", "seg_end_lat", "seg_end_lon")]
    if None in vals:
        return None
    la1, lo1, la2, lo2 = map(math.radians, vals)
    a = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def probe_point(point: Point, zoom: int, fetch: Fetch) -> dict:
    """Probe one point at one zoom and evaluate it. Never raises on API errors."""
    out: dict = {"point_id": point.point_id, "zoom": zoom, "error": None}
    try:
        out.update(fetch(point.lat, point.lon, zoom))
    except tomtom.MissingKeyError:
        raise
    except tomtom.TomTomError as exc:
        out["error"] = str(exc)
    out.update(evaluate(point, out))
    return out


def evaluate(point: Point, r: dict) -> dict:
    """PASS/FAIL flags for one probe result."""
    if r.get("error") or r.get("freeflow_speed_kmph") is None:
        return {"ff_ok": False, "frc_ok": None, "verdict": "FAIL"}
    ff_ok = r["freeflow_speed_kmph"] >= point.expected_min_ff_kmph
    frc_ok = (r.get("frc") in FRC_OK) if point.road in FRC_EXPECTED_ROADS else None
    return {"ff_ok": ff_ok, "frc_ok": frc_ok,
            "verdict": "PASS" if ff_ok and frc_ok is not False else "FAIL"}


def _na(v) -> str:
    return "n/a" if v is None else str(v)


def _flag(v: bool | None) -> str:
    return "n/a" if v is None else ("ok" if v else "FAIL")


def build_report(results: list[dict], points: list[Point], cfg: dict) -> str:
    """Render the Markdown report."""
    by_id = {p.point_id: p for p in points}
    L = ["# Gate probe report", "",
         "Verify each point on the map, then edit `ref/gates.yaml` (coordinates, `direction_label`, "
         "`expected_bearing_deg`) and set `verified: true`. d1 and d2 of a gate must be opposite "
         "carriageways (segment bearings roughly 180 degrees apart).", "",
         "| Point | Zoom | Verdict | FRC | FF km/h (min) | Cur km/h | Seg m | Bearing | Point | Segment mid |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        p = by_id[r["point_id"]]
        if r["error"]:
            L.append(f"| {r['point_id']} | {r['zoom']} | FAIL | error | | | | | "
                     f"[map]({maps_link(p.lat, p.lon)}) | {r['error']} |")
            continue
        n = segment_length_m(r)
        mid = (f"[map]({maps_link((r['seg_start_lat'] + r['seg_end_lat']) / 2, (r['seg_start_lon'] + r['seg_end_lon']) / 2)})"
               if n is not None else "n/a")
        frc_cell = f"{_na(r.get('frc'))} ({_flag(r['frc_ok'])})" if r["frc_ok"] is not None else _na(r.get("frc"))
        L.append(
            f"| {r['point_id']} | {r['zoom']} | {r['verdict']} | {frc_cell} | "
            f"{_na(r.get('freeflow_speed_kmph'))} ({p.expected_min_ff_kmph:g}, {_flag(r['ff_ok'])}) | "
            f"{_na(r.get('current_speed_kmph'))} | {'n/a' if n is None else round(n)} | "
            f"{_na(r.get('seg_bearing_deg'))} | [map]({maps_link(p.lat, p.lon)}) | {mid} |")
    L += ["", "FRC expectation (FRC0 to FRC2) applies to " + ", ".join(sorted(FRC_EXPECTED_ROADS)) + ".", "",
          "## Checklist: points still to fill (TODO(human))", ""]
    for g in cfg["gates"]:
        for d in ("d1", "d2"):
            pt = g["points"][d]
            if pt["lat"] is None:
                L.append(f"- [ ] {g['gate_id']}-{d} ({g['name']}, {g['road']}): no coordinates")
    L += ["", "## Checklist: points to verify", ""]
    for p in points:
        L.append(f"- [ ] {p.point_id} ({p.gate_name}): {'verified' if p.verified else 'verified: false'}")
    return "\n".join(L) + "\n"


def run(out: Path, cfg_path: Path | None = None, fetch: Fetch | None = None) -> str:
    """Probe all non-null points and write the report to ``out``. Returns the report text."""
    cfg = load_gates_config(cfg_path or REF_DIR / "gates.yaml")
    points = points_from_config(cfg)
    fetch = fetch or (lambda lat, lon, zoom: tomtom.fetch_point(lat, lon, zoom))
    results = [probe_point(p, z, fetch) for p in points for z in ZOOMS]
    text = build_report(results, points, cfg)
    Path(out).write_text(text, encoding="utf-8")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("probe_report.md"))
    args = ap.parse_args(argv)
    if not os.environ.get(tomtom.KEY_ENV):
        print(f"{tomtom.KEY_ENV} is not set", file=sys.stderr)
        return 2
    print(run(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
