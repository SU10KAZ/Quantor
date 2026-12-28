"""Запись модели Quantor в IFC4 (ADR-0071): синтетические тела, без базы и хранилища."""

from __future__ import annotations

import io
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.model_ifc import ModelBuilding, ModelIfc, ModelSolid, ModelStorey, model_ifc

PROJECT = uuid.UUID(int=7)
MOMENT = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
SQUARE = [(0.0, 0.0), (6000.0, 0.0), (6000.0, 4000.0), (0.0, 4000.0)]
HOLE = [(1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0), (1000.0, 2000.0)]


@dataclass(frozen=True)
class Written:
    data: bytes
    report: ModelIfc


def _write(buildings: Sequence[ModelBuilding]) -> Written:
    out = io.BytesIO()
    report = model_ifc(buildings, out, project_id=PROJECT, project_name="Объект", moment=MOMENT)
    return Written(out.getvalue(), report)


def _export(*solids: ModelSolid, elevation: float = 3000.0) -> Written:
    storey = ModelStorey(key="z3000", label="2 этаж", elevation_mm=elevation, solids=solids)
    return _write([ModelBuilding(key="k1", label="Корпус 1", storeys=[storey])])


def _entities(data: bytes) -> dict[str, str]:
    return dict(re.findall(r"^#(\d+)=(.*);$", data.decode("ascii"), flags=re.MULTILINE))


def _of(entities: dict[str, str], name: str) -> list[str]:
    return [body for body in entities.values() if body.startswith(f"{name}(")]


def _guids(data: bytes) -> list[str]:
    return re.findall(r"^#\d+=IFC\w+\('([0-9A-Za-z_$]{22})',", data.decode("ascii"), re.MULTILINE)


SLAB = ModelSolid("slab", "floor_slab", SQUARE, 2800, 3000, holes=[HOLE])
WALL = ModelSolid("w1", "monolith_wall", SQUARE, 3000, 5800, props={"Лист": "План 2 этажа"})


def test_every_reference_points_to_an_earlier_entity() -> None:
    entities = _entities(_export(SLAB, WALL).data)
    for number, body in entities.items():
        text = re.sub(r"'(?:[^']|'')*'", "", body)
        for reference in re.findall(r"#(\d+)", text):
            assert int(reference) < int(number)


def test_solid_keeps_height_and_hole() -> None:
    entities = _entities(_export(SLAB, WALL).data)
    depths = [body.rsplit(",", 1)[1] for body in _of(entities, "IFCEXTRUDEDAREASOLID")]
    assert depths == ["200.0)", "2800.0)"]
    assert len(_of(entities, "IFCARBITRARYPROFILEDEFWITHVOIDS")) == 1
    assert len(_of(entities, "IFCARBITRARYCLOSEDPROFILEDEF")) == 1


def test_slab_is_placed_below_its_storey() -> None:
    entities = _entities(_export(SLAB).data)
    assert "IFCCARTESIANPOINT((0.,0.,3000.0))" in entities.values()
    assert "IFCCARTESIANPOINT((0.,0.,-200.0))" in entities.values()


def test_kinds_map_to_classes_and_unknown_kind_is_reported() -> None:
    result = _export(SLAB, WALL, ModelSolid("x", "stair", SQUARE, 3000, 5800))
    entities = _entities(result.data)
    assert len(_of(entities, "IFCSLAB")) == 1
    assert len(_of(entities, "IFCWALL")) == 1
    assert len(_of(entities, "IFCBUILDINGELEMENTPROXY")) == 1
    assert result.report.unmapped_kinds == ("stair",)
    assert result.report.written == {"floor_slab": 1, "monolith_wall": 1, "stair": 1}


def test_broken_solids_are_reported_not_written() -> None:
    line = ModelSolid("line", "masonry", [(0, 0), (1000, 0), (0, 0)], 3000, 5800)
    flat = ModelSolid("flat", "masonry", SQUARE, 3000, 3000)
    result = _export(line, flat)
    assert result.report.written == {}
    assert [reason for _, reason in result.report.skipped] == [
        "контур вырожден",
        "высота не определена или нулевая",
    ]


def test_global_ids_are_unique_and_survive_repeat() -> None:
    first = _export(SLAB, WALL)
    ids = _guids(first.data)
    assert len(ids) == len(set(ids))
    # Лишний элемент не сдвигает id остальных.
    extra = ModelSolid("w0", "masonry", SQUARE, 3000, 5800)
    assert set(ids) <= set(_guids(_export(extra, SLAB, WALL).data))


def test_repeated_key_is_reported_and_does_not_stop_export() -> None:
    result = _export(SLAB, WALL, WALL)
    assert result.report.written == {"floor_slab": 1, "monolith_wall": 1}
    assert [reason for _, reason in result.report.skipped] == ["повтор ключа конструкции"]


def _axis(label: str, orient: str, at: float) -> ObjectBaseCoordinationAxis:
    vertical = orient == "vertical"
    return ObjectBaseCoordinationAxis.model_validate(
        {
            "label": label,
            "orient": orient,
            "point_mm": [at, 0.0] if vertical else [0.0, at],
            "direction": [0.0, 1.0] if vertical else [1.0, 0.0],
            "views": 1,
            "spread_mm": 0,
        }
    )


def test_grid_is_written_on_every_storey_or_reported() -> None:
    axes = [_axis("1", "vertical", 0), _axis("2", "vertical", 6000), _axis("А", "horizontal", 0)]
    storeys = [
        ModelStorey(key=f"z{z}", label=str(z), elevation_mm=z, solids=[SLAB]) for z in (0, 3000)
    ]

    def export(used: list[ObjectBaseCoordinationAxis]) -> Written:
        return _write([ModelBuilding(key="k1", label="Корпус 1", storeys=storeys, axes=used)])

    full = export(axes)
    assert len(_of(_entities(full.data), "IFCGRID")) == 2
    assert len(_of(_entities(full.data), "IFCGRIDAXIS")) == 6
    assert full.report.without_grid == ()
    ids = _guids(full.data)
    assert len(ids) == len(set(ids))
    # Одна семья осей сеткой не является.
    half = export(axes[:2])
    assert _of(_entities(half.data), "IFCGRID") == []
    assert half.report.without_grid == ("Корпус 1",)


def test_review_volume_preserves_element_identity_and_holes() -> None:
    """Два профиля общей детали. В одном отверстие в 1 м². Высота 2 м."""
    first = ModelSolid("part1", "floor_slab", SQUARE, 1000, 3000, [HOLE])
    part = [(x + 7500, y) for x, y in HOLE]
    report = ModelSolid(
        "part1",
        "floor_slab",
        SQUARE,
        1000,
        3000,
        [HOLE],
        extra_profiles=[(part, ())],
        report_shape_volume=True,
    )
    before = _entities(_export(first).data)
    after = _entities(_export(report).data)
    assert not _of(before, "IFCQUANTITYVOLUME")
    assert len(_of(after, "IFCEXTRUDEDAREASOLID")) == 2
    assert len(_of(after, "IFCSLAB")) == 1
    assert _of(before, "IFCSLAB")[0].split(",")[0] == _of(after, "IFCSLAB")[0].split(",")[0]
    assert ",48.000000000000," in _of(after, "IFCQUANTITYVOLUME")[0]
    assert any("CUBIC_METRE" in row for row in _of(after, "IFCSIUNIT"))


def test_bad_additional_profile_rejects_whole_element() -> None:
    slab = ModelSolid("broken", "floor_slab", SQUARE, 1000, 3000, extra_profiles=[(SQUARE[:2], ())])
    result = _export(slab)
    assert len(result.report.skipped) == 1
    assert not _of(_entities(result.data), "IFCSLAB")


def test_review_only_preserves_valid_submillimetre_hole() -> None:
    tiny = [(100, 100), (100.4, 100), (100.4, 100.4), (100, 100.4)]
    for precise in (False, True):
        sample = ModelSolid(
            "tiny",
            "floor_slab",
            SQUARE,
            0,
            100,
            [tiny],
            report_shape_volume=True,
            precise_voids=precise,
        )
        result = _export(sample)
        assert bool(result.report.skipped) != precise
        assert len(_of(_entities(result.data), "IFCARBITRARYPROFILEDEFWITHVOIDS")) == int(precise)
