"""Двери и надпроёмные части в общем виде здания. Только синтетические листы."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad import CadFrameRead
from app.contracts.cad_building3d import CadBuilding3dDoorRead, CadBuilding3dFloorRead
from app.models import CadZone, Job
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_heights as wall_heights
from app.services import cad_building3d_openings as openings
from app.services import cad_constructions as calc
from app.services import cad_floor3d, cad_lift_openings, cad_model_ifc, cad_partitions
from app.storage.base import StorageUnavailableError
from tests.conftest import FakeObjectStorage, clean_settings
from tests.test_cad_apartment_partitions import HEIGHT, LEFT_LIVING, RIGHT_BATH, RIGHT_LIVING, thin
from tests.test_cad_building3d_cache import _serve, _sheet
from tests.test_cad_floor3d import BASE, LINTEL, NO_LEVELS, raw_document
from tests.test_cad_model_ifc import _group, _plan, _reasons

HOST = "aaaaaaaaaaaa"
LEAF = [[500, 80], [1500, 80], [1500, 120], [500, 120]]
HALL = calc.PartitionZone(
    "room_mop", None, [[0, 200], [5000, 200], [5000, 2000], [0, 2000]], "lift_hall"
)
FRAME = CadFrameRead(
    confirmed=True, reason=None, units="mm", origin_pt=(0, 100), mm_per_pdf_point=10
)
# На странице 500 × 500 pt от (500, 100) до (1500, 100) мм.
ZONE_POINTS = ((0.1, 0.18), (0.3, 0.18))


def _raw() -> dict[str, Any]:
    raw = raw_document(
        floor_elevation_basis="clean_floor",
        slab_top_elevation_mm=BASE - 100,
        floor_finish_mm=100,
        door_height_status="observed",
        slab_status="observed",
    )
    raw["openings"][0].update(lintel=LINTEL, leaf=LEAF, direction=[1, 0])
    return raw


def _floor(
    raw: dict[str, Any], partition: calc.PartitionContext | None = None
) -> CadBuilding3dFloorRead:
    sheet = replace(_sheet(), wall_inputs=assembly._ArInputs({}, (), None, ()))
    item = assembly._ar_sheet_floor(sheet, raw, None, None, partition)
    assert item.floor is not None
    built = b3d.BuiltFloor(item.floor, sheet.order, item.axes)
    return assembly.build_stack([built]).floors[0]


def _export(floor: CadBuilding3dFloorRead) -> cad_model_ifc.ModelPlan:
    group = _group(floor.group_key, floor_count=1)
    return _plan(floor.model_dump(), groups=[group], include_ar_elements=True)


def test_door_from_clean_floor_and_lintel_to_wall_top() -> None:
    floor = _floor(_raw())
    assert (floor.base_z_mm, floor.opening_floor_z_mm) == (BASE - 100, BASE)
    (door,) = floor.doors
    (lintel,) = floor.lintels
    assert (door.z_bottom_mm, door.z_top_mm) == (BASE, BASE + 2100)
    assert (door.opening_height_mm, door.width_mm) == (2100, 1000)
    assert door.shell == LINTEL and door.leaf_shell == LEAF
    assert door.kind == "door" and door.resolution_source == "auto_parsed"
    assert door.mark is None and door.swing_direction == "unknown"
    assert lintel.host_id == door.host_id == HOST and lintel.shell == door.shell
    assert (lintel.z_bottom_mm, lintel.z_top_mm) == (BASE + 2100, BASE + 2700)


@pytest.mark.parametrize("status", ["default", "inferred", "norm_assumption"])
@pytest.mark.parametrize("lift", [False, True])
def test_assumed_height_is_excluded_from_accepted_ifc(status: str, lift: bool) -> None:
    raw = _raw()
    if lift:
        raw["openings"][0].update(kind="gap", opening_height_mm=2200, opening_height_status=status)
    else:
        raw["heights"]["door_height_status"] = status
    floor = _floor(raw, calc.PartitionContext(zones=[HALL]))
    assert floor.doors[0].resolution_source == "skill_assumption"
    plan = _export(floor)
    kinds = {s.kind for s in plan.buildings[0].storeys[0].solids}
    assert kinds.isdisjoint({"opening", "door", "lift_door", "lintel"})
    if not lift:
        assert "skill_assumption" in _reasons(plan)


@pytest.mark.parametrize("override", [None, 2050])
async def test_manual_door_zone_overrides_sheet_and_invalidates_cache_without_rooms(
    monkeypatch: pytest.MonkeyPatch, override: int | None
) -> None:
    levels = NO_LEVELS.model_copy(update={"door_height_mm": override})
    sheet = replace(_sheet(overrides=levels), walls_key=f"walls/{uuid.uuid4()}.json")
    storage = FakeObjectStorage()
    assert sheet.walls_key is not None
    raw = _raw()
    raw["heights"]["door_height_status"] = "default"
    await storage.put_bytes(
        sheet.walls_key, json.dumps(raw).encode(), content_type="application/json"
    )
    _serve(monkeypatch, [sheet])
    monkeypatch.setattr(assembly, "get_settings", clean_settings)
    monkeypatch.setattr(
        assembly.feature_flags, "as_mapping", AsyncMock(return_value={"cad.ifc_ar_elements": True})
    )
    monkeypatch.setattr(b3d, "_read_frame", AsyncMock(return_value=(FRAME, True)))
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    workspace, project = uuid.uuid4(), uuid.uuid4()
    key = (sheet.revision_id, sheet.page_index, sheet.view)
    zone = CadZone(
        revision_id=sheet.revision_id,
        page_index=sheet.page_index,
        kind="door",
        points=[list(p) for p in ZONE_POINTS],
        door_height_mm=2250,
    )

    async def build() -> tuple[tuple[object, ...], CadBuilding3dDoorRead]:
        result = await assembly.assemble_building3d(
            session, storage, workspace_id=workspace, project_id=project, include_walls=True
        )
        inputs = result.sheets[key][0].wall_inputs
        assert isinstance(inputs, assembly._ArInputs)
        return inputs.cache_key(), result.building.floors[0].doors[0]

    session.execute.return_value = []
    baseline, door = await build()
    assert door.opening_height_mm == (override or 2100)
    assert door.resolution_source == ("confirmed" if override else "skill_assumption")
    session.execute.return_value = [(zone, 500, 500)]
    first, door = await build()
    assert first != baseline and door.resolution_source == "confirmed"
    assert door.opening_height_mm == 2250 and door.z_top_mm == BASE + 2250
    zone.door_height_mm = 2350
    second, door = await build()
    assert second != first and door.opening_height_mm == 2350
    zone.points = [[0.7, 0.18], [0.9, 0.18]]
    moved, door = await build()
    assert moved != second and door.opening_height_mm == (override or 2100)
    session.scalar.assert_not_awaited()


def test_manual_door_zone_overrides_lift_answer() -> None:
    raw = _raw()
    raw["openings"][0].update(kind="gap", status="no_data", leaf=None)
    answer = calc.PartitionHeight(2300, "manual", uuid.uuid4())
    context = calc.PartitionContext(zones=[HALL], lift_door_height=answer)
    zone = cad_floor3d.DoorZoneNormalized(ZONE_POINTS, 2400)
    inputs = assembly._ArInputs({}, (), (500, 500), (), door_zones=(zone,))
    sheet = replace(_sheet(), wall_inputs=inputs)
    item = assembly._ar_sheet_floor(sheet, raw, FRAME, None, context)
    assert item.floor is not None
    (door,) = item.floor.doors
    assert door.kind == "lift_door" and door.opening_height_mm == 2400
    assert door.resolution_source == "rule_derived"


def test_unknown_finish_does_not_turn_slab_top_into_clean_floor() -> None:
    raw = _raw()
    raw["heights"].update(
        floor_elevation_basis=None, floor_finish_mm=None, slab_top_elevation_mm=None
    )
    floor = _floor(raw)
    assert floor.opening_floor_z_mm is None
    assert floor.doors[0].excluded_reason == "height_missing" and not floor.lintels
    raw["heights"].update(floor_finish_mm=0, floor_finish_status="observed")
    known = _floor(raw)
    assert known.doors[0].z_bottom_mm == known.base_z_mm
    assert known.doors[0].excluded_reason is None


def test_missing_sheet_elevation_can_be_resolved_by_ar_passport() -> None:
    raw = _raw()
    raw["heights"].update(floor_elevation_mm=None, slab_top_elevation_mm=None)
    sheet = replace(
        _sheet(), wall_inputs=assembly._ArInputs({}, (), None, ()), passport_elevation_mm=3200
    )
    item = assembly._ar_sheet_floor(sheet, raw, None, None)
    (resolved,) = assembly.apply_project_levels([sheet], [item], {})
    assert resolved.floor is not None
    (door,) = openings.finalize_openings(resolved.floor).doors
    assert door.excluded_reason is None and (door.z_bottom_mm, door.z_top_mm) == (3200, 5300)


def test_passport_correction_keeps_doors_and_networks_on_one_floor() -> None:
    """Паспорт АР поправил отметку плана: двери и сети отсчитываются от одного чистого пола."""
    sheet = replace(
        _sheet(),
        wall_inputs=assembly._ArInputs({}, (), None, ()),
        passport_elevation_mm=BASE + 9000,
    )
    item = assembly._ar_sheet_floor(sheet, _raw(), None, None)
    (moved,) = assembly.apply_project_levels([sheet], [item], {})
    assert item.floor is not None and item.floor.opening_floor_z_mm != item.floor.base_z_mm
    assert moved.floor is not None
    assert moved.floor.floor_z_mm == moved.floor.opening_floor_z_mm == BASE + 9000


@pytest.mark.parametrize("top", [BASE - 10, BASE, BASE + 1800])
def test_host_mark_clips_door_or_excludes_it_with_warning(top: int) -> None:
    raw = _raw()
    raw["levels"] = {"status": "ok", "construction_tops": [{"id": HOST, "top_mm": top}]}
    floor = _floor(raw)
    (door,) = floor.doors
    assert not floor.lintels
    if top > BASE:
        assert door.excluded_reason is None and door.z_top_mm == top
        assert door.opening_height_mm == 2100
        solids = _export(floor).buildings[0].storeys[0].solids
        (filling,) = [solid for solid in solids if solid.kind == "door"]
        assert filling.props["HeightMm"] == top - BASE
    else:
        assert door.excluded_reason == "height_missing"
        assert [w.code for w in openings.summarize([floor])] == [openings.CODE_ABOVE_WALL]


@pytest.mark.parametrize("marker", [False, True])
def test_apartment_exclusions(marker: bool) -> None:
    raw = _raw()
    raw["constructions"][0] = thin(key=HOST)
    raw["openings"][0]["lintel"] = [[2960, 500], [3040, 500], [3040, 1500], [2960, 1500]]
    context = calc.PartitionContext(
        zones=[LEFT_LIVING, RIGHT_LIVING if marker else RIGHT_BATH],
        height=HEIGHT,
        finishing=calc.ApartmentFinishing("without_finish", "manual", uuid.UUID(int=11)),
    )
    floor = _floor(raw, context)
    reason = "marker_row" if marker else "without_finish"
    assert floor.doors[0].excluded_reason == reason and not floor.lintels
    assert reason in _reasons(_export(floor))


def test_door_without_gap_and_unidentified_gap() -> None:
    raw = _raw()
    raw["openings"][0].update(status="no_data", lintel=None)
    floor = _floor(raw)
    assert floor.doors[0].excluded_reason == "no_gap" and not floor.lintels
    raw["openings"][0].update(kind="gap", opening_height_mm=2200, opening_height_status="manual")
    assert not _floor(raw).doors


@pytest.mark.parametrize("answered", [False, True])
def test_lift_gap_does_not_inherit_sheet_door_height(answered: bool) -> None:
    raw = _raw()
    raw["openings"][0].update(kind="gap", status="no_data", leaf=None)
    answer = calc.PartitionHeight(2300, "manual", uuid.UUID(int=12)) if answered else None
    floor = _floor(raw, calc.PartitionContext(zones=[HALL], lift_door_height=answer))
    (door,) = floor.doors
    assert door.kind == "lift_door" and door.resolution_source == "rule_derived"
    plan = _export(floor)
    kinds = {s.kind for s in plan.buildings[0].storeys[0].solids}
    if answered:
        assert door.opening_height_mm == 2300 and door.excluded_reason is None
        assert {"lift_door", "opening"} <= kinds and "lintel" not in kinds
        assert "lintel_in_host_body" in _reasons(plan)
    else:
        assert _reasons(plan).count("height_missing") == 1
        assert kinds.isdisjoint({"lift_door", "opening", "lintel"})
        warning = openings.summarize([floor])[0]
        assert warning.code == cad_lift_openings.WARNING_LIFT_DOOR_HEIGHT_UNKNOWN


def test_typical_floor_moves_both_solids_and_keeps_height() -> None:
    floor = _floor(_raw())
    moved = openings.lift_openings(floor, dz_mm=3200)
    assert moved.doors == assembly._lifted(floor, 3200).doors
    assert moved.doors[0].opening_height_mm == 2100
    assert moved.doors[0].z_bottom_mm == BASE + 3200
    assert moved.doors[0].z_top_mm == moved.lintels[0].z_bottom_mm == BASE + 5300
    assert moved.lintels[0].z_top_mm == BASE + 5900
    assert floor.doors[0].z_bottom_mm == BASE


def test_placement_moves_cut_and_leaf_and_removes_overview_duplicates() -> None:
    floor = _floor(_raw())
    placed = openings.place_openings(b3d._rotated(floor, 90, 1000, 500))
    (door,) = placed.doors
    assert door.shell[0] == [1000, 1000] and door.leaf_shell
    assert door.leaf_shell[0] == [920, 1000]
    assert openings.finalize_openings(placed).lintels[0].shell == door.shell
    assert not openings.place_openings(floor, frozenset({door.opening_id})).doors


def test_monolith_includes_its_own_lintel() -> None:
    raw = _raw()
    raw["constructions"][0]["kind"] = "monolith_wall"
    floor = _floor(raw)
    assert floor.lintels[0].host_is_monolith
    plan = _export(floor)
    kinds = {s.kind for s in plan.buildings[0].storeys[0].solids}
    assert {"monolith_wall", "opening", "door"} <= kinds and "lintel" not in kinds


async def test_partition_context_is_gated_and_answer_invalidates_floor_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheet = replace(_sheet(), walls_key=f"walls/{uuid.uuid4()}.json")
    raw = _raw()
    raw["heights"]["title"] = {"corps": "1", "section": "2"}
    raw["openings"][0].update(kind="gap", status="no_data", leaf=None)
    storage = FakeObjectStorage()
    assert sheet.walls_key is not None
    await storage.put_bytes(
        sheet.walls_key, json.dumps(raw).encode(), content_type="application/json"
    )
    _serve(monkeypatch, [sheet])
    room = cad_partitions.RoomFootprint("room_mop", None, "lift_hall", ((0, 0), (1, 0), (1, 1)))
    inputs = wall_heights.WallInputs({}, (room,), (500, 500), ())
    key = (sheet.revision_id, sheet.page_index, sheet.view)
    monkeypatch.setattr(wall_heights, "load_inputs", AsyncMock(return_value={key: inputs}))
    flags = {"cad.ifc_ar_elements": False}
    monkeypatch.setattr(assembly, "get_settings", clean_settings)
    monkeypatch.setattr(assembly.feature_flags, "as_mapping", AsyncMock(return_value=flags))
    context = AsyncMock(return_value=calc.PartitionContext(zones=[HALL]))
    monkeypatch.setattr(cad_partitions, "load_partition_context", context)
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    session.scalar.return_value = Job(id=sheet.job_id)
    answers = MagicMock()
    answers.all.return_value = []
    session.execute.return_value = answers
    workspace, project = uuid.uuid4(), uuid.uuid4()

    async def build() -> CadBuilding3dFloorRead:
        result = await assembly.build_building3d(
            session, storage, workspace_id=workspace, project_id=project, include_walls=True
        )
        return result.floors[0]

    off = await build()
    assert off.doors == off.lintels == []
    context.assert_not_awaited()
    session.execute.assert_not_awaited()
    session.scalar.assert_not_awaited()
    session.scalars.assert_not_awaited()

    flags["cad.ifc_ar_elements"] = True
    for error in (StorageUnavailableError(), HTTPException(status_code=503)):
        context.side_effect = error
        failed = await assembly.assemble_building3d(
            session, storage, workspace_id=workspace, project_id=project, include_walls=True
        )
        item = failed.sheets[key][1]
        assert item.floor is None and item.storage_failed
        assert [w.code for w in item.warnings] == ["opening_context_unavailable"]
        assert item.warnings[0] in failed.building.warnings
    context.side_effect = None
    context.reset_mock()
    assert (await build()).doors[0].excluded_reason == "height_missing"
    assert context.await_args.kwargs["title"].section == "2"
    answer = calc.PartitionHeight(2300, "manual", uuid.uuid4())
    answers.all.return_value = [("lift_door_height", "1", "2", "manual", {"numbers": [2300]})]
    context.return_value = calc.PartitionContext(zones=[HALL], lift_door_height=answer)
    (door,) = (await build()).doors
    assert door.kind == "lift_door" and door.z_top_mm == BASE + 2300
    assert context.await_count == 2
