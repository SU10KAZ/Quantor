"""PR-C6. Три синтетических этажа от совмещения листов до повторного чтения IFC4."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import pytest

from app.contracts.cad_building3d import (
    CadBuilding3dFloorRead,
    CadBuilding3dLevelZoneRead,
    CadBuilding3dRead,
    CadBuilding3dStairFlightRead,
    CadBuilding3dStairLandingRead,
    CadBuilding3dStairRead,
    CadBuilding3dWallRead,
)
from app.contracts.cad_constructions import CadConstructionKind, WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_building3d_openings, cad_constructions, cad_model_ifc, cad_stairs_ifc
from app.services.cad_building3d import BuiltFloor, FloorAxes
from app.services.cad_building3d_assembly import build_stack
from app.services.cad_building3d_shafts import build_lift_shafts
from app.services.cad_lift_openings import apply_lift_door_heights
from app.services.model_ifc import model_ifc
from tests.test_cad_floor3d import NO_LEVELS, raw_document

if TYPE_CHECKING:
    import ifcopenshell

PROJECT = UUID(int=42)
NAME = "Корпус А"
MOMENT = datetime(2026, 12, 31, tzinfo=UTC)
RV = "ReferenceView_V1.2"
PACKAGE = "a" * 64
STAIR_ROWS = (500, 3500, 6500, 9500)


def _rect(x: int, y: int, right: int, top: int) -> list[list[int]]:
    return [[x, y], [right, y], [right, top], [x, top]]


def _stair(
    key: str,
    y: int,
    *,
    accepted: bool = True,
    source: str = "confirmed",
    thickness: int | None = 160,
) -> CadBuilding3dStairRead:
    lower = CadBuilding3dStairFlightRead(
        flight_id="lower",
        role="lower",
        start_xy_mm=[10000, y + 600],
        end_xy_mm=[12700, y + 600],
        z_bottom_mm=3000,
        z_top_mm=4500,
        width_mm=1200,
        riser_count=10,
        tread_count=9,
        thickness_mm=thickness,
        resolution_source="confirmed",
    )
    upper = lower.model_copy(
        update={
            "flight_id": "upper",
            "role": "upper",
            "start_xy_mm": [12700, y + 2000],
            "end_xy_mm": [10000, y + 2000],
            "z_bottom_mm": 4500,
            "z_top_mm": 6000,
            "thickness_mm": 160,
        }
    )
    landing = CadBuilding3dStairLandingRead(
        landing_id="landing",
        shell_mm=[[12700, y], [14000, y], [14000, y + 2600], [12700, y + 2600]],
        z_top_mm=4500,
        thickness_mm=200,
        resolution_source="confirmed",
    )
    return CadBuilding3dStairRead(
        stair_id=key,
        from_storey_key="z3000",
        to_storey_key="z6000",
        z_bottom_mm=3000,
        z_top_mm=6000,
        flights=[lower, upper],
        landings=[landing],
        slab_opening_verified=True,
        accepted=accepted,
        resolution_source=source,
        rule_package_sha256=PACKAGE,
    )


def _entrance(floor: CadBuilding3dFloorRead) -> CadBuilding3dFloorRead:
    """Все проёмы шириной 1000 мм. Нахлёст задаёт правый торец стены."""
    walls = list(floor.walls or ())
    openings: list[dict[str, object]] = []

    def opening(host: str, x: int, y: int, thickness: int, *, lift: bool = False) -> None:
        openings.append(
            {
                "id": f"d-{host}",
                "host_id": host,
                "adjacent_ids": [host],
                "kind": "gap" if lift else "door",
                "status": "ok",
                "width_mm": 1000,
                "width_source": "block",
                "thickness_mm": thickness,
                "block_name": None,
                "handle": None,
                "center": [x + 500, y + thickness / 2],
                "direction": [1, 0],
                "lintel": _rect(x, y, x + 1000, y + thickness),
                "opening_height_mm": 2100 if lift else None,
                "opening_height_status": "observed" if lift else None,
            }
        )

    def wall(
        key: str,
        kind: CadConstructionKind,
        y: int,
        thickness: int,
        overlap: int,
        *,
        material: str | None = None,
        basis: str | None = None,
    ) -> None:
        walls.append(
            CadBuilding3dWallRead(
                id=key,
                kind=kind,
                shell=_rect(500, y, 1000 + overlap, y + thickness),
                thickness_nominal_mm=thickness,
                material=material,
                height_basis=basis,
                resolution_source="confirmed",
            )
        )
        opening(key, 1000, y, thickness)

    wall("brick", "masonry", 5000, 250, 900, material="brick_solid")
    wall("block", "masonry", 6000, 200, 899, material="aac_block")
    wall("bath", "frame_partition", 7000, 100, 49, basis="bathroom_wall")
    wall("flat", "frame_partition", 8000, 120, 50, basis="apartment_partition")
    wall("mono", "monolith_wall", 9000, 200, 0)
    wall("gap", "masonry", 10000, 250, 0, material="brick_solid")
    walls.append(
        CadBuilding3dWallRead(
            id="pending",
            kind="frame_partition",
            shell=_rect(500, 11000, 2000, 11100),
            height_basis="partition_unresolved",
            height_pending=True,
        )
    )
    opening("shaft", 4700, 2000, 200, lift=True)
    raw = raw_document(
        floor_elevation_mm=floor.base_z_mm, slab_status="observed", door_height_status="observed"
    )
    raw.update(constructions=[], openings=openings)
    document = WallsDocument.model_validate(raw)
    extras = WallsFloorExtras.model_validate(raw)
    hall = cad_constructions.PartitionZone(
        "room_mop", None, [[4000, 500], [6400, 500], [6400, 2000], [4000, 2000]], "lift_hall"
    )
    context = cad_constructions.PartitionContext(zones=[hall])
    lifted = apply_lift_door_heights(document, extras, context)
    levels = cad_constructions.effective_levels(document.heights, NO_LEVELS)
    return cad_building3d_openings.floor_openings(
        floor.model_copy(update={"walls": walls}), lifted, extras, levels, defer_to_stack=True
    )


def _sheet(number: int) -> BuiltFloor:
    z = 3000 * number
    shaft = _rect(4200, 2200, 6200, 4200)
    # Второй сквозной вырез не имеет лифтовых дверей ни на одном этаже.
    holes = [shaft, _rect(7200, 2200, 9200, 4200)]
    if number == 2:
        holes.extend(_rect(10000, y, 14000, y + 2600) for y in STAIR_ROWS)
    slab = CadBuilding3dLevelZoneRead.model_validate(
        {
            "shell": _rect(0, 0, 15000, 13000),
            "holes": holes,
            "top_mm": z,
            "mark_mm": None,
            "max_mm": None,
            "source": "base",
        }
    )
    enclosure = CadBuilding3dWallRead(
        id="shaft",
        kind="frame_partition",
        shell=_rect(4000, 2000, 6400, 4400),
        holes=[shaft],
        height_basis="shaft_enclosure",
        thickness_nominal_mm=200,
        resolution_source="auto_parsed",
    )
    floor = CadBuilding3dFloorRead(
        job_id=UUID(int=1),
        revision_id=UUID(int=2),
        document_id=UUID(int=3),
        page_index=number - 1,
        view=1,
        label=f"Этаж {number}",
        elevation_known=True,
        base_z_mm=z,
        floor_z_mm=z,
        opening_floor_z_mm=z,
        floor_height_mm=3000,
        floor_height_known=number != 2,
        slab_thickness_mm=200,
        slab_thickness_known=True,
        outline=slab.shell,
        outline_source="slab",
        levels=[slab],
        slab_holes=holes,
        bbox=[0, 0, 15000, 13000],
        corps="А",
        section=None,
        group_key="kA",
        group_label=NAME,
        offset_mm=(0, 0),
        alignment="none",
        alignment_axes=[],
        alignment_message=None,
        walls=[enclosure],
    )
    if number == 1:
        floor = _entrance(floor)
        floor.stairs = [
            _stair("accepted", STAIR_ROWS[0]),
            _stair("unaccepted", STAIR_ROWS[1], accepted=False),
            _stair("assumed", STAIR_ROWS[2], source="skill_assumption"),
            _stair("missing", STAIR_ROWS[3], thickness=None),
        ]
    axes = FloorAxes({"1": 0, "2": 15000}, {"А": 0, "Б": 13000}, None)
    return BuiltFloor(floor, (0, 0, number - 1, 1), axes)


def _building(*numbers: int) -> CadBuilding3dRead:
    stack = build_stack([_sheet(number) for number in numbers])
    return CadBuilding3dRead(
        units="mm",
        floors=stack.floors,
        groups=stack.groups,
        warnings=[],
        lift_shafts=build_lift_shafts(stack.floors),
    )


def _approvals(
    building: CadBuilding3dRead,
) -> dict[cad_model_ifc.SheetKey, cad_model_ifc.ViewApproval]:
    return {
        cad_model_ifc.sheet_key(f): cad_model_ifc.ViewApproval(UUID(int=100 + f.page_index))
        for f in building.floors
    }


def _plan(building: CadBuilding3dRead, *, draft: bool = False) -> cad_model_ifc.ModelPlan:
    return cad_model_ifc.plan_model(
        building,
        _approvals(building),
        include_ar_elements=True,
        include_assumptions_draft=draft,
        draft_thickness_mm=150,
    )


def _export(plan: cad_model_ifc.ModelPlan, view: str = RV) -> bytes:
    stream = BytesIO()
    report = model_ifc(
        plan.buildings,
        stream,
        project_id=PROJECT,
        project_name=NAME,
        moment=MOMENT,
        view_definition=view,
    )
    assert not report.skipped and not report.unmapped_kinds
    return stream.getvalue()


def _validated(path: Path, data: bytes) -> ifcopenshell.file:
    pytest.importorskip("ifcopenshell")
    import ifcopenshell.validate

    path.write_bytes(data)
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(str(path), logger, express_rules=True)
    assert not logger.statements
    return ifcopenshell.open(str(path))


def _moscow_inventory(
    path: Path, monkeypatch: pytest.MonkeyPatch, *, assumptions: int
) -> dict[str, int]:
    # При запуске из apps/api каталог tools находится за пределами пути импорта.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    from tools.ifc_bridge import verify_worker
    from tools.ifc_core.moscow_profile import INVENTORY_TYPES, check_moscow_ifc

    profile = check_moscow_ifc(path)
    assert profile.disallowed_entities == () and profile.schema_issues == ()
    assert profile.schema_validated and profile.reference_view_ok and profile.content_verified
    counts = dict(profile.entity_counts)
    inventory = {
        name: sum(counts.get(kind, 0) for kind in kinds) for name, kinds in INVENTORY_TYPES
    }
    report = verify_worker._verify(path, profile.ifc_sha256, None)
    assert report.moscow_content_verified and report.assumption_count == assumptions
    assert dict(report.model_inventory) == {k: v for k, v in inventory.items() if v}
    return inventory


def _props(
    product: ifcopenshell.entity_instance, name: str = "Quantor_Source"
) -> dict[str, ifcopenshell.entity_instance]:
    (pset,) = [
        rel.RelatingPropertyDefinition
        for rel in product.IsDefinedBy
        if rel.RelatingPropertyDefinition.Name == name
    ]
    return {prop.Name: prop.NominalValue for prop in pset.HasProperties}


@pytest.fixture(scope="module")
def accepted(tmp_path_factory: pytest.TempPathFactory) -> ifcopenshell.file:
    path = tmp_path_factory.mktemp("track_c") / "accepted.ifc"
    return _validated(path, _export(_plan(_building(1, 2, 3))))


def test_plan_reports_omissions_and_preserves_enclosures() -> None:
    building = _building(1, 2, 3)
    lintels = building.floors[0].lintels
    assert len(lintels) == 7
    assert [item.host_id for item in lintels if item.host_is_monolith] == ["mono"]
    plan = _plan(building)
    assert plan.floors_total == plan.floors_exported == 3
    assert not plan.is_draft and not plan.complete
    assert {item.reason: item.count for item in plan.skipped} == {
        cad_model_ifc.REASON_PARTITION_UNRESOLVED: 1,
        "opening_host_split": 5,
        "lintel_in_host_body": 4,
        "stair_not_accepted": 1,
        "stair_skill_assumption": 1,
        "thickness_missing:lower": 1,
    }
    (shaft,) = building.lift_shafts
    assert shaft.storey_keys == ["kA:z3000", "kA:z6000", "kA:z9000"]
    assert shaft.zone_shell == _rect(4200, 2200, 6200, 4200)
    assert shaft.continuous and not shaft.missing_slab_openings
    assert shaft.z_bottom_mm is None and shaft.z_top_mm == 12000
    assert shaft.height_assumed and not building.floors[1].floor_height_known
    assert len(shaft.lift_door_ids) == 1 and len(shaft.enclosing_wall_ids) == 3

    # Выделение пустоты не меняет ни одного тела стены или плиты на любом этаже.
    baseline = _plan(building.model_copy(update={"lift_shafts": []}))
    storeys = plan.buildings[0].storeys
    for current, original in zip(storeys, baseline.buildings[0].storeys, strict=True):
        assert tuple(s for s in current.solids if s.kind != "lift_shaft") == original.solids
    (space,) = [s for s in storeys[0].solids if s.kind == "lift_shaft"]
    assert space.z_bottom == 3000 and space.material is None and not space.report_shape_volume


def test_materials_and_partition_sources(accepted: ifcopenshell.file) -> None:
    assert sorted(m.Name for m in accepted.by_type("IfcMaterial")) == ["aac_block", "brick_solid"]
    assert not accepted.by_type("IfcMaterialLayerSet")
    assert not accepted.by_type("IfcMaterialLayerSetUsage")
    materials: dict[str, tuple[str, int]] = {}
    for link in accepted.by_type("IfcRelAssociatesMaterial"):
        assert link.RelatingMaterial.is_a("IfcMaterial")
        for product in link.RelatedObjects:
            assert product.is_a("IfcWall") and product.ObjectType == "masonry"
            key = product.Tag.rsplit("-", 1)[1]
            nominal = _props(product)["ThicknessNominalMm"]
            assert nominal.is_a() == "IfcInteger" and key not in materials
            materials[key] = (link.RelatingMaterial.Name, nominal.wrappedValue)
    assert materials == {
        "brick": ("brick_solid", 250),
        "block": ("aac_block", 200),
        "gap": ("brick_solid", 250),
    }
    partitions: Counter[tuple[str, str]] = Counter()
    for wall in accepted.by_type("IfcWall"):
        assert not wall.Tag.endswith("-pending")
        if wall.PredefinedType == "PARTITIONING":
            props = _props(wall)
            assert props["HeightResolutionSource"].wrappedValue == "rule_derived"
            partitions[wall.Tag.rsplit("-", 1)[1], props["HeightBasis"].wrappedValue] += 1
    assert partitions == {
        ("bath", "bathroom_wall"): 1,
        ("flat", "apartment_partition"): 1,
        ("shaft", "shaft_enclosure"): 3,
    }


def test_openings_and_lintels_at_overlap_limits(accepted: ifcopenshell.file) -> None:
    cuts = accepted.by_type("IfcOpeningElement")
    doors = accepted.by_type("IfcDoor")
    voids = accepted.by_type("IfcRelVoidsElement")
    fills = accepted.by_type("IfcRelFillsElement")
    assert len(cuts) == len(doors) == len(voids) == len(fills) == 2
    hosts = {v.RelatedOpeningElement: v.RelatingBuildingElement for v in voids}
    leaves = {f.RelatingOpeningElement: f.RelatedBuildingElement for f in fills}
    assert set(hosts) == set(leaves) == set(cuts)
    assert set(leaves.values()) == set(doors)
    assert {c.Tag.rsplit("-", 1)[1] for c in cuts} == {"brick", "shaft"}
    for cut in cuts:
        sheet, key = cut.Tag.split("-opening-d-")
        assert hosts[cut].is_a("IfcWall") and hosts[cut].Tag == f"{sheet}-{key}"
        assert leaves[cut].Tag == f"{sheet}-door-d-{key}"
        assert leaves[cut].ObjectType == ("LIFT_DOOR" if key == "shaft" else "door")

    # У монолита при нулевом нахлёсте и у перегородки при 50/1000 перемычки нет.
    beams = accepted.by_type("IfcBeam")
    assert {b.Tag.split("-lintel-")[1] for b in beams} == {"d-gap", "d-bath"}
    for beam in beams:
        assert beam.PredefinedType == "LINTEL"
        assert beam.ObjectPlacement.RelativePlacement.Location.Coordinates[2] == 2100
        assert beam.Representation.Representations[0].Items[0].Depth == 700


def test_only_the_shaft_with_a_lift_door_becomes_a_space(accepted: ifcopenshell.file) -> None:
    (space,) = accepted.by_type("IfcSpace")
    assert space.PredefinedType == "INTERNAL" and space.ObjectType == "LIFT_SHAFT"
    assert space.Decomposes[0].RelatingObject.Elevation == 3000
    assert not space.HasAssociations and not accepted.by_type("IfcQuantityVolume")
    props = _props(space)
    assert props["Continuous"].wrappedValue is True
    assert props["PitElevationKnown"].wrappedValue is False
    assert json.loads(props["MissingSlabOpenings"].wrappedValue) == []
    flag = "Высота этажа принята условно"
    assert flag not in props and _props(space, "Quantor_Model")[flag].wrappedValue is True


def test_unloaded_storey_breaks_shaft_continuity(tmp_path: Path) -> None:
    building = _building(1, 3)
    (shaft,) = building.lift_shafts
    assert not shaft.continuous and shaft.missing_slab_openings == ["kA:gap:z3000..z9000"]
    assert shaft.z_bottom_mm is None and not shaft.height_assumed
    model = _validated(tmp_path / "gap.ifc", _export(_plan(building)))
    (space,) = model.by_type("IfcSpace")
    props = _props(space)
    assert props["Continuous"].wrappedValue is False
    assert json.loads(props["MissingSlabOpenings"].wrappedValue) == shaft.missing_slab_openings


def test_blind_slab_holes_do_not_create_lift_shafts() -> None:
    building = _building(2, 3)
    assert all(f.slab_holes and not f.doors for f in building.floors)
    assert not building.lift_shafts
    plan = _plan(building)
    assert plan.complete and plan.floors_exported == 2
    assert b"IFCSPACE(" not in _export(plan)


def test_accepted_stair_owns_closed_flights_and_landing(accepted: ifcopenshell.file) -> None:
    (stair,) = accepted.by_type("IfcStair")
    assert stair.Tag == "accepted"
    flights = accepted.by_type("IfcStairFlight")
    assert {f.Tag for f in flights} == {"accepted/lower", "accepted/upper"}
    for flight in flights:
        (shape,) = flight.Representation.Representations
        (mesh,) = shape.Items
        assert mesh.is_a("IfcPolygonalFaceSet") and mesh.Closed is True
    (landing,) = [s for s in accepted.by_type("IfcSlab") if s.PredefinedType == "LANDING"]
    assert landing.Tag == "accepted/landing"
    (parts,) = stair.IsDecomposedBy
    assert parts.is_a("IfcRelAggregates") and set(parts.RelatedObjects) == {*flights, landing}
    assert all(p.Name != "Quantor_Assumption" for p in accepted.by_type("IfcPropertySet"))


def test_stair_assumptions_require_separate_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    building = _building(1, 2, 3)
    before = _export(_plan(building))
    draft = _plan(building, draft=True)
    assert draft.is_draft and not draft.complete
    with pytest.raises(ValueError, match="allow_assumptions=True"):
        _export(draft)
    stream = BytesIO()
    report = cad_model_ifc.write_assumptions_draft(
        draft, stream, project_id=PROJECT, project_name=NAME, moment=MOMENT
    )
    assert not report.skipped and not report.unmapped_kinds
    path = tmp_path / "draft.ifc"
    model = _validated(path, stream.getvalue())
    inventory = _moscow_inventory(path, monkeypatch, assumptions=10)
    assert inventory["IfcStair"] == 4 and inventory["IfcStairFlight"] == 8
    stairs = {stair.Tag for stair in model.by_type("IfcStair")}
    assert stairs == {"accepted", "unaccepted", "assumed", "missing"}
    marked = {
        obj.Tag: _props(obj, "Quantor_Assumption")
        for rel in model.by_type("IfcRelDefinesByProperties")
        if rel.RelatingPropertyDefinition.Name == "Quantor_Assumption"
        for obj in rel.RelatedObjects
    }
    assert set(marked) == {
        key + suffix
        for key in ("unaccepted", "assumed")
        for suffix in ("", "/lower", "/upper", "/landing")
    } | {"missing", "missing/lower"}
    for key, props in marked.items():
        assert set(props) == set(cad_stairs_ifc.ASSUMPTION_KEYS)
        assert props["SkillId"].wrappedValue == "cad_stairs_ifc"
        assert props["PackageSha256"].wrappedValue == PACKAGE
        assert props["QuestionForEngineer"].wrappedValue.strip()
        if key == "missing/lower":
            assert props["RuleId"].wrappedValue == "stair.draft_thickness.v1"
            assert "150 мм" in props["QuestionForEngineer"].wrappedValue
        else:
            assert props["RuleId"].wrappedValue == "stair.geometry_unconfirmed.v1"
    assert _export(_plan(building)) == before
    assert b"Quantor_Assumption" not in before


def test_moscow_profile_inventory_and_global_ids(
    accepted: ifcopenshell.file, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "repeat.ifc"
    repeated = _validated(path, _export(_plan(_building(1, 2, 3))))
    roots = accepted.by_type("IfcRoot")
    assert len({r.GlobalId for r in roots}) == len(roots)
    assert [(r.is_a(), r.Name, r.GlobalId) for r in roots] == [
        (r.is_a(), r.Name, r.GlobalId) for r in repeated.by_type("IfcRoot")
    ]
    assert _moscow_inventory(path, monkeypatch, assumptions=0) == {
        "IfcBuildingStorey": 3,
        "IfcSlab": 4,
        "IfcWall": 9,
        "IfcColumn": 0,
        "IfcBeam": 2,
        "IfcOpeningElement": 2,
        "IfcGrid": 0,
        "IfcDoor": 2,
        "IfcWindow": 0,
        "IfcStair": 1,
        "IfcStairFlight": 2,
        "IfcSpace": 1,
        "IfcCurtainWall": 0,
        "IfcCovering": 0,
        "IfcMember": 0,
        "IfcPlate": 0,
        "IfcRailing": 0,
        "IfcShadingDevice": 0,
    }


@pytest.mark.parametrize("view", ["CoordinationView", RV])
def test_disabled_ar_preserves_legacy_bytes(view: str) -> None:
    building = _building(1, 2, 3)
    approvals = _approvals(building)
    disabled = cad_model_ifc.plan_model(
        building, approvals, include_ar_elements=False, include_assumptions_draft=False
    )
    # Старый формат содержит только плиты и геометрию стен без сведений АР.
    legacy = building.model_copy(deep=True)
    legacy.lift_shafts.clear()
    for floor in legacy.floors:
        floor.doors.clear()
        floor.lintels.clear()
        floor.stairs.clear()
        floor.slab_holes.clear()
        floor.walls = [
            CadBuilding3dWallRead(id=w.id, kind=w.kind, shell=w.shell, holes=w.holes)
            for w in floor.walls or ()
            if not w.height_pending
        ]
    expected = _export(cad_model_ifc.plan_model(legacy, approvals), view)
    assert _export(disabled, view) == expected
    assert _export(cad_model_ifc.plan_model(building, approvals), view) == expected
