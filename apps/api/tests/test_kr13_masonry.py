"""КР13: верх участка, отметка проёма и однократный учёт надпроёмной части."""

import uuid

import pytest

from app.contracts.cad_constructions import CadConstructionProps
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_constructions as calc
from app.services import cad_floor3d
from app.services.cad_building3d_heights import WallInputs
from tests.test_cad_constructions_calc import (
    NO_LEVELS,
    construction,
    document,
    opening,
    with_lintel,
)

V19 = {
    "floor_elevation_mm": 50900,
    "floor_height_mm": 3300,
    "floor_elevation_basis": "clean_floor",
    "floor_finish_mm": 100,
    "floor_finish_status": "assumption",
    "slab_top_elevation_mm": 50800,
}
HEIGHT = calc.PartitionHeight(188, "observed", uuid.UUID(int=1))
LEFT_LIVING = calc.PartitionZone(
    "room_apartment", "12", [[0, 0], [2960, 0], [2960, 2000], [0, 2000]], "living"
)
RIGHT_BATH = calc.PartitionZone(
    "room_apartment", "12", [[3040, 0], [6000, 0], [6000, 2000], [3040, 2000]], "bath"
)


@pytest.mark.parametrize("kind", ["door", "gap"])
@pytest.mark.parametrize("material", ["masonry", "monolith"])
@pytest.mark.parametrize("manual_base", [False, True])
def test_head_from_clean_floor_once(kind: str, material: str, manual_base: bool) -> None:
    entry = with_lintel(opening("d", "c1", kind=kind), material)
    if kind == "gap":
        entry.update(opening_height_mm=2000, opening_height_status="observed", status="no_data")
    doc = document([construction()], [entry], heights_patch=V19)
    levels = (
        NO_LEVELS.model_copy(update={"floor_elevation_mm": -4000}) if manual_base else NO_LEVELS
    )
    props = {"c1": (CadConstructionProps(height_override_mm=2700), False)}
    sheet = calc.compute_sheet(doc, props, levels)
    model = cad_floor3d.build_floor3d(
        doc,
        WallsFloorExtras.model_validate({"slab": None, "openings": [entry]}),
        props_by_key=props,
        overrides=levels,
        project_slab=None,
        hole_decisions={},
        door_zones=[],
    )
    (lintel,) = model.lintels
    above = 2700 - (2100 if kind == "door" else 2000) - 100
    assert lintel.z_top_mm - lintel.z_bottom_mm == above
    computed = sheet.constructions[0].computed
    assert computed.sources.height == "manual"
    if kind == "door":
        assert computed.sources.door_height == "assumption"
    else:
        assert computed.sources.gap_opening_height == "observed"
    assert computed.wall_area_m2 == pytest.approx(5 * 2.7 + above / 1000)
    assert computed.volume_m3 == pytest.approx(2.7 + (above / 5000 if material == "masonry" else 0))
    assert sum(t.volume_m3 or 0 for t in sheet.totals) == pytest.approx(2.7 + above / 5000)
    assert sum(t.element == "lintel" for t in sheet.totals) == int(material == "monolith")
    notes = [msg for code, msg in sheet.partition_warnings if code == "opening_floor_offset"]
    # Ручная отметка - тоже чистый пол (решение владельца 2026-12-24, ADR-0038): пирог вычтен.
    assert "+100 мм" in notes[0] and "допущение" in notes[0]


@pytest.mark.parametrize("height", [2199, 2200])
def test_no_space_for_lintel(height: int) -> None:
    doc = document([construction()], [with_lintel(opening("d", "c1"))], heights_patch=V19)
    props = {"c1": (CadConstructionProps(height_override_mm=height), False)}
    sheet = calc.compute_sheet(doc, props, NO_LEVELS)
    assert sheet.constructions[0].computed.volume_m3 == pytest.approx(height / 1000)
    assert not any(t.element == "lintel" for t in sheet.totals)


@pytest.mark.parametrize("missing", ["floor", "door"])
def test_missing_height_keeps_geometry_not_door_quantity(missing: str) -> None:
    entry = with_lintel(opening("d", "c1"))
    entry["leaf"] = entry["lintel"]
    doc = document(
        [construction()],
        [entry],
        floor_height=None if missing == "floor" else 3000,
        heights_patch={"door_height_mm": None} if missing == "door" else {},
    )
    sheet = calc.compute_sheet(doc, {}, NO_LEVELS)
    detail = cad_floor3d.build_floor3d(
        doc,
        WallsFloorExtras.model_validate({"slab": None, "openings": [entry]}),
        props_by_key={},
        overrides=NO_LEVELS,
        project_slab=None,
        hole_decisions={},
        door_zones=[],
    )
    assert sheet.openings[0].status == "no_data"
    assert sheet.openings[0].center == doc.openings[0].center
    assert sheet.openings[0].adjacent_ids == ["c1"]
    assert sheet.summary.door_count == 0 and not sheet.counted_doors
    assert detail.walls[0].shell == doc.constructions[0].polygon.shell
    assert (detail.walls[0].z_top_mm is None) == (missing == "floor")
    assert not detail.lintels and not detail.doors
    assert sheet.constructions[0].computed.volume_m3 is None
    assert not sheet.totals


@pytest.mark.parametrize("host", ["a", "b"])
@pytest.mark.parametrize("kind", ["door", "gap"])
@pytest.mark.parametrize("second", [2700, 2699, 188])
def test_jamb_step_not_decided_by_host(host: str, kind: str, second: int) -> None:
    entry = with_lintel(opening("d", host, kind=kind))
    entry["adjacent_ids"] = ["b", "a"]
    entry["leaf"] = entry["lintel"] if kind == "door" else None
    if kind == "gap":
        entry.update(opening_height_mm=2100, status="no_data")
    doc = document([construction("a"), construction("b")], [entry])
    props = {
        key: (CadConstructionProps(height_override_mm=h), False)
        for key, h in (("a", 2700), ("b", second))
    }
    sheet = calc.compute_sheet(doc, props, NO_LEVELS)
    detail = cad_floor3d.build_floor3d(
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
    assert decisions.heights == {"a": 2700, "b": second}
    assert [w.z_top_mm for w in detail.walls] == [2700, second]
    assert [w.computed.height_mm for w in sheet.constructions] == [2700, second]
    assert ("d" in decisions.skipped_openings) == (second != 2700)
    assert len(detail.lintels) == int(second == 2700)
    assert len(sheet.counted_doors) == len(detail.doors) == int(second == 2700 and kind == "door")
    assert not sheet.openings[0].marker_row_gap
    assert sum(t.volume_m3 or 0 for t in sheet.totals) == pytest.approx(
        (2700 + second) / 1000 + (0.12 if second == 2700 else 0)
    )


@pytest.mark.parametrize("end", [0, 600, 2000])
def test_corner_is_not_a_wet_face(end: int) -> None:
    wet = calc.PartitionZone(
        "room_apartment", "12", [[3040, -900], [6000, -900], [6000, end], [3040, end]], "wc"
    )
    piece = construction("a", nominal=80, axis=2000, area=160000)
    piece["polygon"]["shell"] = [[2960, 0], [3040, 0], [3040, 2000], [2960, 2000]]
    doc = document([piece], [opening("d", "a")])
    context = calc.PartitionContext([LEFT_LIVING, wet], HEIGHT)
    sheet = calc.compute_sheet(doc, {}, NO_LEVELS, partition=context)
    wall = sheet.constructions[0].computed
    if end == 2000:
        assert wall.height_basis == "bathroom_wall" and wall.height_mm == 2800
    else:
        assert wall.height_basis == "partition_unresolved"
        assert wall.height_mm is wall.volume_m3 is wall.wall_area_m2 is None
        assert not sheet.counted_doors
        assert not sheet.openings[0].marker_row_gap
        assert sheet.openings[0].center == doc.openings[0].center
        assert sheet.openings[0].width_mm == doc.openings[0].width_mm
        assert sheet.constructions[0].polygon == doc.constructions[0].polygon
        assert wall.length_m == 2


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("case", ["both", "partial", "one", "overlap", "skew", "axis", "hole"])
def test_short_wet_fragment(case: str, reverse: bool) -> None:
    piece = construction("a", nominal=80, axis=250 if case == "axis" else 150, area=12000)
    shell = [[2960, 0], [3040, 0], [3040, 120 if case == "skew" else 150], [2960, 150]]
    piece["polygon"]["shell"] = shell[::-1] if reverse else shell
    if case == "hole":
        piece["polygon"]["holes"] = [[[2990, 5], [3000, 5], [3000, 10]]]
    doc = document([piece])
    zones = [RIGHT_BATH]
    if case != "one":
        zones.append(LEFT_LIVING)
    if case == "overlap":
        zones.append(RIGHT_BATH)
    if case == "partial":
        zones[0] = calc.PartitionZone(
            "room_apartment", "12", [[3040, 0], [6000, 0], [6000, 100], [3040, 100]], "bath"
        )
    context = calc.PartitionContext(zones, HEIGHT)
    result = calc.compute_sheet(doc, {}, NO_LEVELS, partition=context)
    chosen = result.constructions[0].computed
    if case == "both":
        assert (chosen.height_basis, chosen.sources.height) == ("bathroom_wall", "assumption")
    else:
        assert chosen.height_mm is None and chosen.height_basis == "partition_unresolved"
    props = {"a": (CadConstructionProps(height_override_mm=2450), False)}
    wall = calc.compute_sheet(doc, props, NO_LEVELS, partition=context).constructions[0].computed
    assert (wall.height_mm, wall.sources.height) == (2450, "manual")
