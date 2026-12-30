"""Запись модели Quantor в IFC4 (ADR-0071): синтетические тела, без базы и хранилища."""

from __future__ import annotations

import io
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path

import pytest

from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.model_ifc import ModelBuilding, ModelIfc, ModelSolid, ModelStorey, model_ifc

PROJECT = uuid.UUID(int=7)
MOMENT = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
SQUARE = [(0.0, 0.0), (6000.0, 0.0), (6000.0, 4000.0), (0.0, 4000.0)]
HOLE = [(1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0), (1000.0, 2000.0)]
TINY_HOLE = [(100.0, 100.0), (100.4, 100.0), (100.4, 100.4), (100.0, 100.4)]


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


def test_supplied_global_id_changes_only_the_slab() -> None:
    core = pytest.importorskip("tools.ifc_core")
    gid = core.stable_global_id(SLAB.key)
    before = _export(SLAB).data
    after = _export(replace(SLAB, global_id=gid)).data
    assert b"ViewDefinition [CoordinationView]" in after and b"IFCPOLYLINE(" in after
    assert f"IFCSLAB('{gid}',".encode() in after
    original = _of(_entities(before), "IFCSLAB")[0].split("'")[1]
    assert after == before.replace(original.encode(), gid.encode())


@pytest.mark.parametrize("gid", ["", "0" * 21, "1" * 23, "2" * 21 + "'", "3" * 21 + "Я"])
def test_invalid_global_id(gid: str) -> None:
    with pytest.raises(ValueError, match="invalid_or_duplicate_global_id"):
        _export(replace(SLAB, global_id=gid))


def test_duplicate_global_id_including_generated_ids() -> None:
    slab = replace(SLAB, global_id="0" * 22)
    with pytest.raises(ValueError, match="invalid_or_duplicate_global_id"):
        _export(slab, replace(WALL, global_id=slab.global_id))
    ids = _guids(_export(SLAB).data)
    # Идентификаторы проекта и связи запишутся до и после самой плиты.
    for gid in (ids[0], ids[-1]):
        with pytest.raises(ValueError, match="invalid_or_duplicate_global_id"):
            _export(replace(SLAB, global_id=gid))


def test_invalid_view_rejected_before_writing() -> None:
    out = io.BytesIO()
    with pytest.raises(ValueError, match="unsupported_view_definition"):
        model_ifc(
            [], out, project_id=PROJECT, project_name="Test", moment=MOMENT, view_definition="bad"
        )
    assert not out.getvalue()


@pytest.mark.parametrize(
    ("with_grid", "precise", "volume"),
    [(False, False, 4.6), (True, False, 4.6), (False, True, 4.799999968)],
)
def test_reference_view_slab_with_opening(
    tmp_path: Path, with_grid: bool, precise: bool, volume: float
) -> None:
    core = pytest.importorskip("tools.ifc_core")
    profile = pytest.importorskip("tools.ifc_core.moscow_profile")
    if find_spec("ifcopenshell") is None:
        pytest.skip("Проверка схемы доступна в окружении IFC")
    gid = core.stable_global_id(SLAB.key)
    hole = TINY_HOLE if precise else HOLE
    slab = replace(
        SLAB, global_id=gid, holes=[hole], report_shape_volume=True, precise_voids=precise
    )
    axes = [_axis("1", "vertical", 0), _axis("А", "horizontal", 0)] if with_grid else []
    storey = ModelStorey("s", "Этаж", 3000, [slab])
    path = tmp_path / "slab.ifc"
    with path.open("wb") as out:
        model_ifc(
            [ModelBuilding("b", "Корпус", [storey], axes)],
            out,
            project_id=PROJECT,
            project_name="Test",
            moment=MOMENT,
            view_definition="ReferenceView_V1.2",
        )
    entities = _entities(path.read_bytes())
    assert not _of(entities, "IFCPOLYLINE")
    assert len(_of(entities, "IFCCARTESIANPOINTLIST2D")) == 2 + len(axes)
    curves = _of(entities, "IFCINDEXEDPOLYCURVE")
    assert sum("IFCLINEINDEX((1,2,3,4,1))" in row for row in curves) == 2
    assert sum("IFCLINEINDEX((1,2))" in row for row in curves) == len(axes)
    assert len(_of(entities, "IFCGRIDAXIS")) == len(axes)
    assert len(_of(entities, "IFCARBITRARYPROFILEDEFWITHVOIDS")) == 1
    assert not _of(entities, "IFCOPENINGELEMENT")
    assert not _of(entities, "IFCRELVOIDSELEMENT")
    assert f",{volume:.12f}," in _of(entities, "IFCQUANTITYVOLUME")[0]
    report = profile.check_moscow_ifc(path)
    assert report.spf_ok and report.ifc4_ok and report.reference_view_ok
    assert report.entities_ok, report.disallowed_entities
    assert report.schema_validated, report.schema_issues
    assert report.content_verified and report.submission_ready is False
    spec = core.SlabSpec(slab.key, gid, slab.key, tuple(SQUARE), (tuple(hole),), 2800, 3000)
    geometry = core.verify_ifc(path, [spec], expected_sha256=report.ifc_sha256)
    assert geometry.ok, geometry.issues
    assert geometry.measured_volumes_m3[gid] == pytest.approx(volume, abs=1e-12)


@pytest.mark.parametrize(
    ("kind", "ifc_class"), [("monolith_wall", "IfcWall"), ("monolith_column", "IfcColumn")]
)
def test_other_solids_require_explicit_permission(
    tmp_path: Path, kind: str, ifc_class: str
) -> None:
    core = pytest.importorskip("tools.ifc_core")
    if find_spec("ifcopenshell") is None:
        pytest.skip("Проверка геометрии доступна в окружении IFC")
    gid = core.stable_global_id(SLAB.key)
    path = tmp_path / "mixed.ifc"
    path.write_bytes(_export(replace(SLAB, global_id=gid), replace(WALL, kind=kind)).data)
    spec = core.SlabSpec(SLAB.key, gid, SLAB.key, tuple(SQUARE), (tuple(HOLE),), 2800, 3000)
    rejected = core.verify_ifc(path, [spec])
    assert not rejected.ok and any(f"лишнее тело {ifc_class}" in msg for msg in rejected.issues)
    report = core.verify_ifc(path, [spec], allowed_non_slab_classes=(ifc_class,))
    assert report.ok and report.checked_elements == 1, report.issues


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
    for precise in (False, True):
        sample = ModelSolid(
            "tiny",
            "floor_slab",
            SQUARE,
            0,
            100,
            [TINY_HOLE],
            report_shape_volume=True,
            precise_voids=precise,
        )
        result = _export(sample)
        assert bool(result.report.skipped) != precise
        assert len(_of(_entities(result.data), "IFCARBITRARYPROFILEDEFWITHVOIDS")) == int(precise)
