"""Синтетическая сверка ВОР по этажам и элементам модели здания (ADR-0081)."""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import (
    CadBuilding3dDoorRead,
    CadBuilding3dLiftShaftRead,
    CadBuilding3dStairFlightRead,
    CadBuilding3dStairLandingRead,
    CadBuilding3dStairRead,
)
from app.contracts.cad_vor import GROUP_KEY_PATTERN
from app.contracts.vor_fill import VorObjectRead
from app.models import CadVorDocument, CadVorItem, CadVorLink
from app.services import cad_vor, vor_fill
from app.services.vor_fill_ar_elements import (
    ArElements,
    DoorSpec,
    FloorSlab,
    build_ar_elements,
    legacy_alias_keys,
    on_overview,
    spec_hash12,
)
from app.services.vor_fill_kr_monolith import (
    KrElement,
    KrSheet,
    arbitrate_kr_ar,
    build_kr_monolith,
    dedupe_typical_floors,
)
from tests.test_vor_fill import group, item, link, opening, quantity, zone

_EXTENDED_KEYS = (
    "kr|beam|300x600|n",
    "lift_door|abcd12345678|900x2100",
    "lift_shaft|abcd12345678|2000x2500",
    "stair_flight|AR|1000|10|rc",
    "stair_landing|AR|150|rc",
)


def test_group_key_pattern_accepts_canonical_door_and_extended_keys() -> None:
    digest, _ = spec_hash12("D1", 1, None, None, None)
    assert len(digest) == 12
    for key in (f"door|{digest}|900x2100", *_EXTENDED_KEYS):
        assert re.fullmatch(GROUP_KEY_PATTERN, key), key
    assert not re.fullmatch(GROUP_KEY_PATTERN, f"door|{digest}0|900x2100")


def _source(page: int, *floors: int) -> vor_fill.SheetSource:
    return vor_fill.SheetSource(
        f"План {page}",
        uuid.UUID(int=2),
        page,
        1,
        floors=len(floors),
        revision_id=uuid.UUID(int=1),
        levels=tuple((f, str(f)) for f in floors),
    )


def _find(objects: list[VorObjectRead], prefix: str) -> VorObjectRead:
    (obj,) = [o for o in objects if o.group_key.startswith(prefix + "|")]
    return obj


def _door(oid: str, *, lift: bool = False) -> CadBuilding3dDoorRead:
    return CadBuilding3dDoorRead(
        opening_id=oid,
        kind="lift_door" if lift else "door",
        shell=[],
        z_bottom_mm=0,
        z_top_mm=2100,
        width_mm=900,
        opening_height_mm=2100,
    )


def test_lift_gap_survives_without_height_and_one_opening_has_one_owner() -> None:
    source = _source(0, 7)
    sheet = vor_fill.SheetObjects(
        source,
        [],
        [
            opening("gap", id="a", status="no_data"),
            opening("door", id="b"),
            opening("door", id="c"),
            opening("gap", id="other"),
        ],
        2200,
    )
    ar = ArElements(
        "A",
        7,
        source,
        doors=[_door("b", lift=True), _door("b")],
        lift_gap_ids=frozenset({"a"}),
    )
    objects = vor_fill.build_objects([sheet], [], ar_elements=[ar])
    regular = _find(objects, "door")
    lifts = [o for o in objects if o.kind == "lift"]
    assert {c.element_id for c in regular.contributions} == {"c"}
    assert {c.element_id for o in lifts for c in o.contributions} == {"a", "b"}
    assert sum(o.trace_count for o in objects) == 3
    known = next(o for o in lifts if o.group_key.endswith("900x2100"))
    assert {q.unit: q.value for q in known.quantities} == {"pcs": 1, "m2": 1.89}
    missing = next(o for o in lifts if o.group_key.endswith("900xn"))
    assert quantity(missing, "pcs") == 1
    assert quantity(missing, "m2") is None
    assert missing.incomplete and "missing_height" in missing.completeness_flags
    assert "key_fallback_block_name" in missing.completeness_flags


def test_shaft_is_counted_once_across_floors_and_has_no_concrete() -> None:
    shaft = CadBuilding3dLiftShaftRead(
        shaft_id="lift-shaft:A:z0:10:20",
        zone_shell=[[0, 0], [2000, 0], [2000, 2500], [0, 2500]],
        z_bottom_mm=-1000,
        z_top_mm=6000,
        enclosing_wall_ids=["wall"],
    )
    floors = [ArElements("A", n, _source(n, n), shafts=[shaft]) for n in (1, 2)]
    (obj,) = build_ar_elements(floors)
    assert obj.group_key.startswith("lift_shaft|") and obj.group_key.endswith("|2000x2500")
    assert {q.unit: q.value for q in obj.quantities} == {"pcs": 1, "m": 7}
    assert {q.unit for c in obj.contributions for q in c.quantities} == {"pcs", "m"}
    unknown = shaft.model_copy(update={"z_bottom_mm": None})
    (partial,) = build_ar_elements([replace(floors[0], shafts=[unknown])])
    assert quantity(partial, "m") is None and partial.incomplete


def _stair(thickness: float | None = 150) -> CadBuilding3dStairRead:
    return CadBuilding3dStairRead(
        stair_id="s",
        from_storey_key="A:z0",
        to_storey_key="A:z1500",
        z_bottom_mm=0,
        z_top_mm=1500,
        slab_opening_verified=True,
        accepted=True,
        resolution_source="confirmed",
        flights=[
            CadBuilding3dStairFlightRead(
                flight_id="lower",
                role="lower",
                start_xy_mm=[0, 0],
                end_xy_mm=[2000, 0],
                z_bottom_mm=0,
                z_top_mm=1500,
                width_mm=1000,
                riser_count=10,
                tread_count=10,
                thickness_mm=thickness,
                resolution_source="confirmed",
            )
        ],
        landings=[
            CadBuilding3dStairLandingRead(
                landing_id="platform",
                shell_mm=[[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
                z_top_mm=1500,
                thickness_mm=thickness,
                resolution_source="confirmed",
            )
        ],
    )


def test_flight_uses_stepped_section_and_unknown_thickness_has_no_volume() -> None:
    ar = ArElements("A", 1, _source(0, 1), stairs=[_stair()], stair_material="rc")
    objects = build_ar_elements([ar])
    flight = _find(objects, "stair_flight")
    assert flight.group_key == "stair_flight|AR|1000|10|rc"
    assert {q.unit: q.value for q in flight.quantities} == {
        "m3": 0.525,
        "m2": 2,
        "pcs": 1,
        "m": 2.5,
    }
    landing = _find(objects, "stair_landing")
    assert landing.group_key == "stair_landing|AR|150|rc"
    assert {q.unit: q.value for q in landing.quantities} == {"m3": 0.15, "m2": 1, "pcs": 1}
    for obj in build_ar_elements([replace(ar, stairs=[_stair(None)])]):
        assert obj.incomplete and "missing_thickness" in obj.completeness_flags
        assert quantity(obj, "m3") is None


@pytest.mark.parametrize("width", [0, -1, math.nan, math.inf])
def test_invalid_flight_width_preserves_only_count_and_length(width: float) -> None:
    stair = _stair()
    stair.flights[0].width_mm = width
    ar = ArElements("A", 1, _source(0, 1), stairs=[stair])
    objects = build_ar_elements([ar])
    flight = _find(objects, "stair_flight")
    assert flight.group_key == "stair_flight|AR|n|10|n"
    assert flight.incomplete and "missing_thickness" in flight.contributions[0].completeness_flags
    assert {q.unit: q.value for q in flight.quantities} == {"pcs": 1, "m": 2.5}
    assert not _find(objects, "stair_landing").incomplete


@pytest.mark.parametrize("thickness", [0, -1, math.nan, math.inf])
def test_invalid_kr_thickness_uses_unknown_key(thickness: float) -> None:
    wall = KrElement("w", "wall", thickness, 3)
    (obj,) = build_kr_monolith([KrSheet("A", (1,), [wall])])
    assert obj.group_key == "kr|wall|n|n"
    assert obj.incomplete and "missing_thickness" in obj.contributions[0].completeness_flags
    assert quantity(obj, "m3") == 3


@pytest.mark.parametrize("volume", [-1, math.nan, math.inf])
def test_invalid_kr_volume_is_omitted_without_losing_other_quantities(volume: float) -> None:
    wall = KrElement("w", "wall", 200, volume, area_m2=5, length_m=0)
    (obj,) = build_kr_monolith([KrSheet("A", (1,), [wall])])
    assert obj.incomplete and "missing_height" in obj.contributions[0].completeness_flags
    assert {q.unit: q.value for q in obj.quantities} == {"m2": 5, "m": 0}


@pytest.mark.parametrize(("width", "clash"), [(9, False), (10, False), (11, True)])
def test_landing_overlap_threshold_in_square_metres(width: int, clash: bool) -> None:
    x = 1000 - width
    shell = ((x, 0), (2000, 0), (2000, 1000), (x, 1000))
    slab = KrElement("slab", "floor_slab", 200, 1, shell_mm=shell)
    objects = vor_fill.build_objects(
        [],
        [],
        ar_elements=[ArElements("A", 1, _source(0, 1), stairs=[_stair()])],
        kr_sheets=[KrSheet("A", (1,), [slab])],
        floor_statuses={("A", 1): "kr_confirmed"},
    )
    landing = _find(objects, "stair_landing")
    assert ("open_clash_critical" in landing.completeness_flags) is clash
    assert ("open_clash_critical" in landing.contributions[0].completeness_flags) is clash
    assert (landing.verification_status == "clash_open") is clash
    assert landing.incomplete is clash
    assert not _find(objects, "stair_flight").incomplete


def test_landing_inside_hole_and_slabs_of_other_floors_do_not_clash() -> None:
    ar = ArElements("A", 1, _source(0, 1), stairs=[_stair()])
    outer = ((-500, -500), (1500, -500), (1500, 1500), (-500, 1500))
    hole = ((-10, -10), (1010, -10), (1010, 1010), (-10, 1010))
    slabs = [FloorSlab("A", 1, outer, [hole]), FloorSlab("B", 1, outer), FloorSlab("A", 2, outer)]
    assert not _find(build_ar_elements([ar], slabs=slabs), "stair_landing").incomplete


def test_rotated_landing_at_threshold_far_from_origin() -> None:
    cosine, sine = math.cos(5), math.sin(5)

    def rectangle(x0: int) -> list[list[float]]:
        return [
            [1e7 + x * cosine - y * sine, 1e7 + x * sine + y * cosine]
            for x in (x0, x0 + 1000)
            for y in ((0, 1000) if x == x0 else (1000, 0))
        ]

    stair = _stair()
    stair.landings[0].shell_mm = rectangle(0)
    ar = ArElements("A", 1, _source(0, 1), stairs=[stair])
    slab = FloorSlab("A", 1, rectangle(990))
    assert not _find(build_ar_elements([ar], slabs=[slab]), "stair_landing").incomplete


def test_overview_exclusions_and_equal_ids_across_plans() -> None:
    part = ArElements("A", 1, _source(1, 1), stairs=[_stair()], doors=[_door("a")])
    whole = replace(part, source=_source(2, 1), doors=[_door("a"), _door("b"), _door("c")])
    objects = build_ar_elements([on_overview(whole, ["b"]), part])
    assert quantity(_find(objects, "door"), "pcs") == 2
    assert quantity(_find(objects, "stair_flight"), "pcs") == 1
    assert quantity(_find(objects, "stair_landing"), "pcs") == 1


def test_confirmed_kr_only_suppresses_ar_concrete() -> None:
    source = _source(0, 7)
    sheet = vor_fill.SheetObjects(
        source, [group("monolith_wall"), group("masonry")], [opening()], 2100
    )
    finish = vor_fill.FinishObjects(source, [zone("room_mop", [("floor", "Слой", None, 5)])])
    kr = KrSheet("A", (7,), [KrElement("w", "wall", 200, 12, "B25")])
    objects = vor_fill.build_objects(
        [sheet],
        [finish],
        kr_sheets=[kr],
        ar_buildings={source: "A"},
        floor_statuses={("A", 7): "kr_confirmed"},
    )
    concrete = _find(objects, "kr")
    assert concrete.group_key == "kr|wall|200|B25"
    assert concrete.kr_ar_status == "kr_confirmed" and concrete.discipline == "KR"
    assert quantity(concrete, "m3") == 12
    suppressed = _find(objects, "monolith_wall")
    assert suppressed.kr_ar_status == "ar_suppressed_by_kr"
    assert quantity(suppressed, "m3") == 0
    assert all(q.value == 0 for q in suppressed.sources[0].floors[0].quantities)
    assert quantity(_find(objects, "masonry"), "m3") == 10
    assert quantity(_find(objects, "door"), "pcs") == 1
    assert quantity(_find(objects, "finish"), "m2") == 5


def test_view_identity_does_not_depend_on_the_source_label() -> None:
    source = replace(_source(0, 7), levels=())
    sheet = vor_fill.SheetObjects(source, [group("monolith_wall")], [opening(id="x")], 2100)
    ar = ArElements("A", 7, replace(source, label="Вид"), doors=[_door("x", lift=True)])
    objects = vor_fill.build_objects(
        [sheet],
        [],
        ar_elements=[ar],
        kr_sheets=[KrSheet("A", (7,), [KrElement("w", "wall", 200, 12)])],
        floor_statuses={("A", 7): "kr_confirmed"},
    )
    assert not any(obj.kind == "door" for obj in objects)
    assert quantity(_find(objects, "lift_door"), "pcs") == 1
    assert _find(objects, "monolith_wall").kr_ar_status == "ar_suppressed_by_kr"


def test_per_building_and_floor_arbitration_preserves_ar_only_in_a_mixed_group() -> None:
    first, second = _source(0, 6, 7), _source(1, 7)
    sheets = [vor_fill.SheetObjects(s, [group("floor_slab")], [], None) for s in (first, second)]
    kr = KrSheet("A", (6, 7), [KrElement("slab", "floor_slab", 220, 9)])
    objects = vor_fill.build_objects(
        sheets,
        [],
        kr_sheets=[kr],
        ar_buildings={first: "A", second: "B"},
        floor_statuses={("A", 6): "ar_only", ("A", 7): "kr_confirmed"},
    )
    assert quantity(_find(objects, "kr"), "m3") == 9
    ar = _find(objects, "floor_slab")
    assert quantity(ar, "m3") == 20
    assert [c.source_authority for c in ar.contributions] == [
        "ar_only",
        "ar_suppressed_by_kr",
        "ar_only",
    ]


def test_ar_only_keeps_the_original_amount_even_without_a_sheet_breakdown() -> None:
    source = replace(_source(0, 2), levels=())
    sheet = vor_fill.SheetObjects(source, [group("monolith_wall")], [], None)
    (obj,) = vor_fill.build_objects([sheet], [], floor_statuses={("A", 2): "ar_only"})
    assert obj.kr_ar_status == "ar_only"
    assert quantity(obj, "m3") == 10 and not obj.incomplete


def test_conflict_holds_both_sources_and_blocks_difference() -> None:
    source = _source(0, 7)
    sheet = vor_fill.SheetObjects(source, [group("monolith_column")], [], None)
    kr = KrSheet("A", (7,), [KrElement("c", "column", "300x400", 3)])
    objects = vor_fill.build_objects(
        [sheet],
        [],
        kr_sheets=[kr],
        ar_buildings={source: "A"},
        floor_statuses={("A", 7): "conflict_hold"},
    )
    assert len(objects) == 2
    for obj in objects:
        assert obj.kr_ar_status == "conflict_hold"
        assert obj.verification_status == "hold_do_not_guess"
        assert {"kr_ar_conflict", "hold_do_not_guess"}.issubset(obj.completeness_flags)
        assert not obj.quantities and not obj.contributions[0].quantities
    row = item("Бетон", "м3", 10)
    (comparison,) = vor_fill.compare(
        [link(o.group_key, row) for o in objects], {o.group_key: o for o in objects}
    )
    assert comparison.quantor_quantity is None and comparison.difference is None
    assert comparison.incomplete and "kr_ar_conflict" in comparison.completeness_flags


def test_typical_sheet_subtracts_the_exact_individual_floor_in_either_order() -> None:
    floors = tuple(range(5, 13))
    typical = KrSheet("A", floors, [KrElement("t", "floor_slab", 200, 2)])
    individual = KrSheet("A", (7,), [KrElement("i", "floor_slab", 200, 3)])
    for sheets in ([typical, individual], [individual, typical]):
        assert dedupe_typical_floors(sheets)[1].floors == (5, 6, 8, 9, 10, 11, 12)
        (obj,) = build_kr_monolith(sheets)
        assert obj.trace_count == 8 and quantity(obj, "m3") == 17
        assert [p.element_id for p in obj.contributions if p.storey_floor == 7] == ["i"]
        assert not arbitrate_kr_ar([obj], {})


def test_spec_ignores_block_rename_and_ambiguous_alias_is_not_guessed() -> None:
    old = spec_hash12(" Д-1 ", 1, "EI60", "Сталь", "block1")
    assert old == spec_hash12("д-1", 1, "ei60", "сталь", "block2")
    assert old[1] == "spec" and len(old[0]) == 12
    assert old != spec_hash12("Д-1", 2, "EI60", "Сталь", "block1")
    assert spec_hash12(None, None, None, None, "block")[1] == "block_name_fallback"
    specs = {"a": DoorSpec("D1", block_name="same"), "b": DoorSpec("D2", block_name="same")}
    ar = ArElements("A", 1, _source(0, 1), doors=[_door("a"), _door("b")], door_specs=specs)
    assert not legacy_alias_keys([ar])


async def test_carry_links_merges_aliases_once_and_keeps_extended_prefixes() -> None:
    source = _source(0, 1)
    door = opening(id="a", block_name="Block")
    sheet = vor_fill.SheetObjects(source, [], [door], 2100)
    ar = ArElements("A", 1, source, door_specs={"a": DoorSpec(type_mark="D1")})
    (legacy,) = vor_fill.build_objects([sheet], [])
    assert [legacy] == vor_fill.build_objects([sheet], [], ar_elements=(), kr_sheets=())
    (canonical,) = vor_fill.build_objects([sheet], [], ar_elements=[ar])
    aliases = legacy_alias_keys([ar], [sheet])
    assert aliases == {legacy.group_key: canonical.group_key}
    assert len(canonical.group_key.split("|")[1]) == 12
    previous, document = CadVorDocument(id=uuid.uuid4()), CadVorDocument(id=uuid.uuid4())
    before, after = [
        CadVorItem(id=uuid.uuid4(), document_id=doc.id, name="Дверь", unit="шт")
        for doc in (previous, document)
    ]
    keys = [canonical.group_key, *_EXTENDED_KEYS]
    session = AsyncMock(spec=AsyncSession)
    result = MagicMock()
    result.tuples.return_value.all.return_value = [
        (CadVorLink(group_key=key), before) for key in [legacy.group_key, *keys]
    ]
    session.execute.return_value = result
    session.scalars.return_value = [before, after]
    report = await cad_vor.carry_links(
        session, previous=previous, document=document, legacy_alias_map=aliases
    )
    assert report.carried == len(keys) and not report.lost
    inserted = session.execute.await_args.args[1]
    assert [row["group_key"] for row in inserted] == keys
    assert all(row["vor_item_id"] == after.id for row in inserted)
