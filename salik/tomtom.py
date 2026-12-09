"""TomTom Traffic Flow Segment Data client.

The API key is read lazily (only when a fetch is attempted) and is redacted
from every error string, so it can never reach a log or a CSV row.
"""

from __future__ import annotations

import math
import os
import re
from typing import Any

import requests

URL_TEMPLATE = "https://api.tomtom.com/traffic/services/4/flowSegmentData/absolute/{zoom}/json"
KEY_ENV = "TOMTOM_API_KEY"
DEFAULT_TIMEOUT_S = 15

_KEY_RE = re.compile(r"(key=)[^&\s'\"]+", re.IGNORECASE)


class TomTomError(Exception):
    """A failed or unparseable TomTom call. The message is already redacted."""

    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class MissingKeyError(TomTomError):
    """``TOMTOM_API_KEY`` is not set (raised only when a fetch is attempted)."""


def redact(text: str, key: str | None = None) -> str:
    """Remove ``key=...`` query values, and the literal key if known, from ``text``."""
    out = _KEY_RE.sub(r"\1REDACTED", str(text))
    if key:
        out = out.replace(key, "REDACTED")
    return out


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float | None:
    """Initial bearing (degrees clockwise from north, 0-360) from point 1 to point 2.

    Returns ``None`` when the two points coincide.
    """
    if (lat1, lon1) == (lat2, lon2):
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return round((math.degrees(math.atan2(x, y)) + 360) % 360, 1)


def parse_flow(payload: dict[str, Any], zoom: int) -> dict[str, Any]:
    """Extract the raw-schema measurement fields from a flowSegmentData response.

    Missing fields become ``None``. ``seg_coords`` is the full list of
    ``(lat, lon)`` segment vertices. Raises ``TomTomError`` if the payload has no
    ``flowSegmentData`` object.
    """
    seg = payload.get("flowSegmentData") if isinstance(payload, dict) else None
    if not isinstance(seg, dict):
        raise TomTomError("response has no flowSegmentData")
    coords = ((seg.get("coordinates") or {}).get("coordinate")) or []
    first = coords[0] if coords else {}
    last = coords[-1] if coords else {}
    s_lat, s_lon = first.get("latitude"), first.get("longitude")
    e_lat, e_lon = last.get("latitude"), last.get("longitude")
    bearing = None
    if None not in (s_lat, s_lon, e_lat, e_lon):
        bearing = bearing_deg(s_lat, s_lon, e_lat, e_lon)
    return {
        "current_speed_kmph": seg.get("currentSpeed"),
        "freeflow_speed_kmph": seg.get("freeFlowSpeed"),
        "current_tt_s": seg.get("currentTravelTime"),
        "freeflow_tt_s": seg.get("freeFlowTravelTime"),
        "confidence": seg.get("confidence"),
        "road_closure": seg.get("roadClosure"),
        "frc": seg.get("frc"),
        "seg_start_lat": s_lat,
        "seg_start_lon": s_lon,
        "seg_end_lat": e_lat,
        "seg_end_lon": e_lon,
        "seg_bearing_deg": bearing,
        "zoom": zoom,
        # Full polyline, for tools that need it (the probe). Not a raw-schema column.
        "seg_coords": [(c["latitude"], c["longitude"]) for c in coords
                       if "latitude" in c and "longitude" in c],
    }


def fetch_point(
    lat: float,
    lon: float,
    zoom: int,
    *,
    session: requests.Session | None = None,
    timeout: float = DEFAULT_TIMEOUT_S,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Fetch flow data for one point and return the parsed raw fields plus ``http_status``.

    Raises ``MissingKeyError`` if no key is available, and ``TomTomError``
    (redacted message, ``http_status`` set when known) on any failure.
    """
    key = api_key or os.environ.get(KEY_ENV)
    if not key:
        raise MissingKeyError(f"{KEY_ENV} is not set")
    http = session or requests
    params = {"point": f"{lat},{lon}", "unit": "KMPH", "key": key}
    try:
        resp = http.get(URL_TEMPLATE.format(zoom=zoom), params=params, timeout=timeout)
    except requests.RequestException as exc:
        raise TomTomError(redact(f"{type(exc).__name__}: {exc}", key)) from None
    if resp.status_code != 200:
        body = redact((resp.text or "")[:200], key)
        raise TomTomError(f"HTTP {resp.status_code}: {body}", resp.status_code)
    try:
        data = parse_flow(resp.json(), zoom)
    except ValueError:
        raise TomTomError("response is not valid JSON", resp.status_code) from None
    except TomTomError as exc:
        raise TomTomError(str(exc), resp.status_code) from None
    data["http_status"] = resp.status_code
    return data
