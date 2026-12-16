import pytest

from benchmark_outline.compare import compare_walls, match_doors, value_diff
from benchmark_outline.jsonx import JsonObject, arr, obj
from benchmark_outline.models import WallConnectivity
from benchmark_outline.wall_connectivity import connectivity

from .bench_support import clone, construction, load_ref, shift_y


def test_optimal_doors_and_independent_slices() -> None:
    def doors(*xs: int) -> JsonObject:
        return {"openings": [{"kind": "door", "center": [x, 0]} for x in xs]}

    result = match_doors(doors(290, 530), doors(0, 320), 300)
    assert result.metric_version == "doors.v2"
    assert [(s.tolerance_mm, s.matched, s.total_distance_mm) for s in result.slices] == [
        (50, 1, 30),
        (100, 1, 30),
        (300, 2, 500),
    ]
    # Обе перестановки допустимы, жадная даёт 21 вместо 19.
    result = match_doors(doors(9, 20), doors(0, 10), 50)
    assert result.slices[0].total_distance_mm == 19


def test_door_compatibility() -> None:
    door: JsonObject = {
        "kind": "door",
        "center": [0, 0],
        "direction": [1, 0],
        "host_id": "A",
        "width_mm": 800,
    }
    ref: JsonObject = {"openings": [door]}
    changes: list[JsonObject] = [{"host_id": "B"}, {"direction": [0, 1]}, {"width_mm": 1400}]
    for change in changes:
        changed = door | change
        assert match_doors({"openings": [changed]}, ref, 300).matched == 0
    assert match_doors({"openings": [dict(door, direction=[-1, 0])]}, ref, 300).matched == 1


def test_identical_reference() -> None:
    ref = load_ref()
    result = compare_walls(ref, ref)
    assert all(d.abs_err == 0 and d.rel_err == 0 for d in result.lengths_by_class.values())
    assert all(d.abs_err == 0 for n in result.lengths_by_nominal.values() for d in n.values())
    assert all(r.iou == 1.0 for r in result.iou_by_class.values())
    assert result.iou_by_class["masonry"].connectivity.split == 0
    assert result.doors.recall == 1.0
    assert result.doors.precision == 1.0
    assert result.slab_area_m2 is not None
    assert result.slab_area_m2.abs_err == 0


def test_wall_break_and_bridge_do_not_cancel_each_other() -> None:
    intact = [(0, 12)]
    broken = [(0, 5), (6, 12)]
    ref = {1: intact, 2: intact, 4: broken, 5: broken}
    pred = {1: broken, 2: broken, 4: intact, 5: intact}
    assert connectivity(ref, pred) == WallConnectivity(3, 3, 1, 1, 0, 0)
    # Обход разрыва по соседнему ряду, отдельная потеря и касание только углом.
    pred[0] = intact
    ref[6] = [(12, 14)]
    pred[6] = [(14, 16)]
    assert connectivity(ref, pred) == WallConnectivity(4, 3, 0, 1, 1, 1)


def test_iou_area_exact_cells() -> None:
    ref = load_ref()
    result = compare_walls(ref, ref, grid_mm=20.0)
    # A: 200x5 ячеек = 1000, B: 4x100 = 400, C: 10x10 = 100, F: 20x20 - 10x10 (дыра) = 300
    assert result.iou_by_class["masonry"].ref_area_m2 == pytest.approx(1800 * 0.0004)


def test_shifted_wall_drops_iou() -> None:
    ref = load_ref()
    pred = clone(ref)
    shift_y(construction(pred, "A"), 60.0)  # 3 ячейки из 5: пересечение с эталоном 2 ряда
    result = compare_walls(pred, ref, grid_mm=20.0)
    # P = A'(1000) + B(400) - 12 + C(100) + F(300) = 1788; R = 1800; P∩R = 400+400+100+300 = 1200
    assert result.iou_by_class["masonry"].iou == pytest.approx(
        1200 / (1788 + 1800 - 1200), abs=1e-5
    )
    assert result.iou_by_class["monolith"].iou == 1.0
    assert result.lengths_by_class["masonry"].abs_err == 0  # длина оси не менялась


def test_missing_wall_length_error() -> None:
    ref = load_ref()
    pred = clone(ref)
    pred["constructions"] = [c for c in arr(pred["constructions"]) if obj(c)["id"] != "A"]
    result = compare_walls(pred, ref)
    diff = result.lengths_by_class["masonry"]
    assert (diff.pred, diff.ref, diff.delta, diff.abs_err) == (2.6, 6.6, -4.0, 4.0)
    assert diff.rel_err == pytest.approx(4.0 / 6.6, abs=1e-5)
    assert result.lengths_by_nominal["masonry"]["100"].pred == 0.0
    assert result.iou_by_class["masonry"].iou == pytest.approx(800 / 1800, abs=1e-5)


def test_doors_recall_precision() -> None:
    ref = load_ref()
    pred = clone(ref)
    doors = [obj(o) for o in arr(pred["openings"]) if obj(o)["kind"] == "door"]
    doors[0]["center"] = [2100.0, 50.0]  # в допуске 300 мм
    doors[1]["center"] = [9000.0, 50.0]  # мимо
    arr(pred["openings"]).append({"id": "d3", "kind": "door", "center": [9500.0, 0.0]})
    match = match_doors(pred, ref, 300.0)
    assert (match.matched, match.ref_count, match.pred_count) == (1, 2, 3)
    assert match.recall == 0.5
    assert match.precision == pytest.approx(1 / 3, abs=1e-5)


def test_value_diff_zero_reference() -> None:
    assert value_diff(0.0, 0.0).rel_err == 0.0
    assert value_diff(1.0, 0.0).rel_err is None
