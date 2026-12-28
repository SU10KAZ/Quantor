import pytest
from kr_level_detail import (
    common_profile,
    drop,
    main_plate,
    raised_base,
    resolve_face,
    separate_boundary,
)
from shapely import box

p = box(0, 0, 500, 700)


def test_rise_evidence():
    d = {
        "plate_top_mm": 0,
        "top_mm": 300,
        "mm": 500,
        "plate_mm": 200,
        "label_pt": [3, 4, 5, 6],
        "closed_share": 1,
    }
    z = {"shape": p, "details": d, "key": "z"}
    assert raised_base(p, 0, 2700, 3000, p, [z]) == ["z"]
    assert not raised_base(p, 0, 2700, 3100, p, [z])
    assert not raised_base(p, 0, 2700, 3000, p, [z, {**z, "details": {}}])
    assert not raised_base(p, 0, 2700, 3000, p, [{**z, "shape": box(0, 0, 499, 700)}])
    assert not raised_base(p, 0, 2700, 3000, box(0, 0, 450, 700), [z])


def test_layer():
    d = {
        "plate_top_mm": 3000,
        "top_mm": 3000,
        "mm": 600,
        "plate_mm": 200,
        "label_pt": [3, 4, 5, 6],
        "closed_share": 1,
    }
    plate = p.difference(box(10, 10, 20, 20))
    assert drop(p, d, 2400, 2800, 3000, plate).equals(plate)
    assert not drop(p, d, 2500, 2800, 3000, plate)
    assert not drop(p, {**d, "closed_share": 0.8}, 2400, 2800, 3000, plate)
    assert not drop(p, {**d, "top_mm": 2600, "mm": 200}, 2400, 2800, 3000, plate)


def test_grid():
    a = box(3, 0, 503, 700)
    assert common_profile(p, a, 3).equals(a)
    assert common_profile(p, a, 0).equals(p)
    assert common_profile(p, box(12, 0, 512, 700), 100).equals(p)
    with pytest.raises(ValueError):
        common_profile(p, a, float("nan"))
    with pytest.raises(ValueError):
        separate_boundary(p, [a])


def test_two_sections():
    m = {
        "mm": 200,
        "top": 3000,
        "evidence": {"label_pt": [1, 2, 3, 4]},
        "proof": {"1": [True]},
    }
    t = [{"measured_mm": 203, "coverage": 0.95}]
    a = {**m, "proof": {"1": t, "2": t}, "shape": p, "grids": {"1": "x", "2": "y"}}
    cut = box(0, 0, 10, 20)
    assert main_plate(p, [cut], a, m).equals(p.difference(cut))
    assert main_plate(p, [cut], {**a, "grids": {"1": "x", "2": "x"}}, m) is None
    assert main_plate(p, [cut], a, {**m, "mm": 250}) is None


def test_resolution():
    item = {"type": "change", "code": "ok", "target": 2000, "z0": 0, "z1": 1700}
    st = {
        "now": 2,
        "opposite": 2,
        "old": 0,
        "parts": ["gid"],
        "tags": ["z"],
        "z0": 0,
        "z1": 1700,
    }
    patches = {"z": {"basis": "drop", "z0": 1700, "z1": 2000}}
    assert resolve_face(item, st, patches) == "drop"
    assert resolve_face(item, {**st, "z1": 2000}, patches) == "height"
    assert resolve_face(item, {**st, "now": 1}, patches) is None
    assert resolve_face(item, {**st, "opposite": 1}, patches) is None
    assert resolve_face({**item, "type": "blocked"}, st, patches) is None
    assert resolve_face({**item, "type": "conflict"}, st, patches) is None
    assert resolve_face(item, st, {}) is None
