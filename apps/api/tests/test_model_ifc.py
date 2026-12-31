"""Запись модели Quantor в IFC4 (ADR-0071): синтетические тела, без базы и хранилища."""

from __future__ import annotations

import hashlib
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
from app.services.model_ifc import (
    FaceSetGeometry,
    ModelBuilding,
    ModelIfc,
    ModelSolid,
    ModelStorey,
    model_ifc,
)

PROJECT = uuid.UUID(int=7)
MOMENT = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
REFERENCE_VIEW = "ReferenceView_V1.2"
SQUARE = [(0.0, 0.0), (6000.0, 0.0), (6000.0, 4000.0), (0.0, 4000.0)]
HOLE = [(1000.0, 1000.0), (2000.0, 1000.0), (2000.0, 2000.0), (1000.0, 2000.0)]
TINY_HOLE = [(100.0, 100.0), (100.4, 100.0), (100.4, 100.4), (100.0, 100.4)]


@dataclass(frozen=True)
class Written:
    data: bytes
    report: ModelIfc


def _write(
    buildings: Sequence[ModelBuilding],
    *,
    view_definition: str = "CoordinationView",
    allow_assumptions: bool = False,
) -> Written:
    out = io.BytesIO()
    report = model_ifc(
        buildings,
        out,
        project_id=PROJECT,
        project_name="Объект",
        moment=MOMENT,
        view_definition=view_definition,
        allow_assumptions=allow_assumptions,
    )
    return Written(out.getvalue(), report)


def _export(
    *solids: ModelSolid,
    elevation: float = 3000.0,
    view_definition: str = "CoordinationView",
    allow_assumptions: bool = False,
) -> Written:
    storey = ModelStorey(key="z3000", label="2 этаж", elevation_mm=elevation, solids=solids)
    return _write(
        [ModelBuilding(key="k1", label="Корпус 1", storeys=[storey])],
        view_definition=view_definition,
        allow_assumptions=allow_assumptions,
    )


def _entities(data: bytes) -> dict[str, str]:
    return dict(re.findall(r"^#(\d+)=(.*);$", data.decode("ascii"), flags=re.MULTILINE))


def _of(entities: dict[str, str], name: str) -> list[str]:
    return [body for body in entities.values() if body.startswith(f"{name}(")]


def _guids(data: bytes) -> list[str]:
    return re.findall(r"^#\d+=IFC\w+\('([0-9A-Za-z_$]{22})',", data.decode("ascii"), re.MULTILINE)


SLAB = ModelSolid("slab", "floor_slab", SQUARE, 2800, 3000, holes=[HOLE])
WALL = ModelSolid("w1", "monolith_wall", SQUARE, 3000, 5800, props={"Лист": "План 2 этажа"})


@pytest.mark.parametrize(
    ("view", "digest"),
    [
        ("CoordinationView", "842d48709565908532ffa8991e1faa131c6b949f27e8cefe83873332b89f0527"),
        (REFERENCE_VIEW, "360878e0eae03f15d5376c8a36f96dea52376031402c84cf4ff4fda8ab8a07eb"),
    ],
)
def test_legacy_bytes_without_wall_metadata(view: str, digest: str) -> None:
    # Байты синтетического примера на cf3e5065 с фиксированными PROJECT и MOMENT.
    assert hashlib.sha256(_export(SLAB, WALL, view_definition=view).data).hexdigest() == digest


def test_reference_wall_material_is_shared_without_layers() -> None:
    first = replace(
        WALL,
        kind="masonry",
        material="Block 'A'",
        height_basis="shaft_enclosure",
        thickness_nominal_mm=80,
        resolution_source="confirmed",
    )
    second = replace(WALL, key="w2", material=first.material)
    data = _export(first, second, view_definition=REFERENCE_VIEW).data
    entities = _entities(data)
    assert _of(entities, "IFCMATERIAL") == ["IFCMATERIAL('Block ''A''',$,$)"]
    material = next(k for k, v in entities.items() if v.startswith("IFCMATERIAL("))
    links = _of(entities, "IFCRELASSOCIATESMATERIAL")
    assert len(links) == 2
    for key, entity in entities.items():
        if entity.startswith("IFCWALL("):
            assert any(link.endswith(f"(#{key}),#{material})") for link in links)
    assert b"IFCMATERIALLAYER" not in data
    assert data.count(b"'HeightBasis',$,IFCTEXT('shaft_enclosure')") == 1
    assert data.count(b"'ThicknessNominalMm',$,IFCINTEGER(80)") == 1
    assert data.count(b"'HeightResolutionSource',$,IFCTEXT('rule_derived')") == 1
    assert b"'ResolutionSource'" not in data and b"'confirmed'" not in data
    assert _export(first).data == _export(replace(WALL, kind="masonry")).data


@pytest.mark.parametrize("kind", ["opening", "lift_shaft"])
def test_material_for_a_void_is_rejected(kind: str) -> None:
    with pytest.raises(ValueError, match="IFCMATERIAL"):
        _export(replace(WALL, kind=kind, material="brick_solid"), view_definition=REFERENCE_VIEW)


def test_accepted_model_skips_assumed_height_before_writing_material() -> None:
    assumed = replace(
        WALL,
        key="assumed",
        material="brick_solid",
        height_basis="shaft_enclosure",
        resolution_source="skill_assumption",
    )
    manual = replace(WALL, height_basis="manual", resolution_source="confirmed")
    result = _export(assumed, manual, view_definition=REFERENCE_VIEW)
    assert result.report.skipped == (("Корпус 1 / 2 этаж / assumed", "skill_assumption"),)
    assert result.data == _export(manual, view_definition=REFERENCE_VIEW).data
    assert b"'HeightResolutionSource',$,IFCTEXT('confirmed')" in result.data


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


def test_assumptions_require_explicit_draft_before_writing() -> None:
    door = ModelSolid("d", "door", HOLE, 3000, 5100, assumption_properties={"RuleId": "height"})
    storey = ModelStorey("s", "Этаж", 3000, [WALL, door])
    out = io.BytesIO()
    with pytest.raises(ValueError, match="allow_assumptions"):
        model_ifc(
            [ModelBuilding("b", "Корпус", [storey])],
            out,
            project_id=PROJECT,
            project_name="Объект",
            moment=MOMENT,
            view_definition=REFERENCE_VIEW,
        )
    assert not out.getvalue()
    draft = _export(WALL, door, view_definition=REFERENCE_VIEW, allow_assumptions=True)
    assert draft.data.count(b"'Quantor_Assumption'") == 1


def _checked_reference(
    tmp_path: Path, *solids: ModelSolid, allow_assumptions: bool = False
) -> Path:
    profile = pytest.importorskip("tools.ifc_core.moscow_profile")
    validator = pytest.importorskip("ifcopenshell.validate")
    result = _export(*solids, view_definition=REFERENCE_VIEW, allow_assumptions=allow_assumptions)
    assert not result.report.skipped and not result.report.unmapped_kinds
    path = tmp_path / ("ar-assumptions-draft.ifc" if allow_assumptions else "ar.ifc")
    path.write_bytes(result.data)
    report = profile.check_moscow_ifc(path)
    assert report.disallowed_entities == ()
    assert report.schema_issues == ()
    assert report.schema_validated and report.content_verified
    logger = validator.json_logger()
    validator.validate(str(path), logger, express_rules=True)
    assert not logger.statements
    return path


def test_reference_wall_material_round_trip(tmp_path: Path) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    wall = replace(WALL, kind="masonry", material="Блок 'А'", thickness_nominal_mm=100)
    model = ifc.open(str(_checked_reference(tmp_path, wall)))
    (material,) = model.by_type("IfcMaterial")
    (relation,) = model.by_type("IfcRelAssociatesMaterial")
    assert material.Name == wall.material
    assert relation.RelatingMaterial == material
    assert relation.RelatedObjects == tuple(model.by_type("IfcWall"))


@pytest.mark.parametrize(
    ("kind", "entity", "predefined", "object_type"),
    [
        ("door", "IfcDoor", "DOOR", "door"),
        ("lift_door", "IfcDoor", "DOOR", "LIFT_DOOR"),
        ("window", "IfcWindow", "WINDOW", "window"),
    ],
)
def test_reference_opening_and_filling(
    tmp_path: Path, kind: str, entity: str, predefined: str, object_type: str
) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    outline = [(0, 0), (6000, 0), (6000, 200), (0, 200)]
    wall = ModelSolid("w1", "monolith_wall", outline, 3000, 5800)
    bottom = 3900 if kind == "window" else 3000
    ring = [(500, 0), (1500, 0), (1500, 200), (500, 200)]
    opening = ModelSolid("o", "opening", ring, bottom, 5100, host_key=wall.key)
    filling = ModelSolid(
        "f",
        kind,
        ring,
        bottom,
        5100,
        fills_opening_key=opening.key,
        assumption_properties={"RuleId": "height", "Alternatives": [2000, 2100]},
    )
    # Ссылки на элементы, которые будут записаны позже.
    path = _checked_reference(tmp_path, filling, opening, wall, allow_assumptions=True)
    model = ifc.open(str(path))
    (host,) = model.by_type("IfcWall")
    (void,) = model.by_type("IfcOpeningElement")
    (product,) = model.by_type(entity)
    assert void.PredefinedType == "OPENING"
    assert product.PredefinedType == predefined and product.ObjectType == object_type
    (voids,) = model.by_type("IfcRelVoidsElement")
    (fills,) = model.by_type("IfcRelFillsElement")
    assert voids.RelatingBuildingElement == host and voids.RelatedOpeningElement == void
    assert fills.RelatingOpeningElement == void and fills.RelatedBuildingElement == product
    (contained,) = model.by_type("IfcRelContainedInSpatialStructure")
    assert set(contained.RelatedElements) == {host, product}
    sets = {
        rel.RelatingPropertyDefinition.Name: rel.RelatingPropertyDefinition
        for rel in product.IsDefinedBy
    }
    assert set(sets) == {"Quantor_Source", "Quantor_Assumption"}
    props = sets["Quantor_Assumption"].HasProperties
    assert {p.Name: p.NominalValue.wrappedValue for p in props} == {
        "RuleId": "height",
        "Alternatives": "[2000, 2100]",
    }
    assert b"Pset_Quantor_Assumption" not in path.read_bytes()
    reordered = _export(
        wall, opening, filling, view_definition=REFERENCE_VIEW, allow_assumptions=True
    )
    ids = _guids(path.read_bytes())
    assert len(ids) == len(set(ids))
    assert sorted(ids) == sorted(_guids(reordered.data))
    assert host.GlobalId == _of(_entities(_export(wall).data), "IFCWALL")[0].split("'")[1]


def test_reference_stair_aggregates_tessellation_and_landing(tmp_path: Path) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    stair = ModelSolid("s", "stair", (), 3000, 3000)
    mesh = FaceSetGeometry(
        coord_list=(
            (0, 0, 0),
            (2400, 0, 1200),
            (2400, 1000, 1200),
            (0, 1000, 0),
            (0, 0, 150),
            (2400, 0, 1350),
            (2400, 1000, 1350),
            (0, 1000, 150),
        ),
        faces=(
            (1, 4, 3, 2),
            (5, 6, 7, 8),
            (1, 2, 6, 5),
            (2, 3, 7, 6),
            (3, 4, 8, 7),
            (4, 1, 5, 8),
        ),
    )
    flight = ModelSolid("f", "stair_flight", (), 3000, 4350, mesh=mesh, parent_key=stair.key)
    ring = [(2400, 0), (3400, 0), (3400, 1000), (2400, 1000)]
    landing = ModelSolid("l", "stair_landing", ring, 4200, 4350, parent_key=stair.key)
    path = _checked_reference(tmp_path, flight, stair, landing)
    model = ifc.open(str(path))
    (aggregate,) = model.by_type("IfcStair")
    (run,) = model.by_type("IfcStairFlight")
    (slab,) = model.by_type("IfcSlab")
    assert aggregate.PredefinedType == "NOTDEFINED" and aggregate.Representation is None
    assert run.PredefinedType == "STRAIGHT" and slab.PredefinedType == "LANDING"
    (relation,) = aggregate.IsDecomposedBy
    assert relation.is_a("IfcRelAggregates") and set(relation.RelatedObjects) == {run, slab}
    (contained,) = model.by_type("IfcRelContainedInSpatialStructure")
    assert contained.RelatedElements == (aggregate,)
    (rep,) = run.Representation.Representations
    assert (rep.RepresentationIdentifier, rep.RepresentationType) == ("Body", "Tessellation")
    (item,) = rep.Items
    assert item.is_a("IfcPolygonalFaceSet") and item.Closed is True
    assert item.Coordinates.CoordList == mesh.coord_list
    assert tuple(face.CoordIndex for face in item.Faces) == mesh.faces


def test_reference_lift_shaft_is_a_storey_space(tmp_path: Path) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    path = _checked_reference(tmp_path, ModelSolid("sh", "lift_shaft", SQUARE, 3000, 5800))
    model = ifc.open(str(path))
    (shaft,) = model.by_type("IfcSpace")
    assert shaft.CompositionType == "ELEMENT" and shaft.PredefinedType == "INTERNAL"
    (relation,) = shaft.Decomposes
    assert relation.RelatingObject.is_a("IfcBuildingStorey")
    assert not model.by_type("IfcRelContainedInSpatialStructure")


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
