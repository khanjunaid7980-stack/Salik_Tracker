import copy

import pytest

from salik.config import REF_DIR, load_yaml
from salik.gates import GateConfigError, load_points, points_from_config, validate_gates


@pytest.fixture
def cfg():
    return load_yaml(REF_DIR / "gates.yaml")


def test_real_gates_yaml_validates(cfg):
    validate_gates(cfg)
    assert [g["gate_id"] for g in cfg["gates"]] == [f"G{i:02d}" for i in range(1, 11)]
    assert {g["gate_id"]: g["pair_id"] for g in cfg["gates"] if g["pair_id"]} == {
        "G02": "SAFA", "G03": "SAFA", "G08": "MAMZAR", "G09": "MAMZAR"}
    # Q3-2026 paid trips by gate (Salik 9M-2026 presentation), million
    assert [g["weight"] for g in cfg["gates"]] == [20.8, 12.6, 16.7, 10.1, 19.7, 10.5, 6.2, 11.4, 8.7, 14.1]
    assert [g["gate_id"] for g in cfg["gates"] if not g["busy"]] == ["G04", "G06", "G07"]
    assert all(isinstance(p["verified"], bool) and p["zoom"] == 10
               for g in cfg["gates"] for p in g["points"].values())


def test_all_twenty_points_loaded():
    pts = load_points()
    ids = {p.point_id for p in pts}
    assert ids == {f"G{n:02d}-d{d}" for n in range(1, 11) for d in (1, 2)}
    g01 = next(p for p in pts if p.point_id == "G01-d1")
    assert (g01.lat, g01.lon, g01.expected_min_ff_kmph) == (25.1167, 55.192456, 90)
    assert g01.direction_label == "towards Abu Dhabi (SW-bound)"
    # verified = Street View confirmed at the gantry plus a passing probe at both zooms (probe run 2, 2026-12-15)
    assert all(p.verified for p in pts)


@pytest.mark.parametrize("mutate,fragment", [
    (lambda c: c["gates"].pop(), "expected 10 gates"),
    (lambda c: c["gates"][1].update(gate_id="G01"), "not unique"),
    (lambda c: c["gates"][0].update(pair_id="BOGUS"), "pair_id"),
    (lambda c: c["gates"][2].update(pair_id=None), "SAFA must be used by exactly two"),
    (lambda c: c["gates"][0]["points"]["d1"].update(lat=None), "both be null or both set"),
    (lambda c: c["gates"][0]["points"]["d1"].update(lat=10.0), "bounding box"),
    (lambda c: c["gates"][0]["points"]["d1"].update(lon=70.0), "bounding box"),
    (lambda c: c["gates"][0]["points"]["d1"].update(zoom=99), "zoom"),
    (lambda c: c["gates"][0]["points"].pop("d2"), "exactly d1 and d2"),
    (lambda c: c["gates"][0].update(weight=0), "weight"),
    (lambda c: c["gates"][0]["points"]["d1"].update(verified="yes"), "verified"),
])
def test_corrupted_config_fails(cfg, mutate, fragment):
    bad = copy.deepcopy(cfg)
    mutate(bad)
    with pytest.raises(GateConfigError, match=fragment):
        validate_gates(bad)


def test_poll_groups_in_config():
    pts = {p.point_id: p for p in load_points()}
    assert {p.poll_group for p in pts.values() if p.poll_group} == {
        "SZR-d1-A", "SZR-d2-A", "SZR-d2-B", "ITT-d1", "ITT-d2"}
    # groups never mix directions, and 14 polls cover all 20 points
    for p in pts.values():
        assert p.poll_group is None or f"-{p.direction}" in p.poll_group
    assert len({p.poll_group or p.point_id for p in pts.values()}) == 14
    assert pts["G08-d2"].expected_min_ff_kmph == 75 and pts["G09-d2"].expected_min_ff_kmph == 75
