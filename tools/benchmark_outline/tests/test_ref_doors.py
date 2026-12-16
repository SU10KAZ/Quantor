import copy
import json
from pathlib import Path

import pytest

from benchmark_outline.cli import main
from benchmark_outline.compare import compare_by_type
from benchmark_outline.compare_doors import compare_doors
from benchmark_outline.jsonx import Json, JsonObject, arr, obj
from benchmark_outline.models import DoorsCompare
from benchmark_outline.refraster import parse_ref_raster

from .bench_support import (
    FIXTURES,
    REF_DOORS,
    load_types_walls,
    make_artifacts,
    put_artifact,
    ref_door,
    ref_raster_data,
    write_ref_raster,
)


def _doors(
    doors: list[JsonObject] | None = None,
    walls: JsonObject | None = None,
    regions: list[tuple[float, float, float, float]] | None = None,
    tol: float = 300.0,
) -> DoorsCompare:
    ref = parse_ref_raster(ref_raster_data(doors if doors is not None else REF_DOORS))
    result = compare_doors(walls or load_types_walls(), ref, regions or [], tol)
    assert result is not None
    return result


def test_no_doors_in_reference_means_no_comparison() -> None:
    ref = parse_ref_raster(ref_raster_data())
    assert ref.doors == ()
    assert compare_by_type(load_types_walls(), ref).doors is None


def test_door_matching_metrics() -> None:
    d = _doors()
    assert (d.ref_count, d.pred_count, d.matched) == (5, 5, 4)
    assert (d.recall, d.precision) == (0.8, 0.8)
    # ошибки ширины: R1 0, R2 +100 (900 против 800), R3 -50 (750 против 800), R5 0
    assert (d.width_err_mean_mm, d.width_err_mean_abs_mm, d.width_err_max_abs_mm) == (
        12.5,
        37.5,
        100.0,
    )
    assert d.without_gap == 1  # D3: door_without_gap, сопоставлена по центру блока
    assert d.ambiguous_matched == 1  # R5: подошёл второй из двух центров
    assert [u.id for u in d.unmatched_ref] == ["R4"]
    assert [u.id for u in d.unmatched_pred] == ["D4"]
    # координаты примеров: мм и pt (кадр эталона: k = 40, начало (1; 2))
    assert d.unmatched_ref[0].center_mm == [9000.0, 1100.0]
    assert d.unmatched_ref[0].center_pt == [226.0, -25.5]
    assert d.unmatched_pred[0].width_mm == 800.0


def test_tolerance_is_a_parameter() -> None:
    assert [s.matched for s in _doors(tol=2500).slices] == [2, 4, 4, 5]
    assert _doors(tol=50.0).matched == 2  # R1 и R5 (нулевое расстояние); R2, R3 — 100 мм
    assert _doors(tol=100.0).matched == 4
    assert _doors(tol=1000.0).matched == 4  # R4 и D4 разнесены на 2000 мм
    assert _doors(tol=2500.0).matched == 5


def test_one_to_one_matching() -> None:
    walls = load_types_walls()
    extra = copy.deepcopy(obj(arr(walls["openings"])[0]))
    extra["id"] = "D1b"
    arr(walls["openings"]).append(extra)  # вторая дверь на том же месте
    d = _doors([ref_door("R1", 800, [(1000, 1100)], (1000, 500))], walls)
    assert (d.matched, d.pred_count, d.recall, d.precision) == (1, 6, 1.0, round(1 / 6, 5))
    assert len(d.unmatched_pred) == 5


def test_raster_assignment_and_constraints() -> None:
    refs = [ref_door(str(x), 800, [(x, 0)], (x, 0)) for x in (0, 320)]
    walls: JsonObject = {
        "openings": [
            {"kind": "door", "center": [x, 0], "host_id": "W", "direction": [1, 0], "width_mm": 800}
            for x in (290, 530)
        ]
    }
    assert _doors(refs, walls).matched == 2
    refs[0]["host_id"] = "other"
    assert _doors(refs, walls).matched == 1
    obj(arr(refs[1]["leaves"])[0])["blade_end_mm"] = [0, 800]
    assert _doors(refs, walls).matched == 0


def test_ignore_regions_remove_doors_from_both_sides() -> None:
    # окна в мм вокруг R4 (9000; 1100) и D4 (7000; 1100)
    regions = [(8800.0, 800.0, 9200.0, 1200.0), (6800.0, 800.0, 7200.0, 1200.0)]
    d = _doors(regions=regions)
    assert (d.excluded_ref, d.excluded_pred) == (1, 1)
    assert (d.ref_count, d.pred_count, d.matched) == (4, 4, 4)
    assert d.unmatched_ref == [] and d.unmatched_pred == []
    assert (d.recall, d.precision) == (1.0, 1.0)


def test_zone_in_pt_reaches_doors_through_compare_by_type() -> None:
    ref = parse_ref_raster(ref_raster_data(REF_DOORS))
    # pt -> мм: x = (x_pt - 1) * 40, y = (2 - y_pt) * 40; окна вокруг R4 и D4
    zones = [[220.0, -30.0, 232.0, -20.0], [170.0, -30.0, 182.0, -20.0]]
    result = compare_by_type(load_types_walls(), ref, zones)
    assert result.doors is not None
    assert (result.doors.excluded_ref, result.doors.excluded_pred) == (1, 1)
    assert result.doors.matched == 4


def test_loader_rejects_bad_doors() -> None:
    def bad(**changes: Json) -> JsonObject:
        door = copy.deepcopy(REF_DOORS[0])
        door.update(changes)
        return door

    for mutated in (
        bad(width_mm=0),
        bad(blade_source="guess"),
        bad(centers_mm=[]),
        bad(centers_mm=[[1, 2], [3, 4]]),  # два центра — только у ambiguous
        bad(block_center_mm=[1]),
        bad(leaves=[]),
        bad(id=""),
    ):
        with pytest.raises(ValueError, match=r"ref_raster\.json"):
            parse_ref_raster(ref_raster_data([mutated]))
    with pytest.raises(ValueError, match="id дверей повторяются"):
        parse_ref_raster(ref_raster_data([REF_DOORS[0], REF_DOORS[0]]))


def test_run_report_has_door_row_and_is_deterministic(tmp_path: Path) -> None:
    artifacts = make_artifacts(tmp_path / "artifacts")
    for job_id in ("a-walls0", "a-walls1", "a-other-page", "b-walls0"):
        put_artifact(artifacts, job_id, "walls.json", load_types_walls())
    write_ref_raster(tmp_path / "ref_raster.json", ref_raster_data(REF_DOORS, mm_per_pt=35.0))
    sheet = {
        "id": "sheet-a",
        "rows_json": str(FIXTURES / "jobs.json"),
        "artifacts_dir": str(artifacts),
        "root_job_id": "a-root",
        "reference_raster": "ref_raster.json",
    }
    (tmp_path / "set.json").write_text(json.dumps([sheet]), encoding="utf-8")
    outs = [tmp_path / "o1", tmp_path / "o2"]
    for out in outs:
        assert main(["run", "--set", str(tmp_path / "set.json"), "--out", str(out)]) == 0
    for name in ("metrics.json", "report.md"):
        assert (outs[0] / name).read_bytes() == (outs[1] / name).read_bytes()
    report = (outs[0] / "report.md").read_text(encoding="utf-8")
    # k = 35: допуск 300 мм, у R2/R3 расстояние 100 мм
    assert "| двери | 5 | 5 | 4 | 80.0% | 80.0% | 12.5 / 37.5 / 100.0 | 1 | 1 |" in report
    assert "без пары в walls.json (есть в эталоне) (1)" in report
    assert "  - R4: центр (" in report and "  - D4: центр (" in report
    metrics = json.loads((outs[0] / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["sheets"][0]["raster_comparison"]["doors"]["matched"] == 4
    assert metrics["schema"] == "quantor.benchmark_outline.v2"
    assert "doors.v2" in report
