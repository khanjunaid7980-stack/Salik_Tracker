import json
from datetime import datetime, timedelta
from pathlib import Path

from salik import tomtom
from salik.config import UTC
from salik.gates import Point

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "tomtom_sample.json").read_text())


def make_points(n=3):
    return [Point(point_id=f"G{i:02d}-d1", gate_id=f"G{i:02d}", gate_name=f"Gate {i}", road="Test Rd",
                  pair_id=None, direction="d1", lat=25.0 + i / 100, lon=55.0, zoom=10,
                  direction_label=None, expected_bearing_deg=None, expected_min_ff_kmph=50.0,
                  weight=1.0, verified=False, busy=True) for i in range(1, n + 1)]


class FakeFetch:
    """Scripted fetch. ``script(call_no, lat, lon, zoom)`` returns a dict or raises."""

    def __init__(self, script=None):
        self.calls = 0
        self.script = script

    def __call__(self, lat, lon, zoom):
        self.calls += 1
        if self.script:
            return self.script(self.calls, lat, lon, zoom)
        d = tomtom.parse_flow(FIXTURE, zoom)
        d["http_status"] = 200
        return d


class FakeClock:
    def __init__(self, start: datetime):
        self.t = start.astimezone(UTC)
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += timedelta(seconds=s)
