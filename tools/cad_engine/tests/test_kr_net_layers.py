import pytest
from kr_net_layers import check_layers, split_group, volume
from shapely import box


def test_partial_clipping_preserves_occupied_space():
    recs = [
        {"gid": "wall", "kind": "vertical", "z0": -2, "z1": 10},
        {"gid": "slab", "kind": "floor_slab", "z0": 5, "z1": 8},
        {"gid": "next", "kind": "vertical", "z0": 8, "z1": 20},
    ]
    shapes = {
        "wall": box(0, 0, 20, 20),
        "slab": box(5, 0, 30, 30),
        "next": box(0, 0, 20, 20),
    }
    changed, logs = split_group(recs, shapes)
    assert logs[0]["accepted"] is False
    assert set(changed) == {"wall"}
    assert volume(changed["wall"]) == pytest.approx((7 * 400 + 3 * 100) / 1e9)
    assert len(logs[0]["pairs"]) == 2
    assert split_group(recs[::-1], shapes) == (changed, logs)


def test_absent_body_or_changed_union():
    p = box(0, 0, 10, 10)
    r = {"gid": "a", "kind": "vertical", "z0": 0, "z1": 100}
    with pytest.raises(ValueError, match="missing_body"):
        split_group([r, {**r, "gid": "b"}], {"a": p, "b": p})
    with pytest.raises(ValueError, match="changed_union"):
        check_layers({"a": [(0, 100, p)]}, {"a": [(0, 99, p)]})
    with pytest.raises(ValueError, match="overlap"):
        check_layers({"a": [(0, 100, p)]}, {"a": [(0, 100, p), (1, 32, p)]})


def test_through_plate_does_not_leave_disconnected_wall_cap():
    rows = [
        {"gid": "wall", "kind": "vertical", "z0": 0, "z1": 1300},
        {"gid": "upper", "kind": "vertical", "z0": 1200, "z1": 2000},
        {"gid": "plate", "kind": "floor_slab", "z0": 1000, "z1": 1200},
    ]
    shapes = {
        "wall": box(10, 10, 110, 110),
        "upper": box(10, 10, 109, 110),
        "plate": box(0, 0, 500, 500),
    }
    changed, logs = split_group(rows, shapes)
    assert logs[0]["continuous"] == ["wall"]
    assert "wall" not in changed
    assert changed["upper"][0][0] == 1300
