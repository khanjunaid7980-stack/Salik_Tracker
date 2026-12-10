import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from salik import tomtom
from salik.config import REF_DIR, load_yaml
from salik.gates import Point, points_from_config
from tests.helpers import FIXTURE, FakeFetch, make_points
from tools import probe_gates as pg

FX = Path(__file__).parent / "fixtures"


def fx(name):
    return json.loads((FX / name).read_text())


# G04 legacy point; the fixtures are built around it
G04 = Point(point_id="G04-d1", gate_id="G04", gate_name="Jebel Ali", road="Sheikh Zayed Road", pair_id=None,
            direction="d1", lat=24.9857, lon=55.0722, zoom=10, direction_label=None,
            expected_bearing_deg=None, expected_min_ff_kmph=90.0, weight=1.0, verified=False)


def parsed(payload, zoom):
    d = tomtom.parse_flow(payload, zoom)
    d["http_status"] = 200
    return d


def http_400_fetch(body):
    """A real fetch_point call against a mocked session that answers HTTP 400."""
    def fetch(lat, lon, zoom):
        s = MagicMock()
        s.get.return_value = MagicMock(status_code=400, text=json.dumps(body))
        return tomtom.fetch_point(lat, lon, zoom, session=s, api_key="k")
    return fetch


def result(ff=98, frc="FRC0", cur=62):
    d = tomtom.parse_flow(FIXTURE, 10)
    d.update(freeflow_speed_kmph=ff, frc=frc, current_speed_kmph=cur, http_status=200)
    return d


def point(road="Sheikh Zayed Road", min_ff=90):
    p = make_points(1)[0]  # sits at 25.01, 55.0: on the fixture segment
    return type(p)(**{**p.__dict__, "road": road, "expected_min_ff_kmph": min_ff})


# ---- per-zoom rules --------------------------------------------------------
def test_pass_and_fail_rules():
    szr = point()
    assert pg.evaluate(szr, result(ff=98, frc="FRC0"))["verdict"] == "PASS"
    assert pg.evaluate(szr, result(ff=35, frc="FRC0"))["verdict"] == "FAIL"      # Al Barsha style
    bad_frc = pg.evaluate(szr, result(ff=98, frc="FRC4"))
    assert bad_frc["verdict"] == "FAIL" and bad_frc["frc_ok"] is False and bad_frc["ff_ok"] is True
    other = point(road="Al Maktoum Bridge", min_ff=50)
    assert pg.evaluate(other, result(ff=52, frc="FRC4"))["verdict"] == "PASS"     # no FRC rule off-motorway
    assert pg.evaluate(point(), {"error": "x"})["verdict"] == "FAIL"


def test_dist_to_polyline_uses_every_vertex():
    # Endpoints are ~2.2 km away from the point, but the middle vertex is on top of it.
    coords = [(25.00, 55.0), (25.01, 55.0), (25.02, 55.0)]
    assert pg.dist_to_polyline_m(25.01, 55.0, coords) < 1
    # Same polyline, point 10 m east of the mid vertex, still close
    assert 9 < pg.dist_to_polyline_m(25.01, 55.0001, coords) < 12
    # An L-shaped polyline: the point is near the bend, far from both endpoints
    bend = [(25.00, 55.00), (25.00, 55.02), (25.02, 55.02)]
    assert pg.dist_to_polyline_m(25.0001, 55.02, bend) < 15
    # Beyond the end of a segment: distance to the end vertex
    assert round(pg.dist_to_polyline_m(25.03, 55.0, coords)) == 1112
    assert pg.dist_to_polyline_m(25.0, 55.0, [(25.0, 55.0001)]) == pytest.approx(10.09, abs=0.1)
    assert pg.dist_to_polyline_m(25.0, 55.0, []) is None


@pytest.mark.parametrize("lon_off,ok", [(0.00045, True), (0.00055, False)])  # about 45 m and 55 m
def test_dist_threshold_50m(lon_off, ok):
    r = result()
    r["seg_coords"] = [(25.0, 55.0 + lon_off), (25.02, 55.0 + lon_off)]
    e = pg.evaluate(point(), r)
    assert e["dist_ok"] is ok and (e["verdict"] == "PASS") is ok


def test_missing_geometry_fails():
    r = result()
    r["seg_coords"] = []
    e = pg.evaluate(point(), r)
    assert e["verdict"] == "FAIL" and "no segment geometry" in e["reasons"][0]


# ---- zoom agreement --------------------------------------------------------
def zr(frc="FRC0", ff=100, bearing=10.0, error=None):
    return {"frc": frc, "freeflow_speed_kmph": ff, "seg_bearing_deg": bearing, "error": error}


@pytest.mark.parametrize("a,b,agree", [
    (zr(), zr(), True),
    (zr(ff=100), zr(ff=105), True),                    # exactly 5 km/h
    (zr(ff=100), zr(ff=106), False),
    (zr(frc="FRC0"), zr(frc="FRC1"), False),
    (zr(bearing=10), zr(bearing=30), True),            # exactly 20 degrees
    (zr(bearing=10), zr(bearing=31), False),
    (zr(bearing=350), zr(bearing=10), True),           # wraps around north
    (zr(bearing=None), zr(), False),
    (zr(), zr(error="boom"), False),
])
def test_zoom_agreement(a, b, agree):
    assert pg.zooms_agree(a, b)[0] is agree


# ---- the G04 case: plausible at zoom 10, but 2 km away; zoom 22 has no segment ----
def g04_fetch(zoom_10_payload, zoom_22):
    f22 = zoom_22 if callable(zoom_22) else (lambda lat, lon, z: parsed(zoom_22, z))

    def fetch(lat, lon, zoom):
        return parsed(zoom_10_payload, zoom) if zoom == 10 else f22(lat, lon, zoom)
    return fetch


def test_g04_far_segment_and_zoom22_error_fails():
    err_body = fx("probe_g04_z22_error.json")
    fetch = g04_fetch(fx("probe_g04_far_z10.json"), http_400_fetch(err_body))
    results = [pg.probe_point(G04, z, fetch) for z in pg.ZOOMS]
    z10, z22 = results
    # Before the new checks this zoom-10 result PASSED (free-flow 104, FRC0).
    assert z10["ff_ok"] and z10["frc_ok"] and z10["dist_m"] > 1900
    assert z10["dist_ok"] is False and z10["verdict"] == "FAIL"
    assert z22["verdict"] == "FAIL" and "Point too far from nearest existing segment" in z22["error"]
    s = pg.summarize(results)["G04-d1"]
    assert s["verdict"] == "FAIL" and s["agree"] is False
    assert any("m from segment" in r for r in s["reasons"]) and any("too far" in r for r in s["reasons"])
    cfg = {"gates": []}
    text = pg.build_report(results, [G04], cfg)
    assert "| G04-d1 | FAIL | FAIL | no | FAIL |" in text and "dist_m" in text


def test_g04_good_fixtures_pass_at_both_zooms():
    fetch = g04_fetch(fx("probe_g04_good_z10.json"), fx("probe_g04_good_z22.json"))
    results = [pg.probe_point(G04, z, fetch) for z in pg.ZOOMS]
    assert all(r["verdict"] == "PASS" and r["dist_m"] < 30 for r in results)
    s = pg.summarize(results)["G04-d1"]
    assert s == {"zoom_verdicts": {10: "PASS", 22: "PASS"}, "agree": True, "verdict": "PASS", "reasons": []}
    assert "| G04-d1 | PASS | PASS | yes | PASS | none |" in pg.build_report(results, [G04], {"gates": []})


def test_overall_needs_both_zooms_to_pass():
    good = fx("probe_g04_good_z10.json")
    slow = fx("probe_g04_good_z22.json")
    slow["flowSegmentData"]["freeFlowSpeed"] = 80  # below the 90 km/h minimum (and 23 km/h from zoom 10)
    results = [pg.probe_point(G04, z, g04_fetch(good, slow)) for z in pg.ZOOMS]
    assert [r["verdict"] for r in results] == ["PASS", "FAIL"]
    assert pg.summarize(results)["G04-d1"]["verdict"] == "FAIL"


def test_zooms_disagree_fails_even_if_each_passes():
    z10 = fx("probe_g04_good_z10.json")
    z22 = fx("probe_g04_good_z22.json")
    z22["flowSegmentData"]["frc"] = "FRC1"  # still motorway class, but a different segment
    results = [pg.probe_point(G04, z, g04_fetch(z10, z22)) for z in pg.ZOOMS]
    assert [r["verdict"] for r in results] == ["PASS", "PASS"]
    s = pg.summarize(results)["G04-d1"]
    assert s["agree"] is False and s["verdict"] == "FAIL" and "FRC differs" in s["reasons"][0]


# ---- report plumbing -------------------------------------------------------
def test_report_and_checklist(tmp_path):
    f = FakeFetch()
    text = pg.run(tmp_path / "r.md", fetch=f)
    assert f.calls == 40  # 20 points x zoom 10 and 22
    assert "https://www.google.com/maps?q=25.116700,55.192456" in text
    assert "G01-d1 | 10 |" in text and "G01-d1 | 22 |" in text
    assert "## Summary" in text and "Zooms agree" in text and "dist_m" in text
    assert "G10-d2 | 22 |" in text and "G01-d2 | 10 |" in text
    assert (tmp_path / "r.md").read_text() == text


def test_api_error_is_reported_not_raised(tmp_path):
    def script(n, *a):
        raise tomtom.TomTomError("HTTP 403: denied", 403)
    text = pg.run(tmp_path / "r.md", fetch=FakeFetch(script))
    assert "FAIL | error" in text and "HTTP 403" in text


def test_segment_length_and_midpoint_link():
    r = result()
    assert round(pg.segment_length_m(r)) == 2224  # 0.02 degrees of latitude
    cfg = load_yaml(REF_DIR / "gates.yaml")
    pts = points_from_config(cfg)
    rep = pg.build_report([pg.probe_point(pts[0], 10, FakeFetch())], pts, cfg)
    assert "q=25.010000,55.000000" in rep  # midpoint of the fixture segment
    assert "probe FAIL" in rep and "not probed" in rep  # only one point and one zoom were probed


def test_only_points_file_limits_calls(tmp_path):
    f = tmp_path / "pp.txt"
    f.write_text("# re-probe\nG08-d2\nG09-d2  # threshold change\n\n")
    assert pg.only_points(f) == {"G08-d2", "G09-d2"}
    assert pg.only_points(tmp_path / "missing.txt") is None
    fetch = FakeFetch()
    text = pg.run(tmp_path / "r.md", fetch=fetch, only=pg.only_points(f))
    assert fetch.calls == 4 and "G08-d2 | 10 |" in text and "G01-d1 | 10 |" not in text
