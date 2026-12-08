import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from salik import tomtom

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "tomtom_sample.json").read_text())
SECRET = "SUPERSECRETKEY123"


def fake_response(status=200, payload=None, text=""):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    r.text = text
    return r


def test_parse_fixture_returns_all_fields():
    d = tomtom.parse_flow(FIXTURE, zoom=10)
    assert d["current_speed_kmph"] == 62 and d["freeflow_speed_kmph"] == 98
    assert d["current_tt_s"] == 120 and d["freeflow_tt_s"] == 76
    assert d["confidence"] == 0.97 and d["road_closure"] is False and d["frc"] == "FRC0"
    assert (d["seg_start_lat"], d["seg_start_lon"]) == (25.0, 55.0)
    assert (d["seg_end_lat"], d["seg_end_lon"]) == (25.02, 55.0)
    assert d["seg_bearing_deg"] == 0.0  # due north
    assert d["zoom"] == 10


def test_bearing_cardinals():
    assert tomtom.bearing_deg(25, 55, 25, 55.1) == pytest.approx(90.0, abs=0.1)
    assert tomtom.bearing_deg(25, 55, 24.9, 55) == 180.0
    assert tomtom.bearing_deg(25, 55, 25, 54.9) == pytest.approx(270.0, abs=0.1)
    assert tomtom.bearing_deg(25, 55, 25, 55) is None


def test_parse_missing_segment_raises():
    with pytest.raises(tomtom.TomTomError):
        tomtom.parse_flow({"error": "x"}, 10)


def test_key_read_lazily(monkeypatch):
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    import importlib
    importlib.reload(tomtom)  # import must not need the key
    with pytest.raises(tomtom.MissingKeyError):
        tomtom.fetch_point(25, 55, 10, session=MagicMock())


def test_fetch_success_uses_env_key(monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", SECRET)
    s = MagicMock()
    s.get.return_value = fake_response(200, FIXTURE)
    d = tomtom.fetch_point(25.0, 55.0, 10, session=s)
    assert d["http_status"] == 200 and d["current_speed_kmph"] == 62
    assert s.get.call_args.kwargs["params"]["key"] == SECRET
    assert s.get.call_args.args[0].endswith("/absolute/10/json")


def test_http_error_message_redacts_key():
    s = MagicMock()
    s.get.return_value = fake_response(403, text=f"denied for url ...?point=1,2&key={SECRET}&x=1")
    with pytest.raises(tomtom.TomTomError) as ei:
        tomtom.fetch_point(25, 55, 10, session=s, api_key=SECRET)
    assert SECRET not in str(ei.value) and ei.value.http_status == 403


def test_network_error_redacts_key():
    s = MagicMock()
    s.get.side_effect = requests.ConnectionError(f"failed https://api.tomtom.com/x?key={SECRET}&p=1")
    with pytest.raises(tomtom.TomTomError) as ei:
        tomtom.fetch_point(25, 55, 10, session=s, api_key=SECRET)
    assert SECRET not in str(ei.value) and "key=REDACTED" in str(ei.value)
    assert ei.value.__cause__ is None  # original exception (with URL) not chained


def test_redact_helper():
    assert tomtom.redact("a?key=abc&b=1") == "a?key=REDACTED&b=1"
    assert tomtom.redact("token abc here", key="abc") == "token REDACTED here"
