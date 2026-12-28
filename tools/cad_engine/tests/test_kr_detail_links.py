import pytest
from kr_detail_links import detail_key
from kr_detail_rebuild import check_new
from shapely import box, to_wkb

shape = box(0, 0, 500, 500)
ls = [(0, 3000, shape)]
row = {"view": "1", "tag": "1:v2:span", "z0": 0, "z1": 3000, "kind": "vertical"}
p = dict(row, basis="continuous", shape=to_wkb(shape, hex=True))


def link(r, p):
    return detail_key(r, ls, {r["tag"]: p})


def test_span():
    assert link(row, p) == ("1", "v2")
    assert link(dict(row, tag="1:v2:1"), None) == ("1", "v2")


@pytest.mark.parametrize(
    "changes",
    [
        {"z0": 1},
        {"z1": 3001},
        {"tag": "1:v3:span"},
        {"basis": "stem"},
        {"kind": "floor_slab"},
        {"shape": to_wkb(box(0, 0, 499, 500), hex=True)},
    ],
)
def test_mismatched(changes):
    assert link(row, dict(p, **changes)) is None


def test_unknown():
    assert link(row, None) is None
    assert link(dict(row, tag="1:v2:stem"), p) is None


def test_collision():
    a = dict(p, key="v2", evidence={"type": "label"})
    assert check_new({"source": ls}, {"other": a})["other"] != "ok"
    assert check_new({}, {"other": a})["other"] == "ok"
    with pytest.raises(ValueError):
        check_new({}, {"other": dict(a, evidence={})})


def test_align_shared_edge():
    from kr_detail_rebuild import align_plate

    host = box(0, 0, 500, 500)
    raw = box(499.81, 0, 999.9, 500)
    assert align_plate(raw, host).equals(box(500, 0, 1000, 500))
    assert align_plate(raw, box(0, 0, 501, 500)) is None
    assert align_plate(raw, box(0, 0, 500, 20)) is None


def test_beam_host():
    from kr_detail_rebuild import validate_beam

    host = {"kind": "floor_slab", "view": "2", "gid": "plate", "z0": 1000, "z1": 1200}
    p = {
        "view": "2",
        "kind": "beam",
        "z0": 0,
        "z1": 1000,
        "shape": shape,
        "evidence": {
            "section_check": {"ok": True, "code": "exact"},
            "label_pt": [1, 1],
            "plate": "plate",
            "b_mm": 500,
            "top_mm": 1200,
            "h_mm": 1200,
            "slab_t_mm": 200,
            "mask_mm2": shape.area,
            "shape_m3": 0.25,
        },
    }
    body = [(1000, 1200, shape)]
    validate_beam(p, host, body)
    for k, v in (("z0", 1001), ("z1", 1201), ("view", "3"), ("gid", "other")):
        with pytest.raises(ValueError):
            validate_beam(p, dict(host, **{k: v}), body)
    with pytest.raises(ValueError):
        validate_beam(p, host, [(1000, 1200, box(0, 0, 480, 500))])
    with pytest.raises(ValueError):
        validate_beam(dict(p, z0=100), host, body)


@pytest.mark.parametrize("vol", [0, -1, float("nan"), float("inf")])
def test_bad_expected(vol):
    from kr_detail_rebuild import readback_error

    assert readback_error(None, vol) == ("volume", None)
