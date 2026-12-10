"""Probe every non-null gate point at zoom 10 and 22 and write ``probe_report.md``.

The report is for a human to verify gate coordinates on a map: it shows the
snapped road segment (FRC, free-flow speed, geometry, bearing), Google Maps
links, and PASS/FAIL checks.

Per zoom, a point passes only if the call succeeded, the free-flow speed is at
least ``expected_min_ff_kmph``, the FRC is FRC0 to FRC2 (motorway roads only),
and the point lies within 50 m of the returned segment polyline. A point's
overall verdict is PASS only if BOTH zooms pass and the two zooms agree (same
FRC, free-flow speeds within 5 km/h, bearings within 20 degrees).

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
#: The measurement point must lie this close to the returned segment.
MAX_DIST_M = 50.0
#: Zoom 10 and zoom 22 must agree within these tolerances.
FF_TOL_KMPH = 5.0
BEARING_TOL_DEG = 20.0
EARTH_R_M = 6371000.0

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
    return 2 * EARTH_R_M * math.asin(math.sqrt(a))


def dist_to_polyline_m(lat: float, lon: float, coords: list[tuple[float, float]]) -> float | None:
    """Shortest distance in metres from (lat, lon) to the polyline through ``coords``.

    Uses every vertex (each consecutive pair is a segment), in a local
    equirectangular plane centred on the point. ``None`` if there are no coordinates.
    """
    if not coords:
        return None
    k = math.radians(1) * EARTH_R_M
    cos0 = math.cos(math.radians(lat))
    pts = [((lo - lon) * k * cos0, (la - lat) * k) for la, lo in coords]
    if len(pts) == 1:
        return math.hypot(*pts[0])
    best = float("inf")
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def bearing_diff_deg(a: float, b: float) -> float:
    """Smallest angle between two bearings, 0 to 180."""
    d = abs(a - b) % 360
    return min(d, 360 - d)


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
    """Per-zoom checks for one probe result.

    Returns ``dist_m``, ``dist_ok``, ``ff_ok``, ``frc_ok`` (None if not applicable),
    ``reasons`` (list of failed checks) and ``verdict``.
    """
    if r.get("error"):
        return {"dist_m": None, "dist_ok": False, "ff_ok": False, "frc_ok": None,
                "reasons": [f"call failed: {r['error']}"], "verdict": "FAIL"}
    reasons: list[str] = []
    ff = r.get("freeflow_speed_kmph")
    ff_ok = ff is not None and ff >= point.expected_min_ff_kmph
    if not ff_ok:
        reasons.append(f"free-flow {ff} < {point.expected_min_ff_kmph:g} km/h")
    frc_ok = (r.get("frc") in FRC_OK) if point.road in FRC_EXPECTED_ROADS else None
    if frc_ok is False:
        reasons.append(f"FRC {r.get('frc')} not FRC0 to FRC2")
    dist = dist_to_polyline_m(point.lat, point.lon, r.get("seg_coords") or [])
    dist_ok = dist is not None and dist <= MAX_DIST_M
    if not dist_ok:
        reasons.append("no segment geometry" if dist is None else f"{dist:.0f} m from segment (max {MAX_DIST_M:g})")
    return {"dist_m": dist, "dist_ok": dist_ok, "ff_ok": ff_ok, "frc_ok": frc_ok,
            "reasons": reasons, "verdict": "FAIL" if reasons else "PASS"}


def zooms_agree(a: dict, b: dict) -> tuple[bool, list[str]]:
    """Do two zoom results agree? Both must have succeeded; same FRC, free-flow
    within 5 km/h, bearings within 20 degrees. Returns ``(agree, reasons)``."""
    if a.get("error") or b.get("error"):
        return False, ["a zoom call failed"]
    reasons: list[str] = []
    if a.get("frc") != b.get("frc"):
        reasons.append(f"FRC differs ({a.get('frc')} vs {b.get('frc')})")
    fa, fb = a.get("freeflow_speed_kmph"), b.get("freeflow_speed_kmph")
    if fa is None or fb is None or abs(fa - fb) > FF_TOL_KMPH:
        reasons.append(f"free-flow differs ({fa} vs {fb} km/h)")
    ba, bb = a.get("seg_bearing_deg"), b.get("seg_bearing_deg")
    if ba is None or bb is None or bearing_diff_deg(ba, bb) > BEARING_TOL_DEG:
        reasons.append(f"bearing differs ({ba} vs {bb})")
    return not reasons, reasons


def summarize(results: list[dict]) -> dict[str, dict]:
    """Per-point summary: zoom verdicts, agreement and the overall verdict.

    The overall verdict is PASS only if every probed zoom passes all checks and
    the zooms agree.
    """
    by_point: dict[str, dict[int, dict]] = {}
    for r in results:
        by_point.setdefault(r["point_id"], {})[r["zoom"]] = r
    out: dict[str, dict] = {}
    for pid, z in by_point.items():
        lo, hi = z.get(ZOOMS[0]), z.get(ZOOMS[1])
        if lo is None or hi is None:
            agree, why = False, ["a zoom was not probed"]
        else:
            agree, why = zooms_agree(lo, hi)
        reasons = [f"zoom {zz}: {x}" for zz, r in sorted(z.items()) for x in r["reasons"]]
        reasons += [f"zooms: {x}" for x in why]
        ok = lo is not None and hi is not None and all(r["verdict"] == "PASS" for r in z.values()) and agree
        out[pid] = {"zoom_verdicts": {zz: r["verdict"] for zz, r in z.items()},
                    "agree": agree, "verdict": "PASS" if ok else "FAIL", "reasons": reasons}
    return out


def _na(v) -> str:
    return "n/a" if v is None else str(v)


def _flag(v: bool | None) -> str:
    return "n/a" if v is None else ("ok" if v else "FAIL")


def build_report(results: list[dict], points: list[Point], cfg: dict) -> str:
    """Render the Markdown report."""
    by_id = {p.point_id: p for p in points}
    summary = summarize(results)
    L = ["# Gate probe report", "",
         "Verify each point on the map, then edit `ref/gates.yaml` (coordinates, `direction_label`, "
         "`expected_bearing_deg`) and set `verified: true`. d1 and d2 of a gate must be opposite "
         "carriageways (segment bearings roughly 180 degrees apart).", "",
         f"A point is PASS only if BOTH zooms pass (call ok, free-flow at least the minimum, FRC0 to FRC2 on "
         f"motorway roads, point within {MAX_DIST_M:g} m of the segment) and the zooms agree (same FRC, "
         f"free-flow within {FF_TOL_KMPH:g} km/h, bearing within {BEARING_TOL_DEG:g} degrees).", "",
         "## Summary", "",
         "| Point | Zoom 10 | Zoom 22 | Zooms agree | Verdict | Failed checks |",
         "|---|---|---|---|---|---|"]
    for pid, s in summary.items():
        zv = s["zoom_verdicts"]
        L.append(f"| {pid} | {zv.get(10, 'n/a')} | {zv.get(22, 'n/a')} | {'yes' if s['agree'] else 'no'} | "
                 f"{s['verdict']} | {'; '.join(s['reasons']) or 'none'} |")
    L += ["", "## Detail per zoom", "",
          "| Point | Zoom | Verdict | FRC | FF km/h (min) | Cur km/h | Seg m | dist_m | Bearing | Point | Segment mid |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        p = by_id[r["point_id"]]
        if r["error"]:
            L.append(f"| {r['point_id']} | {r['zoom']} | FAIL | error | | | | | | "
                     f"[map]({maps_link(p.lat, p.lon)}) | {r['error']} |")
            continue
        n = segment_length_m(r)
        mid = (f"[map]({maps_link((r['seg_start_lat'] + r['seg_end_lat']) / 2, (r['seg_start_lon'] + r['seg_end_lon']) / 2)})"
               if n is not None else "n/a")
        frc_cell = f"{_na(r.get('frc'))} ({_flag(r['frc_ok'])})" if r["frc_ok"] is not None else _na(r.get("frc"))
        d = r["dist_m"]
        L.append(
            f"| {r['point_id']} | {r['zoom']} | {r['verdict']} | {frc_cell} | "
            f"{_na(r.get('freeflow_speed_kmph'))} ({p.expected_min_ff_kmph:g}, {_flag(r['ff_ok'])}) | "
            f"{_na(r.get('current_speed_kmph'))} | {'n/a' if n is None else round(n)} | "
            f"{'n/a' if d is None else round(d)} ({_flag(r['dist_ok'])}) | "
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
        L.append(f"- [ ] {p.point_id} ({p.gate_name}): probe {summary.get(p.point_id, {}).get('verdict', 'not probed')}, "
                 f"{'verified' if p.verified else 'verified: false'}")
    return "\n".join(L) + "\n"


def only_points(path: Path | None = None) -> set[str] | None:
    """Point ids listed in ``ref/probe_points.txt`` (one per line, ``#`` comments), or ``None``.

    Lets a re-probe spend TomTom calls on a few points only, for example on the free tier.
    """
    path = path or REF_DIR / "probe_points.txt"
    if not path.exists():
        return None
    ids = {ln.split("#")[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()}
    return {i for i in ids if i} or None


def run(out: Path, cfg_path: Path | None = None, fetch: Fetch | None = None,
        only: set[str] | None = None) -> str:
    """Probe non-null points (all, or only ``only``) and write the report to ``out``."""
    cfg = load_gates_config(cfg_path or REF_DIR / "gates.yaml")
    points = points_from_config(cfg)
    if only is not None:
        points = [p for p in points if p.point_id in only]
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
    print(run(args.out, only=only_points()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
