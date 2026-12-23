"""КР13-05b: габарит просмотра не является верхом конструкции."""

import math
from dataclasses import replace
from uuid import uuid4

import pytest

from app.contracts.cad_constructions import CadConstructionProps
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_building3d as building
from app.services import cad_building3d_assembly as assembly
from app.services import cad_constructions as calc
from app.services import cad_floor3d as detail
from app.services.cad_building3d_heights import WallInputs
from tests.test_cad_constructions_calc import (
    NO_LEVELS,
    construction,
    document,
    opening,
    with_lintel,
)


def sheet() -> building.SheetRef:
    return building.SheetRef(
        uuid4(), uuid4(), uuid4(), 0, 1, "АР", (0.0, 0.0, 0, 0), NO_LEVELS, "walls.json"
    )


@pytest.mark.parametrize("with_inputs", [False, True])
@pytest.mark.parametrize("floor,slab", [(None, 200), (3100, None), (200, 200)])
def test_unknown_top_keeps_ring_and_bounds(
    with_inputs: bool, floor: int | None, slab: int | None
) -> None:
    raw = document(
        [construction("wall"), construction("marked")],
        floor_height=floor,
        heights_patch={"slab_thickness_mm": slab},
    ).model_dump(by_alias=True)
    raw["levels"] = {"status": "ok", "construction_tops": [{"id": "marked", "top_mm": 1600}]}
    ref = sheet()
    if with_inputs:
        ref = replace(ref, wall_inputs=WallInputs({}, (), None, ()))
    result = building._sheet_floor(ref, raw, None, None, True).floor
    assert result is not None and result.walls
    wall, marked = result.walls
    assert wall.height_pending and wall.top_mm is None and len(wall.shell) == 4
    assert not marked.height_pending and marked.top_mm == 1600
    assert result.bbox == [0, 0, 5000, 200]
    assert result.floor_height_mm == (floor or 3000)
    assert result.slab_thickness_mm == (slab or 200)


def test_cached_manual_top_survives_alignment_typical_and_stack() -> None:
    raw = document(
        [construction("unknown"), construction("manual")],
        floor_height=None,
        heights_patch={"floor_elevation_mm": 1000, "elevation_status": "observed"},
    ).model_dump(by_alias=True)
    base = sheet()
    props = {"manual": (CadConstructionProps(height_override_mm=2450), False)}
    ref = replace(base, wall_inputs=WallInputs(props, (), None, ()))
    cache = building._FloorCache()
    key = building._sheet_key(ref, None, True)
    item = building._sheet_floor(ref, raw, None, None, True)
    cache.put(key, item, cache.begin())
    assert cache.get(key, cache.begin()) is item
    assert cache.get(building._sheet_key(base, None, True), cache.begin()) is None
    known = replace(ref, overrides=NO_LEVELS.model_copy(update={"floor_height_mm": 3400}))
    assert cache.get(building._sheet_key(known, None, True), cache.begin()) is None
    rebuilt = building._sheet_floor(known, raw, None, None, True).floor
    assert rebuilt and rebuilt.walls and not rebuilt.walls[0].height_pending
    assert item.floor and item.floor.walls
    moved = building._rotated(building._shifted(item.floor, 800, -500), 90, 50, 20)
    built = building.BuiltFloor(
        moved,
        ref.order,
        building.NO_AXES,
        typical=building.TypicalPlan("первый", (("второй", 3600),)),
    )
    originals, copies = assembly.expand_typical([built], [moved])
    lower, upper = assembly.stack_heights([originals[0], copies[0][0]])
    assert lower.floor_height_source == "derived_stack" and lower.floor_height_mm == 3600
    for level in (lower, upper, item.floor):
        assert level.walls
        pending, manual = level.walls
        assert pending.height_pending and pending.top_mm is None
        assert not manual.height_pending and manual.top_mm == level.base_z_mm + 2450
    assert item.floor.floor_height_mm == 3000 and item.floor.base_z_mm == 1000


@pytest.mark.parametrize(
    "value,status,zone,expected",
    [
        (None, None, None, None),
        (2100, "candidate", None, None),
        (0, "observed", None, None),
        (2000, "observed", None, 2000),
        (1900, "manual", None, 1900),
        (None, None, 2250, 2250),
        (2000, "observed", 2250, 2250),
    ],
)
def test_gap_requires_own_height_or_local_zone_not_door_default(
    value: int | None, status: str | None, zone: int | None, expected: int | None
) -> None:
    gap = with_lintel(opening("g", "c1", kind="gap", status="no_data"))
    gap.update(opening_height_mm=value, opening_height_status=status)
    door = with_lintel(opening("d", "c1"), ring=[[2000, 0], [3000, 0], [3000, 200], [2000, 200]])
    door["leaf"] = door["lintel"]
    doc = document([construction()], [gap, door])
    extras = WallsFloorExtras.model_validate({"slab": None, "openings": [gap, door]})
    model = detail.build_floor3d(
        doc,
        extras,
        props_by_key={},
        overrides=NO_LEVELS.model_copy(update={"door_height_mm": 2350}),
        project_slab=None,
        hole_decisions={},
        door_zones=[] if zone is None else [detail.DoorZoneMm((0, 100), (1000, 100), zone)],
    )
    lintels = {item.opening_id: item for item in model.lintels}
    assert [d.opening_id for d in model.doors] == ["d"]
    assert lintels["d"].door_height_mm == 2350
    assert doc.openings[0].lintel == gap["lintel"]
    issues = [w for w in model.warnings if w.code == "gap_height_missing"]
    if expected is None:
        assert "g" not in lintels and len(issues) == 1 and "ID: g" in issues[0].message
    else:
        assert not issues and lintels["g"].door_height_mm == expected
        if zone is not None:
            assert lintels["g"].door_height_source == "manual"


@pytest.mark.parametrize("angle", [0, 32, 58, 148, 238, 328])
def test_short_rectangle_all_eight_ring_orders(angle: int) -> None:
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def rect(left: int, right: int) -> list[list[float]]:
        return [
            [round(x * cos - y * sin, 1), round(x * sin + y * cos, 1)]
            for x, y in ((left, 0), (right, 0), (right, 150), (left, 150))
        ]

    zones = [
        calc.PartitionZone("room_apartment", "7", rect(-800, 0), "bath"),
        calc.PartitionZone("room_apartment", "7", rect(80, 900), "living"),
    ]
    for shell in (rect(0, 80), rect(0, 80)[::-1]):
        for i in range(4):
            part = construction(nominal=80, axis=150, area=12000)
            part["polygon"]["shell"] = shell[i:] + shell[:i]
            result = calc.compute_sheet(
                document([part]), {}, NO_LEVELS, partition=calc.PartitionContext(zones)
            )
            wall = result.constructions[0].computed
            assert (wall.height_basis, wall.height_mm, wall.volume_m3) == (
                "bathroom_wall",
                2800,
                0.0336,
            )


@pytest.mark.parametrize("host", ["a", "b"])
@pytest.mark.parametrize("kind", ["gap", "door"])
@pytest.mark.parametrize("case", ["missing", "sheet", "step", "equal", "dangling"])
def test_jamb_review_before_host_volume(host: str, kind: str, case: str) -> None:
    entry = with_lintel(opening("o", host, kind=kind))
    entry["adjacent_ids"] = ["a", "b", "absent"] if case == "dangling" else ["a", "b"]
    if kind == "gap":
        entry.update(opening_height_mm=2100, status="no_data", opening_height_status="observed")
    doc = document(
        [construction("a"), construction("b")],
        [entry],
        floor_height=None if case == "missing" else 3000,
    )
    props = {"a": (CadConstructionProps(height_override_mm=2700), False)}
    if case in ("step", "equal", "dangling"):
        props["b"] = (
            CadConstructionProps(height_override_mm=2699 if case == "step" else 2700),
            False,
        )
    sheet_result = calc.compute_sheet(doc, props, NO_LEVELS)
    model = detail.build_floor3d(
        doc,
        WallsFloorExtras.model_validate({"slab": None, "openings": [entry]}),
        props_by_key=props,
        overrides=NO_LEVELS,
        project_slab=None,
        hole_decisions={},
        door_zones=[],
    )
    decisions = WallInputs(props, (), None, ()).resolve(
        doc, None, calc.effective_levels(doc.heights, NO_LEVELS)
    )
    groups = [t for t in sheet_result.totals if t.element == "lintel"]
    if case == "equal":
        assert len(model.lintels) == 1 and groups[0].volume_m3 == 0.12
        assert not decisions.skipped_openings
        return
    code = "jamb_height_missing" if case in ("missing", "dangling") else "jamb_height_conflict"
    assert code in dict(sheet_result.partition_warnings)
    assert code in {w.code for w in model.warnings}
    assert "o" in decisions.skipped_openings
    assert not model.lintels and not groups
    assert sheet_result.summary.lintels_without_volume == 1
    assert sheet_result.summary.unaccounted_gap_openings == int(kind == "gap")
    assert not sheet_result.counted_doors


@pytest.mark.parametrize("kind", ["door", "gap"])
@pytest.mark.parametrize("base,finish", [(53500, None), (50800, 50)])
def test_inconsistent_floor_cannot_increase_solid_volume(
    kind: str, base: int, finish: int | None
) -> None:
    entry = with_lintel(opening("o", "c1", kind=kind), "masonry")
    if kind == "gap":
        entry.update(opening_height_mm=2100, opening_height_status="manual", status="no_data")
    doc = document(
        [construction()],
        [entry],
        floor_height=3300,
        heights_patch={
            "floor_elevation_mm": 50900,
            "slab_top_elevation_mm": base,
            "floor_finish_mm": finish,
        },
    )
    result = calc.compute_sheet(doc, {}, NO_LEVELS)
    assert "opening_floor_conflict" in dict(result.partition_warnings)
    # 5 × 0,2 × 3,1 без добавки. Ранее минус 2600 мм давали 3,82 м³,
    # больше даже сплошной стены с перекрытым разрывом (6 × 0,2 × 3,1).
    assert result.constructions[0].computed.volume_m3 == 3.1
    assert not result.counted_doors
    model = detail.build_floor3d(
        doc,
        WallsFloorExtras.model_validate({"slab": None, "openings": [entry]}),
        props_by_key={},
        overrides=NO_LEVELS,
        project_slab=None,
        hole_decisions={},
        door_zones=[detail.DoorZoneMm((0, 100), (1000, 100), 2000)],
    )
    assert not model.lintels and not model.doors
    assert "opening_floor_conflict" in {w.code for w in model.warnings}
