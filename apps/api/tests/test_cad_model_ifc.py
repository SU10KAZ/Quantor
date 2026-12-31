"""«Здание» в тела IFC (ADR-0071): отбор одобренного, высоты и причины пропуска."""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime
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
from tests.test_cad_floor3d import BASE, NO_LEVELS, raw_document
from tests.test_model_ifc import REFERENCE_VIEW, _write

RING = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
JOB = uuid.UUID(int=1)
APPROVAL = uuid.UUID(int=99)
APPROVED = cad_model_ifc.ViewApproval(APPROVAL)


def _wall(wall_id: str, **changes: Any) -> dict[str, Any]:
    return {"id": wall_id, "kind": "monolith_wall", "shell": RING, **changes}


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
    raw = raw_document(slab_status="observed")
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
        assert b"IFCMATERIAL('brick_solid',$,$)" in data
        assert b"IFCRELASSOCIATESMATERIAL(" in data
        assert report.elements["masonry"] == 1
        assert wall.height_basis == "partition_unresolved" and wall.height_pending
    else:
        review.assert_not_called()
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
