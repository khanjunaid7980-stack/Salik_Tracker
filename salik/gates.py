"""Load and validate ``ref/gates.yaml`` (10 gates, two carriageway points each)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from salik.config import REF_DIR, load_yaml

log = logging.getLogger(__name__)

N_GATES = 10
VALID_PAIRS = {"SAFA", "MAMZAR"}
DIRECTIONS = ("d1", "d2")
#: Dubai bounding box (inclusive): 24.7-25.4 N, 54.9-55.7 E.
LAT_RANGE = (24.7, 25.4)
LON_RANGE = (54.9, 55.7)


class GateConfigError(ValueError):
    """Raised when ``gates.yaml`` fails validation."""


@dataclass(frozen=True)
class Point:
    """One pollable carriageway point of a gate."""

    point_id: str  # e.g. "G01-d1"
    gate_id: str
    gate_name: str
    road: str
    pair_id: str | None
    direction: str  # "d1" or "d2"
    lat: float
    lon: float
    zoom: int
    direction_label: str | None
    expected_bearing_deg: float | None
    expected_min_ff_kmph: float
    weight: float
    verified: bool
    #: Points sharing a group return the same TomTom segment; poll one, copy to the rest.
    poll_group: str | None = None
    #: Busy gates are polled twice as often (see ``salik.schedule``).
    busy: bool = False


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_gates(cfg: Any) -> None:
    """Validate a parsed ``gates.yaml`` object. Raises ``GateConfigError``."""
    errors: list[str] = []
    gates = cfg.get("gates") if isinstance(cfg, dict) else None
    if not isinstance(gates, list):
        raise GateConfigError("top-level 'gates' list is missing")
    if len(gates) != N_GATES:
        errors.append(f"expected {N_GATES} gates, found {len(gates)}")
    ids = [g.get("gate_id") for g in gates if isinstance(g, dict)]
    if len(set(ids)) != len(ids):
        errors.append("gate_ids are not unique")
    pair_counts: dict[str, int] = {}
    for g in gates:
        gid = g.get("gate_id", "?") if isinstance(g, dict) else "?"
        if not isinstance(g, dict):
            errors.append("gate entry is not a mapping")
            continue
        for key in ("name", "road"):
            if not g.get(key):
                errors.append(f"{gid}: '{key}' missing")
        pair = g.get("pair_id")
        if pair is not None:
            if pair not in VALID_PAIRS:
                errors.append(f"{gid}: pair_id {pair!r} not in {sorted(VALID_PAIRS)}")
            pair_counts[pair] = pair_counts.get(pair, 0) + 1
        if not _is_num(g.get("weight")) or g["weight"] <= 0:
            errors.append(f"{gid}: weight must be a positive number")
        if not isinstance(g.get("busy"), bool):
            errors.append(f"{gid}: busy must be true or false")
        if not _is_num(g.get("expected_min_ff_kmph")) or g["expected_min_ff_kmph"] <= 0:
            errors.append(f"{gid}: expected_min_ff_kmph must be a positive number")
        points = g.get("points")
        if not isinstance(points, dict) or set(points) != set(DIRECTIONS):
            errors.append(f"{gid}: 'points' must contain exactly d1 and d2")
            continue
        for d in DIRECTIONS:
            p = points[d]
            tag = f"{gid}-{d}"
            if not isinstance(p, dict):
                errors.append(f"{tag}: point is not a mapping")
                continue
            lat, lon = p.get("lat"), p.get("lon")
            if (lat is None) != (lon is None):
                errors.append(f"{tag}: lat and lon must both be null or both set")
            elif lat is not None:
                if not (_is_num(lat) and _is_num(lon)):
                    errors.append(f"{tag}: lat/lon must be numbers")
                elif not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                    errors.append(f"{tag}: ({lat}, {lon}) outside the Dubai bounding box")
            zoom = p.get("zoom")
            if not isinstance(zoom, int) or isinstance(zoom, bool) or not 0 <= zoom <= 22:
                errors.append(f"{tag}: zoom must be an integer 0-22")
            if not isinstance(p.get("verified"), bool):
                errors.append(f"{tag}: verified must be true or false")
            grp = p.get("poll_group")
            if grp is not None and not (isinstance(grp, str) and grp.strip()):
                errors.append(f"{tag}: poll_group must be null or a non-empty string")
            b = p.get("expected_bearing_deg")
            if b is not None and not (_is_num(b) and 0 <= b < 360):
                errors.append(f"{tag}: expected_bearing_deg must be null or in [0, 360)")
    for pair in VALID_PAIRS:
        if pair_counts.get(pair, 0) != 2:
            errors.append(f"pair_id {pair} must be used by exactly two gates, found {pair_counts.get(pair, 0)}")
    if errors:
        raise GateConfigError("; ".join(errors))


def load_gates_config(path: Path | None = None) -> dict:
    """Parse and validate ``gates.yaml``; return the raw config dict."""
    cfg = load_yaml(Path(path) if path else REF_DIR / "gates.yaml")
    validate_gates(cfg)
    return cfg


def points_from_config(cfg: dict) -> list[Point]:
    """Flatten a validated config into pollable points. Null points are skipped."""
    out: list[Point] = []
    for g in cfg["gates"]:
        for d in DIRECTIONS:
            p = g["points"][d]
            pid = f"{g['gate_id']}-{d}"
            if p["lat"] is None:
                log.warning("point %s has no coordinates; skipped", pid)
                continue
            out.append(
                Point(
                    point_id=pid,
                    gate_id=g["gate_id"],
                    gate_name=g["name"],
                    road=g["road"],
                    pair_id=g.get("pair_id"),
                    direction=d,
                    lat=float(p["lat"]),
                    lon=float(p["lon"]),
                    zoom=p["zoom"],
                    direction_label=p.get("direction_label"),
                    expected_bearing_deg=p.get("expected_bearing_deg"),
                    expected_min_ff_kmph=float(g["expected_min_ff_kmph"]),
                    weight=float(g["weight"]),
                    verified=p["verified"],
                    poll_group=p.get("poll_group"),
                    busy=g["busy"],
                )
            )
    return out


def load_points(path: Path | None = None) -> list[Point]:
    """Load, validate and flatten ``gates.yaml`` into pollable points."""
    return points_from_config(load_gates_config(path))


def load_old_points(path: Path | None = None) -> list[Point]:
    """The 8 points of the April to December 2026 collector (``ref/old_points.yaml``)."""
    cfg = load_yaml(Path(path) if path else REF_DIR / "old_points.yaml")
    return [
        Point(point_id=p["id"], gate_id="", gate_name=p["name"], road="", pair_id=None, direction="",
              lat=float(p["lat"]), lon=float(p["lon"]), zoom=10, direction_label=None,
              expected_bearing_deg=None, expected_min_ff_kmph=0.0, weight=float(p["weight"]),
              verified=False)
        for p in cfg["points"]
    ]
