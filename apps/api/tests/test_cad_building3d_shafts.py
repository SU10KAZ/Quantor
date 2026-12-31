"""Шахты по синтетическим планам. Геометрия пустоты и ссылки на ограждения."""

from __future__ import annotations

from dataclasses import replace

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dLevelZoneRead
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_building3d_assembly as assembly
from app.services.cad_building3d_shafts import build_lift_shafts
from app.services.cad_floor3d import hole_keys
from app.services.ifc_step import step_text
from tests.test_cad_building3d_cache import _sheet
from tests.test_cad_floor3d import raw_document, raw_extras
from tests.test_cad_model_ifc import JOB, RING, _floor, _plan, _wall
from tests.test_model_ifc import REFERENCE_VIEW, _entities, _of, _write

HOLE = [[500, 200], [2500, 200], [2500, 2400], [500, 2400]]
FRONT = [[0, 0], [3000, 0], [3000, 200], [0, 200]]
FAR = [[5100, 0], [5400, 0], [5400, 3000], [5100, 3000]]


def _level(page: int, *, hole: bool = True, shift: int = 0) -> CadBuilding3dFloorRead:
    door = {
        "opening_id": f"lift-{page}",
        "host_id": f"wall-{page}",
        "kind": "lift_door",
        "shell": [[900, 0], [2100, 0], [2100, 200], [900, 200]],
        "z_bottom_mm": 3000 * page,
        "z_top_mm": 3000 * page + 2100,
        "opening_height_mm": 2100,
        "width_mm": 1200,
    }
    return CadBuilding3dFloorRead.model_validate(
        _floor(
            page,
            walls=[_wall(f"wall-{page}", FRONT), _wall("far", FAR)],
            doors=[door, {**door, "opening_id": "other", "kind": "door"}],
            slab_holes=[[[x + shift, y] for x, y in HOLE]] if hole else [],
        )
    )


def test_three_levels_one_void_and_no_invented_pit() -> None:
    floors = [_level(0), _level(1, shift=150), _level(2)]
    (shaft,) = build_lift_shafts(floors)
    assert shaft.zone_shell == HOLE
    assert shaft.storey_keys == ["k1:z0", "k1:z3000", "k1:z6000"]
    assert shaft.continuous and shaft.missing_slab_openings == []
    assert shaft.z_bottom_mm is None and shaft.z_top_mm == 9000
    assert not shaft.height_assumed
    assert shaft.resolution_source == "rule_derived"
    assert shaft.enclosing_wall_ids == [f"k1:z{3000 * i}:{JOB}:{i}:1:wall-{i}" for i in range(3)]
    assert shaft.lift_door_ids == [f"k1:z{3000 * i}:{JOB}:{i}:1:lift-{i}" for i in range(3)]
    assert build_lift_shafts(floors[::-1]) == [shaft]


def test_typical_copies_keep_each_door_and_enclosing_wall() -> None:
    floor = _level(0)
    assert floor.walls
    floor.walls[1].shell = [[0, 2400], [3000, 2400], [3000, 2600], [0, 2600]]
    floors = [floor, assembly._lifted(floor, 3000), assembly._lifted(floor, 6000)]
    (shaft,) = build_lift_shafts(floors)
    assert len(shaft.lift_door_ids) == len(set(shaft.lift_door_ids)) == 3
    walls = shaft.enclosing_wall_ids
    assert len(walls) == len(set(walls)) == 3 * len(floor.walls)
    assert build_lift_shafts(floors[::-1]) == [shaft]


def test_door_and_wall_void_cannot_confirm_a_missing_slab_opening() -> None:
    middle = _level(1, hole=False)
    assert middle.walls
    middle.walls[0].shell = [[0, 0], [3000, 0], [3000, 2600], [0, 2600]]
    middle.walls[0].holes = [HOLE]
    (shaft,) = build_lift_shafts([_level(0), middle, _level(2)])
    assert not shaft.continuous
    assert shaft.missing_slab_openings == ["k1:z3000"]
    assert f"k1:z3000:{JOB}:1:1:lift-1" in shaft.lift_door_ids


def test_gap_between_two_slab_openings_with_one_lift_door() -> None:
    floors = [_level(0), _level(1, hole=False), _level(2)]
    for floor in floors[1:]:
        floor.doors = []
    (shaft,) = build_lift_shafts(floors)
    assert not shaft.continuous and shaft.missing_slab_openings == ["k1:z3000"]
    assert shaft.lift_door_ids == [f"k1:z0:{JOB}:0:1:lift-0"]


def test_two_slab_openings_without_a_lift_door_are_not_a_lift_shaft() -> None:
    floors = [_level(0), _level(1)]
    for floor in floors:
        floor.doors = [door for door in floor.doors if door.kind == "door"]
    assert build_lift_shafts(floors) == []


def test_unloaded_intermediate_storeys_break_continuity() -> None:
    (shaft,) = build_lift_shafts([_level(4), _level(0)])
    assert not shaft.continuous
    assert shaft.missing_slab_openings == ["k1:gap:z0..z12000"]


def test_gap_tolerance_uses_the_tallest_part_on_the_lower_storey() -> None:
    lower = _level(0)
    lower.floor_height_mm = 2600
    part = lower.model_copy(update={"page_index": 2, "floor_height_mm": 2700})
    floors = [lower, part, _level(1)]
    (shaft,) = build_lift_shafts(floors)
    assert shaft.continuous
    assert len(shaft.lift_door_ids) == len(shaft.enclosing_wall_ids) == 3
    (strict,) = build_lift_shafts(floors, overlap_tolerance_mm=299)
    assert not strict.continuous and strict.missing_slab_openings == ["k1:gap:z0..z3000"]


def test_level_hole_cannot_confirm_a_missing_slab_opening() -> None:
    floors = [_level(0), _level(1, hole=False), _level(2)]
    for floor in floors:
        floor.levels = [
            CadBuilding3dLevelZoneRead(
                shell=RING,
                holes=[HOLE],
                top_mm=floor.base_z_mm,
                mark_mm=None,
                max_mm=None,
                source="base",
            )
        ]
    (shaft,) = build_lift_shafts(floors)
    assert not shaft.continuous and shaft.missing_slab_openings == ["k1:z3000"]


def test_parts_and_buildings_do_not_duplicate_or_merge_shafts() -> None:
    floors = [_level(0), _level(1)]
    other = [f.model_copy(update={"group_key": "k2"}) for f in floors]
    first, second = build_lift_shafts([*floors, *other, _level(0, hole=False)])
    assert first.shaft_id != second.shaft_id
    assert first.continuous and second.continuous
    assert first.shaft_id == build_lift_shafts(floors)[0].shaft_id
    floors[0].slab_holes[0].reverse()
    assert first.shaft_id == build_lift_shafts(floors)[0].shaft_id


def test_different_hole_on_middle_floor_does_not_close_gap() -> None:
    floors = [_level(0), _level(1, shift=301), _level(2)]
    floors[1].doors = []
    (shaft,) = build_lift_shafts(floors)
    assert shaft.missing_slab_openings == ["k1:z3000"]
    (wider,) = build_lift_shafts(floors, overlap_tolerance_mm=301)
    assert wider.continuous and wider.shaft_id == shaft.shaft_id


def test_enclosing_wall_geometry_is_exported_once() -> None:
    floors = [_level(0), _level(1)]
    sheets = [f.model_dump() for f in floors]
    baseline = _plan(*sheets, include_ar_elements=True)
    plan = _plan(*sheets, lift_shafts=build_lift_shafts(floors), include_ar_elements=True)
    first, last = plan.buildings[0].storeys
    original, original_last = baseline.buildings[0].storeys
    assert first.solids[:-1] == original.solids and last == original_last
    space = first.solids[-1]
    assert space.kind == "lift_shaft" and space.material is None and not space.report_shape_volume


def test_assumed_middle_floor_height_is_flagged_in_shaft_ifc() -> None:
    floors = [_level(0), _level(1), _level(2)]
    floors[1].floor_height_known = False
    (shaft,) = build_lift_shafts(floors)
    assert shaft.height_assumed
    plan = _plan(*(f.model_dump() for f in floors), lift_shafts=[shaft], include_ar_elements=True)
    space = plan.buildings[0].storeys[0].solids[-1]
    name = "Высота этажа принята условно"
    assert space.kind == "lift_shaft" and space.props[name] is True
    entities = _entities(_write(plan.buildings, view_definition=REFERENCE_VIEW).data)
    (pset,) = [row for row in _of(entities, "IFCPROPERTYSET") if "'Quantor_Model'" in row]
    expected = f"IFCPROPERTYSINGLEVALUE({step_text(name)},$,IFCBOOLEAN(.T.),$)"
    assert any(f"(#{key})" in pset and row == expected for key, row in entities.items())


def test_ar_loads_holes_without_doors_and_respects_manual_exclusion() -> None:
    raw = {**raw_document(), **raw_extras(), "openings": []}
    extras = WallsFloorExtras.model_validate(raw)
    keys = hole_keys(extras)
    inputs = assembly._ArInputs({}, (), None, ())
    disabled = replace(inputs, disabled_holes=frozenset((keys[0],)))
    assert inputs.cache_key() != disabled.cache_key()
    sheet = replace(_sheet(), wall_inputs=disabled)
    floor = assembly._ar_sheet_floor(sheet, raw, None, None).floor
    assert floor is not None
    assert floor.slab_holes == [extras.slab_holes[1].shell]
    assert not floor.stairs
