"""«Здание» в тела IFC (ADR-0071): отбор одобренного, высоты и причины пропуска."""

from __future__ import annotations

import io
import json
import uuid
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dRead
from app.contracts.cad_constructions import CadConstructionProps
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_overviews as overviews
from app.services import cad_constructions, cad_model_ifc, cad_model_ifc_job, cad_partitions
from app.services.cad_building3d import NO_AXES, BuiltFloor
from app.services.cad_plan_parts import Footprint, PlanSheet
from app.services.model_ifc import model_ifc
from app.storage.keys import model_ifc_key
from tests import test_cad_building3d_cache as building_cache
from tests.conftest import FakeObjectStorage, clean_settings
from tests.test_cad_floor3d import BASE, LINTEL, NO_LEVELS, raw_document
from tests.test_model_ifc import REFERENCE_VIEW, _write

RING = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
JOB = uuid.UUID(int=1)
APPROVAL = uuid.UUID(int=99)
APPROVED = cad_model_ifc.ViewApproval(APPROVAL)


def _wall(
    wall_id: str, contour: list[list[int]] | None = None, **changes: object
) -> dict[str, object]:
    return {
        "id": wall_id,
        "kind": "monolith_wall",
        "shell": RING if contour is None else contour,
        **changes,
    }


def _floor(page: int = 0, **changes: Any) -> dict[str, Any]:
    return {
        "job_id": JOB,
        "revision_id": uuid.UUID(int=2),
        "document_id": uuid.UUID(int=3),
        "page_index": page,
        "view": 1,
        "label": f"План {page + 1} этажа",
        "elevation_known": True,
        "base_z_mm": 3000 * page,
        "floor_height_mm": 3000,
        "floor_height_known": True,
        "slab_thickness_mm": 200,
        "slab_thickness_known": True,
        "outline": RING,
        "outline_source": "slab",
        "bbox": None,
        "corps": "1",
        "section": None,
        "group_key": "k1",
        "group_label": "Корпус 1",
        "offset_mm": (0.0, 0.0),
        "alignment": "axes",
        "alignment_axes": [],
        "alignment_message": None,
        "walls": [_wall("w1")],
        **changes,
    }


def _group(key: str = "k1", **changes: Any) -> dict[str, Any]:
    return {
        "key": key,
        "label": "Корпус 1",
        "floor_count": 2,
        "aligned_count": 2,
        "placement": "reference",
        "site_offset_mm": (0.0, 0.0),
        "placement_axes": [],
        "placement_anchor": None,
        "placement_message": None,
        **changes,
    }


def _plan(
    *floors: dict[str, Any],
    groups: list[dict[str, Any]] | None = None,
    approval: cad_model_ifc.ViewApproval | None = APPROVED,
    include_ar_elements: bool = False,
    **changes: Any,
) -> cad_model_ifc.ModelPlan:
    building = CadBuilding3dRead.model_validate(
        {
            "units": "mm",
            "floors": list(floors),
            "groups": groups or [_group()],
            "warnings": [],
            **changes,
        }
    )
    approvals = {cad_model_ifc.sheet_key(f): approval for f in building.floors if approval}
    return cad_model_ifc.plan_model(building, approvals, include_ar_elements=include_ar_elements)


def _reasons(plan: cad_model_ifc.ModelPlan) -> list[str]:
    return [item.reason for item in plan.skipped]


def test_heights_match_the_building_viewer() -> None:
    plan = _plan(_floor(1, walls=[_wall("w1"), _wall("w2", top_mm=4500)]))
    (storey,) = plan.buildings[0].storeys
    slab, by_floor, by_mark = storey.solids
    assert (slab.z_bottom, slab.z_top) == (2800, 3000)
    assert (by_floor.z_bottom, by_floor.z_top) == (3000, 5800)
    assert (by_mark.z_bottom, by_mark.z_top) == (3000, 4500)
    assert by_floor.props["Верх принят по высоте этажа"] is True
    assert by_mark.props["Верх принят по высоте этажа"] is False
    assert slab.props["Одобрение вида"] == str(APPROVAL)


def test_view_without_approval_is_not_exported() -> None:
    plan = _plan(_floor(), approval=None)
    assert plan.buildings == ()
    assert plan.floors_exported == 0
    assert _reasons(plan) == [cad_model_ifc.REASON_NOT_APPROVED]


def test_unknown_place_is_not_exported() -> None:
    plan = _plan(
        _floor(0, elevation_known=False),
        _floor(1, alignment="none"),
        _floor(2, group_key="k2"),
        groups=[_group(), _group("k2", placement="none")],
    )
    assert plan.buildings == ()
    assert _reasons(plan) == [
        cad_model_ifc.REASON_NO_ELEVATION,
        cad_model_ifc.REASON_NOT_ALIGNED,
        cad_model_ifc.REASON_NOT_PLACED,
    ]


def test_single_floor_needs_no_alignment() -> None:
    plan = _plan(_floor(alignment="none"), groups=[_group(floor_count=1, placement="none")])
    assert plan.floors_exported == 1


def test_pending_height_and_bbox_slab_are_reported() -> None:
    plan = _plan(
        _floor(outline_source="bbox", walls=[_wall("w1"), _wall("w2", height_pending=True)])
    )
    (storey,) = plan.buildings[0].storeys
    assert [solid.kind for solid in storey.solids] == ["monolith_wall"]
    assert _reasons(plan) == [cad_model_ifc.REASON_SLAB_BBOX, cad_model_ifc.REASON_HEIGHT_PENDING]


def test_ar_skips_unresolved_partition_even_with_stale_top() -> None:
    plan = _plan(
        _floor(
            walls=[
                _wall("w1", kind="masonry", height_basis="partition_unresolved", top_mm=2800),
                _wall("w2", height_basis="partition_unresolved", height_pending=True),
                _wall("w3", height_pending=True),
            ]
        ),
        include_ar_elements=True,
    )
    assert _names(plan) == ["slab"]
    assert [(s.reason, s.count) for s in plan.skipped] == [
        (cad_model_ifc.REASON_PARTITION_UNRESOLVED, 2),
        (cad_model_ifc.REASON_HEIGHT_PENDING, 1),
    ]


async def test_disabled_cad_stops_export_after_one_flag_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = Project(id=uuid.uuid4(), workspace_id=uuid.uuid4(), name="Корпус 1")
    job = Job(workspace_id=project.workspace_id, project_id=project.id)
    monkeypatch.setattr(
        cad_model_ifc_job.projects_service, "get_project", AsyncMock(return_value=project)
    )
    flags = AsyncMock(return_value={"cad.export": False})
    monkeypatch.setattr(cad_model_ifc_job.feature_flags, "as_mapping", flags)
    build = AsyncMock()
    monkeypatch.setattr(assembly, "build_building3d", build)
    session = AsyncMock(spec=AsyncSession)
    settings = clean_settings()
    with pytest.raises(DomainError) as error:
        await cad_model_ifc_job._export(session, job, FakeObjectStorage(), settings)
    assert error.value.code == ErrorCode.CAD_MODEL_IFC_FAILED
    flags.assert_awaited_once_with(
        session,
        settings,
        cad_model_ifc_job.feature_flags.EvaluationContext(workspace_id=project.workspace_id),
    )
    build.assert_not_awaited()


@pytest.mark.parametrize("ar", [False, True])
async def test_reference_view_job_from_walls_to_stored_ifc(
    monkeypatch: pytest.MonkeyPatch, ar: bool
) -> None:
    project = Project(id=uuid.uuid4(), workspace_id=uuid.uuid4(), name="Корпус 1")
    job = Job(
        id=uuid.uuid4(),
        workspace_id=project.workspace_id,
        project_id=project.id,
        attempt=1,
        payload={"view_definition": cad_model_ifc_job.VIEW_REFERENCE_12},
    )
    settings = clean_settings(
        feature_flags="cad.export=true,cad.ifc_export=true,cad.ifc_reference_view=true,"
        f"cad.ifc_ar_elements={str(ar).lower()}"
    )
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    storage = FakeObjectStorage()
    key = f"walls/{job.id}.json"
    raw = raw_document(
        slab_status="observed", door_height_status="observed", floor_elevation_basis="clean_floor"
    )
    raw["openings"][0].update(lintel=LINTEL, direction=[1, 0])
    raw["constructions"][0]["material_hint"] = {
        "source": "legend",
        "status": "matched",
        "value": "brick_solid",
    }
    raw["constructions"][1].update(
        kind="masonry", thickness_nominal_mm=120, thickness_measured_mm=120
    )
    await storage.put_bytes(key, json.dumps(raw).encode(), content_type="application/json")
    building_cache._serve(monkeypatch, [replace(building_cache._sheet(), walls_key=key)])
    monkeypatch.setattr(assembly, "get_settings", lambda: settings)
    monkeypatch.setattr(assembly.feature_flags, "_load_overrides", AsyncMock(return_value={}))
    monkeypatch.setattr(
        cad_model_ifc_job.projects_service, "get_project", AsyncMock(return_value=project)
    )
    approvals = AsyncMock(return_value={(JOB, 0, 1): APPROVED})
    monkeypatch.setattr(cad_model_ifc_job, "load_approvals", approvals)
    monkeypatch.setattr(
        cad_model_ifc_job.cad_project_context,
        "live_coordination_and_frames",
        AsyncMock(return_value=(None, {})),
    )
    review = Mock(wraps=cad_constructions.review_openings)
    monkeypatch.setattr(cad_constructions, "review_openings", review)

    report = await cad_model_ifc_job._export(session, job, storage, settings)
    data = storage.objects[model_ifc_key(project.id, job.id, job.attempt)]
    assert b"ViewDefinition [ReferenceView_V1.2]" in data
    building = approvals.await_args.args[1]
    wall = building.floors[0].walls[1]
    if ar:
        assert report.elements["door"] == report.elements["opening"] == 1
        assert "lintel" not in report.elements and b"IFCBEAM(" not in data
        assert "lintel_in_host_body" in {item.reason for item in report.skipped}
        assert b"IFCMATERIAL('brick_solid',$,$)" in data
        assert b"IFCRELASSOCIATESMATERIAL(" in data
        assert report.elements["masonry"] == 1
        assert wall.height_basis == "partition_unresolved" and wall.height_pending
    else:
        review.assert_not_called()
        assert building.floors[0].doors == building.floors[0].lintels == []
        assert b"IFCDOOR(" not in data and b"IFCOPENINGELEMENT(" not in data
        assert wall.height_basis is None and not wall.height_pending
        assert report.elements["masonry"] == 2
        assert data.count(b"IFCWALL(") == 2 and b"IFCMATERIAL(" not in data
        assert data.count(b",2800.0);") == 2


@pytest.mark.parametrize("view", ["ReferenceView_V1.2", "CoordinationView"])
def test_ar_metadata_does_not_change_legacy_bytes(view: str) -> None:
    def write(plan: cad_model_ifc.ModelPlan) -> bytes:
        stream = io.BytesIO()
        model_ifc(
            plan.buildings,
            stream,
            project_id=JOB,
            project_name="Корпус 1",
            moment=datetime(2026, 12, 31, tzinfo=UTC),
            view_definition=view,
        )
        return stream.getvalue()

    wall = _wall("w1", kind="masonry")
    baseline = write(_plan(_floor(walls=[wall])))
    wall.update(
        height_basis="shaft_enclosure",
        thickness_nominal_mm=100,
        material="aerated_concrete",
        resolution_source="rule_derived",
    )
    floor = _floor(walls=[wall])
    assert write(_plan(floor, include_ar_elements=False)) == baseline
    plan = _plan(floor, include_ar_elements=True)
    solid = plan.buildings[0].storeys[0].solids[-1]
    assert (solid.height_basis, solid.thickness_nominal_mm) == ("shaft_enclosure", 100)
    assert (solid.material, solid.resolution_source) == ("aerated_concrete", "rule_derived")
    if view == "ReferenceView_V1.2":
        data = write(plan)
        assert b"IFCMATERIAL('aerated_concrete',$,$)" in data
        assert b"IFCRELASSOCIATESMATERIAL(" in data and b"IFCMATERIALLAYER" not in data
    else:
        assert write(plan) == baseline


@pytest.mark.parametrize("basis", ["shaft_enclosure", "bathroom_wall", "apartment_partition"])
def test_ar_geometric_basis_limits_manual_height_source(
    monkeypatch: pytest.MonkeyPatch, basis: str
) -> None:
    monkeypatch.setattr(
        cad_constructions, "classify_partitions", Mock(return_value={"aaaaaaaaaaaa": basis})
    )
    levels = NO_LEVELS.model_copy(update={"floor_height_mm": 3000, "slab_thickness_mm": 200})
    height = cad_constructions.PartitionHeight(188, "manual", JOB)
    inputs = assembly._ArInputs({}, (), None, (cad_partitions.ScopedHeight(None, None, height),))
    sheet = replace(building_cache._sheet(overrides=levels), wall_inputs=inputs)
    floor = assembly._ar_sheet_floor(sheet, raw_document(), None, None).floor
    assert floor is not None and floor.walls
    wall = floor.walls[0]
    assert (wall.height_basis, wall.resolution_source) == (basis, "rule_derived")
    # Защита выгрузки при поступлении старой модели с источником числового значения.
    stale = wall.model_copy(update={"resolution_source": "auto_parsed"})
    plan = _plan(_floor(base_z_mm=BASE, walls=[stale]), include_ar_elements=True)
    data = _write(plan.buildings, view_definition=REFERENCE_VIEW).data
    assert b"'HeightResolutionSource',$,IFCTEXT('rule_derived')" in data


@pytest.mark.parametrize("manual_levels", [False, True])
def test_ar_parapet_uses_own_mark_even_with_assumed_slab(manual_levels: bool) -> None:
    raw = raw_document(slab_status="default")
    raw["levels"] = {
        "status": "ok",
        "construction_tops": [{"id": "aaaaaaaaaaaa", "top_mm": BASE + 1200}],
    }
    levels = NO_LEVELS
    if manual_levels:
        levels = levels.model_copy(update={"floor_height_mm": 3000, "slab_thickness_mm": 200})
    inputs = assembly._ArInputs({}, (), None, ())
    sheet = replace(building_cache._sheet(overrides=levels), wall_inputs=inputs)
    floor = assembly._ar_sheet_floor(sheet, raw, None, None).floor
    assert floor is not None and floor.walls
    parapet, other = floor.walls
    assert other.resolution_source == ("confirmed" if manual_levels else "skill_assumption")
    assert (parapet.top_mm, parapet.resolution_source) == (BASE + 1200, "auto_parsed")
    plan = _plan(_floor(base_z_mm=BASE, walls=[parapet]), include_ar_elements=True)
    result = _write(plan.buildings, view_definition=REFERENCE_VIEW)
    assert result.report.written["masonry"] == 1 and not result.report.skipped
    assert b"'HeightResolutionSource',$,IFCTEXT('auto_parsed')" in result.data


@pytest.mark.parametrize("elevation", [None, 0, 3000])
def test_assembled_wall_and_opening_level_survive_placement(elevation: int | None) -> None:
    raw = raw_document(
        slab_status="default",
        floor_elevation_mm=elevation,
        slab_top_elevation_mm=None if elevation is None else elevation - 80,
        floor_finish_mm=80,
    )
    raw["constructions"][0].update(
        thickness_nominal_mm=120,
        material_hint={"source": "legend", "status": "matched", "value": "brick_solid"},
    )
    sheet = b3d.SheetRef(
        job_id=JOB,
        revision_id=uuid.UUID(int=2),
        document_id=uuid.UUID(int=3),
        page_index=0,
        view=1,
        label="План",
        order=(0.0, 0.0, 0, 1),
        overrides=NO_LEVELS,
        walls_key="walls.json",
        wall_inputs=assembly._ArInputs({}, (), None, ()),
    )
    floor = assembly._ar_sheet_floor(sheet, raw, None, None).floor
    assert floor is not None and floor.opening_floor_z_mm == elevation
    assert floor.walls and floor.walls[0].height_pending and floor.walls[0].top_mm is None
    assert floor.walls[0].height_basis == "partition_unresolved"
    assert (floor.walls[0].material, floor.walls[0].material_source) == ("brick_solid", "document")
    assert floor.walls[1].resolution_source == "skill_assumption"
    props = CadConstructionProps(height_override_mm=2500, material="ceramic_block")
    inputs = assembly._ArInputs({"aaaaaaaaaaaa": (props, False)}, (), None, ())
    manual = assembly._ar_sheet_floor(replace(sheet, wall_inputs=inputs), raw, None, None).floor
    assert manual is not None
    placed = assembly._placed_walls(manual, b3d._shifted(manual, 100, 200))
    lifted = assembly._lifted(placed, 3100)
    assert lifted.opening_floor_z_mm == (None if elevation is None else elevation + 3100)
    assert lifted.walls
    wall = lifted.walls[0]
    assert wall.shell[0] == [100, 200] and wall.top_mm == lifted.base_z_mm + 2500
    assert (wall.height_basis, wall.resolution_source) == ("manual", "confirmed")
    assert (wall.material, wall.material_source, wall.thickness_nominal_mm) == (
        "ceramic_block",
        "manual",
        120,
    )


def test_level_zones_replace_outline_and_keep_holes() -> None:
    hole = [[1000, 1000], [2000, 1000], [2000, 2000]]
    zone = {
        "shell": RING,
        "holes": [hole],
        "top_mm": 450,
        "mark_mm": None,
        "max_mm": None,
        "source": "marks",
    }
    plan = _plan(_floor(levels=[zone], walls=[]))
    (slab,) = plan.buildings[0].storeys[0].solids
    assert (slab.z_bottom, slab.z_top) == (250, 450)
    assert len(slab.holes) == 1
    assert cad_model_ifc.NOTE_SLAB_HOLES not in plan.notes


def test_open_remark_after_approval_keeps_the_view_out() -> None:
    plan = _plan(_floor(), approval=cad_model_ifc.ViewApproval(APPROVAL, open_remarks=True))
    assert plan.buildings == ()
    assert _reasons(plan) == [cad_model_ifc.REASON_REMARKS]


def test_walls_newer_than_approval_are_marked() -> None:
    plan = _plan(_floor(), approval=cad_model_ifc.ViewApproval(APPROVAL, walls_newer=True))
    (storey,) = plan.buildings[0].storeys
    assert all(s.props["Конструкции пересчитаны после одобрения"] is True for s in storey.solids)
    assert any("пересчитаны после одобрения" in note for note in plan.notes)


def test_wall_around_a_shaft_keeps_its_hole() -> None:
    hole = [[200, 200], [5800, 200], [5800, 3800], [200, 3800]]
    plan = _plan(_floor(walls=[_wall("w1", holes=[hole])]))
    wall = plan.buildings[0].storeys[0].solids[-1]
    assert wall.holes == [[(200, 200), (5800, 200), (5800, 3800), (200, 3800)]]


def _reduced(
    excluded: set[str], slab_left: dict[str, float], **changes: Any
) -> cad_model_ifc.ModelPlan:
    """Общий план, урезанный настоящим `reduced`: части 1 и 2 плиты и две стены."""
    square = ((0, 0), (6000, 0), (6000, 4000), (0, 4000))
    small = ((9000, 0), (10000, 0), (10000, 1000), (9000, 1000))
    floor = CadBuilding3dFloorRead.model_validate(
        _floor(outline_parts=[small], walls=[_wall("w1"), _wall("w2")], **changes)
    )
    plan = PlanSheet(
        document_id=uuid.UUID(int=3),
        part=False,
        floors=frozenset({1}),
        forced=False,
        footprints=(
            Footprint("slab", "slab", (square,)),
            Footprint("slab-2", "slab", (small,)),
            Footprint("w1", "wall", (square,)),
            Footprint("w2", "wall", (square,)),
        ),
    )
    item = overviews.reduced(
        BuiltFloor(floor, (0.0, 0.0, 0, 0), NO_AXES, plan=plan), frozenset(excluded)
    )
    sheet = {
        "job_id": JOB,
        "revision_id": uuid.UUID(int=2),
        "page_index": 0,
        "view": 1,
        "label": "Общий план",
        "excluded_ids": sorted(excluded),
        "slab_left": slab_left,
        "message": "",
    }
    return _plan(item.floor.model_dump(), reduced_sheets=[sheet])


def _names(plan: cad_model_ifc.ModelPlan) -> list[str]:
    return [solid.key.rsplit("-v1-", 1)[1] for solid in plan.buildings[0].storeys[0].solids]


def test_rest_of_the_overview_slab_is_exported() -> None:
    plan = _reduced({"slab", "w1"}, {})
    slab, _wall_left = plan.buildings[0].storeys[0].solids
    assert _names(plan) == ["slab", "w2"]
    assert max(x for x, _ in slab.shell) == 10000
    assert _reasons(plan) == []


def test_overview_slab_moved_to_parts_is_not_a_loss() -> None:
    plan = _reduced({"slab", "slab-2", "w1"}, {})
    assert _names(plan) == ["w2"]
    assert _reasons(plan) == []


def test_partly_shared_overview_slab_is_reported() -> None:
    zone = {
        "shell": RING,
        "holes": [],
        "top_mm": 450,
        "mark_mm": None,
        "max_mm": None,
        "source": "marks",
    }
    for plan in (_reduced({"w1"}, {"slab": 0.6}), _reduced({"slab"}, {}, levels=[zone])):
        assert "w2" in _names(plan) and all(name.startswith("w") for name in _names(plan))
        assert _reasons(plan) == [cad_model_ifc.REASON_SLAB_SHARED]


def test_partial_plans_of_one_level_share_a_storey() -> None:
    plan = _plan(_floor(0), _floor(1, base_z_mm=0))
    (storey,) = plan.buildings[0].storeys
    assert len(storey.solids) == 4
    assert len({solid.key for solid in storey.solids}) == 4


def _door_floor(**changes: Any) -> dict[str, Any]:
    door = {
        "opening_id": "d1",
        "host_id": "w1",
        "shell": LINTEL,
        "leaf_shell": [[500, 75], [1500, 75], [1500, 125], [500, 125]],
        "z_bottom_mm": 80,
        "z_top_mm": 2180,
        "opening_height_mm": 2100,
        "width_mm": 1000,
        "mark": "Д-1",
        "resolution_source": "confirmed",
        **changes,
    }
    lintel = {
        "opening_id": "d1",
        "host_id": "w1",
        "shell": LINTEL,
        "z_bottom_mm": 2180,
        "z_top_mm": 2800,
    }
    wall = _wall("w1", [[0, 0], [5000, 0], [5000, 200], [0, 200]], kind="masonry")
    return _floor(walls=[wall], doors=[door], lintels=[lintel], opening_floor_z_mm=80)


@pytest.mark.parametrize("view", [REFERENCE_VIEW, "CoordinationView"])
def test_disabled_doors_do_not_change_a_single_byte(view: str) -> None:
    floor = _door_floor()
    baseline = _plan(_floor(walls=floor["walls"]))
    expected = _write(baseline.buildings, view_definition=view)
    disabled = _plan(floor, include_ar_elements=False)
    assert disabled == baseline
    assert _write(disabled.buildings, view_definition=view) == expected
    if view == "CoordinationView":
        enabled = _plan(floor, include_ar_elements=True)
        assert _write(enabled.buildings, view_definition=view) == expected


def _validated_ifc_path(tmp_path: Path, data: bytes) -> Path:
    validator = pytest.importorskip("ifcopenshell.validate")
    path = tmp_path / "model.ifc"
    path.write_bytes(data)
    logger = validator.json_logger()
    validator.validate(str(path), logger, express_rules=True)
    assert not logger.statements
    return path


@pytest.mark.parametrize("kind", ["door", "lift_door"])
def test_door_in_continuous_masonry_reference_round_trip(tmp_path: Path, kind: str) -> None:
    plan = _plan(_door_floor(kind=kind), include_ar_elements=True)
    assert _reasons(plan) == ["lintel_in_host_body"]
    assert cad_model_ifc.NOTE_OPENINGS not in plan.notes
    written = _write(plan.buildings, view_definition=REFERENCE_VIEW)
    assert not written.report.skipped and not written.report.unmapped_kinds
    assert written.report.written == {
        "floor_slab": 1,
        "masonry": 1,
        "opening": 1,
        kind: 1,
    }
    assert b"IFCBEAM(" not in written.data and b".LINTEL." not in written.data
    ifc = pytest.importorskip("ifcopenshell")
    model = ifc.open(str(_validated_ifc_path(tmp_path, written.data)))
    (host,) = model.by_type("IfcWall")
    (cut,) = model.by_type("IfcOpeningElement")
    (door,) = model.by_type("IfcDoor")
    (voids,) = model.by_type("IfcRelVoidsElement")
    (fills,) = model.by_type("IfcRelFillsElement")
    assert not model.by_type("IfcBeam")
    assert door.ObjectType == ("LIFT_DOOR" if kind == "lift_door" else "door")
    assert voids.RelatingBuildingElement == host and voids.RelatedOpeningElement == cut
    assert fills.RelatingOpeningElement == cut and fills.RelatedBuildingElement == door
    (pset,) = [rel.RelatingPropertyDefinition for rel in door.IsDefinedBy]
    assert pset.Name == "Quantor_Source"
    props = {p.Name: p.NominalValue.wrappedValue for p in pset.HasProperties}
    assert props["Mark"] == "Д-1" and props["DoorCategory"] == kind
    assert props["HeightMm"] == 2100 and props["WidthMm"] == 1000
    assert props["SwingDirection"] == "unknown" and "FireRating" not in props
    expected_source = "rule_derived" if kind == "lift_door" else "confirmed"
    assert props["HeightResolutionSource"] == expected_source


def _split_masonry_plan(overlap_mm: int) -> cad_model_ifc.ModelPlan:
    floor = _door_floor()
    end = 500 + overlap_mm
    floor["walls"][0]["shell"] = [[0, 0], [end, 0], [end, 200], [0, 200]]
    right = [[1500, 0], [5000, 0], [5000, 200], [1500, 200]]
    floor["walls"].append(_wall("w2", right, kind="masonry"))
    return _plan(floor, include_ar_elements=True)


@pytest.mark.parametrize("overlap_mm", [0, 1, 49])
def test_split_masonry_has_only_a_lintel_above_the_gap(overlap_mm: int) -> None:
    plan = _split_masonry_plan(overlap_mm)
    assert _reasons(plan) == ["opening_host_split"]
    written = _write(plan.buildings, view_definition=REFERENCE_VIEW)
    assert written.report.written == {"floor_slab": 1, "masonry": 2, "lintel": 1}
    assert written.data.count(b"IFCBEAM(") == written.data.count(b".LINTEL.") == 1
    assert b"IFCOPENINGELEMENT(" not in written.data and b"IFCDOOR(" not in written.data
    assert b"IFCRELVOIDSELEMENT(" not in written.data and b"IFCRELFILLSELEMENT(" not in written.data


def test_split_masonry_lintel_reference_round_trip(tmp_path: Path) -> None:
    ifc = pytest.importorskip("ifcopenshell")
    written = _write(_split_masonry_plan(0).buildings, view_definition=REFERENCE_VIEW)
    model = ifc.open(str(_validated_ifc_path(tmp_path, written.data)))
    (lintel,) = model.by_type("IfcBeam")
    assert lintel.PredefinedType == "LINTEL"


@pytest.mark.parametrize("overlap_mm", [50, 899, 900])
def test_masonry_overlap_thresholds_use_the_opening_area(overlap_mm: int) -> None:
    floor = _door_floor()
    end = 500 + overlap_mm
    floor["walls"][0]["shell"] = [[500, 0], [end, 0], [end, 200], [500, 200]]
    plan = _plan(floor, include_ar_elements=True)
    if overlap_mm < 900:
        assert _reasons(plan) == ["opening_host_split", "lintel_in_host_body"]
        assert _names(plan) == ["slab", "w1"]
    else:
        assert _reasons(plan) == ["lintel_in_host_body"]
        assert _names(plan) == ["slab", "w1", "opening-d1", "door-d1"]


def test_rotated_door_in_continuous_masonry_has_both_ifc_relations() -> None:
    floor = _door_floor()
    # Поворот с cos = 4/5 и sin = 3/5 сохраняет целые координаты.
    for item in (floor["walls"][0], floor["doors"][0], floor["lintels"][0]):
        for key in ("shell", "leaf_shell"):
            if key in item:
                item[key] = [[(4 * x - 3 * y) / 5, (3 * x + 4 * y) / 5] for x, y in item[key]]
    plan = _plan(floor, include_ar_elements=True)
    assert _reasons(plan) == ["lintel_in_host_body"]
    data = _write(plan.buildings, view_definition=REFERENCE_VIEW).data
    assert data.count(b"IFCOPENINGELEMENT(") == data.count(b"IFCRELVOIDSELEMENT(") == 1
    assert data.count(b"IFCDOOR(") == data.count(b"IFCRELFILLSELEMENT(") == 1
    assert b"IFCBEAM(" not in data


@pytest.mark.parametrize("reason", ["marker_row", "without_finish", "height_missing", "no_gap"])
def test_excluded_door_does_not_leave_cut_or_lintel(reason: str) -> None:
    plan = _plan(_door_floor(excluded_reason=reason), include_ar_elements=True)
    assert _reasons(plan) == [reason]
    assert _names(plan) == ["slab", "w1"]


@pytest.mark.parametrize(
    "wall",
    [
        None,
        _wall("w2"),
        _wall("w1", top_mm=80),
        _wall("w1", kind="monolith_pylon"),
        _wall("w1", resolution_source="skill_assumption"),
        _wall("w1", [[0, 0], [500, 0], [500, 200], [0, 200]]),
        _wall("w1", [[0, 0], [0, 0], [500, 200]]),
        _wall(
            "w1",
            [[-100, -100], [1700, -100], [1700, 400], [-100, 400]],
            holes=[[[400, -10], [1600, -10], [1600, 300], [400, 300]]],
        ),
        _wall("w1", [[0, 0], [500, 0], [500, 300], [2000, 300], [2000, 500], [0, 500]]),
    ],
)
def test_no_cut_outside_host_body(wall: dict[str, Any] | None) -> None:
    floor = _door_floor()
    floor["walls"] = [] if wall is None else [wall]
    plan = _plan(floor, include_ar_elements=True)
    assert _reasons(plan) == ["opening_host_split"]
    data = _write(plan.buildings, view_definition=REFERENCE_VIEW).data
    assert b"IFCOPENINGELEMENT(" not in data and b"IFCDOOR(" not in data
    assert b"IFCRELVOIDSELEMENT(" not in data and b"IFCRELFILLSELEMENT(" not in data


def test_no_cut_in_a_wall_reporting_shape_volume() -> None:
    floor = CadBuilding3dFloorRead.model_validate(_door_floor())
    walls, _ = cad_model_ifc._walls(floor, {}, include_ar_elements=True)
    host = replace(walls[0], report_shape_volume=True)
    skipped: Counter[str] = Counter()
    assert not cad_model_ifc._openings(floor, {}, [host], skipped)
    assert skipped == {"opening_host_split": 1}


@pytest.mark.parametrize("monolith", [True, False])
def test_no_duplicate_or_empty_lintel(monolith: bool) -> None:
    floor = _door_floor()
    if monolith:
        floor["walls"][0]["kind"] = "monolith_wall"
    else:
        floor["lintels"][0]["z_top_mm"] = 2180
    plan = _plan(floor, include_ar_elements=True)
    assert "lintel" not in {s.kind for s in plan.buildings[0].storeys[0].solids}
