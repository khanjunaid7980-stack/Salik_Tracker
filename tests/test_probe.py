from salik import tomtom
from salik.config import REF_DIR, load_yaml
from salik.gates import points_from_config
from tests.helpers import FIXTURE, FakeFetch, make_points
from tools import probe_gates as pg


def result(ff=98, frc="FRC0", cur=62):
    d = tomtom.parse_flow(FIXTURE, 10)
    d.update(freeflow_speed_kmph=ff, frc=frc, current_speed_kmph=cur, http_status=200)
    return d


def point(road="Sheikh Zayed Road", min_ff=90):
    p = make_points(1)[0]
    return type(p)(**{**p.__dict__, "road": road, "expected_min_ff_kmph": min_ff})


def test_pass_and_fail_rules():
    szr = point()
    assert pg.evaluate(szr, result(ff=98, frc="FRC0"))["verdict"] == "PASS"
    assert pg.evaluate(szr, result(ff=35, frc="FRC0"))["verdict"] == "FAIL"      # Al Barsha style
    assert pg.evaluate(szr, result(ff=98, frc="FRC4")) == {"ff_ok": True, "frc_ok": False, "verdict": "FAIL"}
    other = point(road="Al Maktoum Bridge", min_ff=50)
    assert pg.evaluate(other, result(ff=52, frc="FRC4"))["verdict"] == "PASS"     # no FRC rule off-motorway
    assert pg.evaluate(point(), {"error": "x"})["verdict"] == "FAIL"


def test_report_and_checklist(tmp_path):
    f = FakeFetch()
    text = pg.run(tmp_path / "r.md", fetch=f)
    assert f.calls == 16  # 8 non-null points x zoom 10 and 22
    assert "https://www.google.com/maps?q=25.112900,55.199000" in text
    assert "G01-d1 | 10 |" in text and "G01-d1 | 22 |" in text
    assert "no coordinates" in text and "G03-d1" in text and "G10-d1" in text and "G01-d2" in text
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
