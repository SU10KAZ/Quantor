"""КР13: контакт с перемычкой не задаёт длину верхнего откоса."""

from dataclasses import replace

import pytest

from app.contracts.cad_finishes import CadFinishSheetRead
from app.contracts.cad_zones import CadZoneRead
from app.services.cad_finish_edges import EdgeIndex, EdgeOpening, Ring
from app.services.cad_finishes import build_finish_sheet
from tests.test_cad_finish_edges import ROOM, door, norm, room_walls, room_zone, walls_input
from tests.test_cad_finishes import PAINT, PRIMER, SCREED, _template


def _sheet(
    zones: list[CadZoneRead],
    opening: EdgeOpening,
    *,
    include: bool = True,
    height: int | None = 2100,
) -> CadFinishSheetRead:
    template = _template(
        room_types=["living"],
        floor=[SCREED],
        walls=[PRIMER, {**PRIMER, "work": "Монолит", "bases": ["monolith"]}],
        ceiling=[PAINT],
    ).model_copy(update={"walls_include_reveals": include})
    return build_finish_sheet(
        revision_id=zones[0].revision_id,
        page_index=0,
        zones=zones,
        templates=[template],
        levels_wall_height_mm=2800,
        walls=walls_input(openings=[opening], door_height_mm=height),
    )


@pytest.mark.parametrize("reverse", [True, False])
def test_two_jambs_around_swing_use_width_once(reverse: bool) -> None:
    # Обход дуги между торцами; контакты разорваны и короче ширины перемычки.
    points = [*ROOM, (0, 1800), (600, 1650), (600, 1250), (0, 1100)]
    if reverse:
        points.reverse()
    opening = door()
    opening = replace(opening, lintel=[*opening.lintel[1:], *opening.lintel[:2]])
    edges = EdgeIndex(room_walls(), [opening]).link_ring(points)
    assert 0 < edges.door_mm[opening.id] < opening.width_mm
    zone = room_zone().model_copy(update={"points": [norm(*point) for point in points]})
    on = _sheet([zone], opening).zones[0]
    off = _sheet([zone], opening, include=False).zones[0]
    assert on.walls_breakdown.reveal_m == pytest.approx(5.1)
    assert on.walls_breakdown.reveal_area_m2 == pytest.approx(0.51)
    assert on.wall_area_m2 == off.wall_area_m2
    assert on.layers[0] == off.layers[0]
    assert on.layers[2:] == off.layers[2:]
    assert off.wall_area_m2 is not None
    assert on.layers[1].material_qty == pytest.approx((off.wall_area_m2 + 0.51) * 0.2 * 2)


def test_one_jamb_is_not_two_and_known_zone_is_kept_in_total() -> None:
    corner = room_zone().model_copy(
        update={"points": [norm(x, y) for x, y in [(0, 0), (4000, 0), (4000, 1100), (0, 1100)]]}
    )
    result = _sheet([corner, room_zone()], door())
    partial, full = result.zones
    assert partial.walls_breakdown.reveal_m is None
    assert partial.walls_breakdown.reveal_area_m2 is None
    assert partial.layers[1].area_m2 is None and partial.layers[1].material_qty is None
    assert partial.layers[2].material_qty is not None
    total = next(t for t in result.totals if t.work == PRIMER["work"])
    assert total.incomplete and total.unknown_zone_count == 1
    assert total.material_qty == full.layers[1].material_qty
    assert {w.code for w in result.warnings} == {"windows_not_detected"}
    assert _sheet([corner], door(), include=False).zones[0].layers[1].area_m2 is not None


@pytest.mark.parametrize("thickness", [None, 0, -50])
def test_missing_thickness_does_not_cancel_unrelated_base(thickness: int | None) -> None:
    row = _sheet([room_zone()], replace(door(), thickness_mm=thickness)).zones[0]
    assert row.walls_breakdown.reveal_m == pytest.approx(5.1)
    assert row.walls_breakdown.reveal_area_m2 is None
    assert row.layers[1].material_qty is None
    assert row.layers[2].area_m2 == pytest.approx(8.1 * 2.76)


def test_unknown_host_cannot_be_silently_excluded_from_restricted_layer() -> None:
    row = _sheet([room_zone()], replace(door(), host_base=None)).zones[0]
    assert row.layers[1].material_qty is not None
    assert row.layers[2].material_qty is None


@pytest.mark.parametrize("height", [None, 0])
def test_no_calibration_or_door_height_is_not_replaced(height: int | None) -> None:
    missing = room_zone(calibration_missing=True, area=None, perimeter=None)
    room = room_zone()
    result = _sheet([missing, room], door(), height=height)
    warnings = {w.code: w.zone_ids for w in result.warnings}
    assert warnings["door_height_missing"] == [room.id]
    assert warnings["calibration_missing"] == warnings["edges_unlinked"] == [missing.id]
    assert all(layer.area_m2 is None for layer in result.zones[0].layers)
    assert result.zones[1].layers[1].area_m2 is None
    assert result.zones[1].walls_breakdown.reveal_m is None


def test_duplicate_lintel_does_not_double_count_and_wrong_width_is_unknown() -> None:
    edges = EdgeIndex(room_walls(), [door(), door()]).link_ring(ROOM)
    assert edges.door_mm == {"d1": 900.0}
    assert edges.full_doors == {"d1"}
    row = _sheet([room_zone()], replace(door(), width_mm=1200)).zones[0]
    assert row.walls_breakdown.reveal_m is None
    assert row.layers[1].material_qty is None


def _room(points: Ring) -> CadZoneRead:
    return room_zone().model_copy(update={"points": [norm(*point) for point in points]})


@pytest.mark.parametrize("reverse", [False, True])
def test_direct_owner_beats_swing_on_same_side_only(reverse: bool) -> None:
    swing = [(0, 1000), (600, 1250), (600, 1650), (0, 1900)]
    rest = [*ROOM, *reversed(swing)]
    opposite = [(-200, 0), (-950, 0), (-950, 5000), (-200, 5000)]
    rings: list[Ring] = [swing, rest, opposite]
    if reverse:
        rings = [list(reversed(points)) for points in rings]
    zones = [_room(points) for points in rings]
    opening = door()
    if reverse:
        opening = replace(opening, lintel=list(reversed(opening.lintel)))
    result = _sheet(zones[::-1] if reverse else zones, opening)
    rows = {r.zone_id: r for r in result.zones}
    owner, other, neighbor = (rows[z.id] for z in zones)
    assert owner.walls_breakdown.door_m == pytest.approx(1.1)
    assert other.walls_breakdown.door_m == pytest.approx(0.2)
    for row in (owner, neighbor):
        assert row.walls_breakdown.reveal_m == pytest.approx(5.1)
        assert row.walls_breakdown.reveal_area_m2 == pytest.approx(0.51)
    assert other.walls_breakdown.reveal_m is None
    assert other.walls_breakdown.reveal_area_m2 is None
    assert other.layers[1].material_qty is None
    assert other.layers[2].material_qty is not None
    # Без прямого владельца обход дуги остаётся допустимым.
    alone = _sheet([zones[1]], opening).zones[0]
    assert alone.walls_breakdown.reveal_m == pytest.approx(5.1)


def test_equal_claims_do_not_depend_on_list_order() -> None:
    zones = [_room(ROOM), _room(list(reversed(ROOM)))]
    for row in _sheet(zones, door()).zones:
        assert row.walls_breakdown.reveal_m is None
        assert row.layers[1].material_qty is None
        assert row.layers[2].material_qty is not None


def test_rotated_door_keeps_two_independent_sides() -> None:
    def rotate(points: Ring) -> Ring:
        return [(0.6 * x - 0.8 * y, 0.8 * x + 0.6 * y) for x, y in points]

    opening = replace(door(), lintel=rotate(door().lintel))
    walls = [replace(w, rings=[rotate(r) for r in w.rings]) for w in room_walls()]
    near = rotate([(77, 0), (4000, 0), (4000, 5000), (77, 5000)])
    far = rotate([(-277, 0), (-950, 0), (-950, 5000), (-277, 5000)])
    linked = EdgeIndex(walls, [opening]).link_rooms([near, far])
    assert all(edges is not None and edges.full_doors == {"d1"} for edges in linked)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [False, True])
def test_offset_77_mm_is_within_tolerance_even_between_samples(reverse: bool, split: bool) -> None:
    points = [(77, 0), (4000, 0), (4000, 5000), (77, 5000)]
    if split:
        points.extend((77, y) for y in (1900, 1880, 1020, 1000))
    if reverse:
        points.reverse()
    row = _sheet([_room(points)], door()).zones[0]
    assert row.walls_breakdown.door_m == pytest.approx(0.9)
    assert row.walls_breakdown.reveal_m == pytest.approx(5.1)
    assert row.walls_breakdown.reveal_area_m2 == pytest.approx(0.51)


def _sloped(offset: int, split: int, *, one_corner: bool = False) -> Ring:
    # До первого дискретного отсчёта ребро уже успевает выйти из допуска 80 мм.
    points = [(offset, 0), (4000, 0), (4000, 5000), (offset, 5000), (offset, 1900)]
    if split:
        points.append((offset + split, 1900 - split))
    points.append((offset + 450, 1450))
    if split and not one_corner:
        points.append((offset + split, 1000 + split))
    points.append((offset + 100 if one_corner else offset, 1000))
    return points


@pytest.mark.parametrize("offset", [70, 77])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("split", [0, 2, 15, 103])
def test_short_sloped_contacts_on_both_sides(offset: int, reverse: bool, split: int) -> None:
    near = _sloped(offset, split)
    if reverse:
        near = list(reversed(near))
    far = [(-200 - x, y) for x, y in near]
    # Вторая комната должна остаться в пределах страницы синтетического кадра.
    far = [(max(-950, x), y) for x, y in far]
    result = _sheet([_room(near), _room(far)], door())
    for row in result.zones:
        assert row.walls_breakdown.reveal_m == pytest.approx(5.1)
        assert row.walls_breakdown.reveal_area_m2 == pytest.approx(0.51)
        assert row.layers[1].material_qty is not None
        if not split:
            assert row.walls_breakdown.door_m == 0
            assert row.walls_breakdown.door_over_area_m2 == 0
    assert not any(t.incomplete for t in result.totals)


@pytest.mark.parametrize("split", [0, 15])
def test_unsampled_corner_or_unknown_height_is_not_a_complete_zero(split: int) -> None:
    corner = _room(_sloped(77, split, one_corner=True))
    result = _sheet([corner], door())
    row = result.zones[0]
    assert row.walls_breakdown.reveal_m is None and row.layers[1].area_m2 is None
    assert row.layers[2].area_m2 is not None
    assert next(t for t in result.totals if t.work == PRIMER["work"]).incomplete
    unknown = _sheet([_room(_sloped(77, split))], door(), height=None)
    assert unknown.zones[0].walls_breakdown.reveal_m is None
    assert "door_height_missing" in {w.code for w in unknown.warnings}


@pytest.mark.parametrize("sloped", [False, True])
def test_rotated_reveal_contacts_do_not_depend_on_samples(sloped: bool) -> None:
    def rotate(points: Ring) -> Ring:
        return [(0.8 * x - 0.6 * y, 0.6 * x + 0.8 * y) for x, y in points]

    opening = replace(door(), lintel=rotate(door().lintel))
    index = EdgeIndex([], [opening])
    for split in (0, 1, 15, 405):
        points = _sloped(77, split)
        if not sloped:
            points = [(77 if x < 1000 else x, y) for x, y in points]
        near = rotate(points)
        far = rotate([(-200 - x, y) for x, y in reversed(points)])
        for ring in (near, far):
            for step in (17, 50, 2000):
                edges = index.link_ring(ring, step_mm=step)
                assert edges.reveal_contacts == edges.full_doors == {"d1"}
        assert all(e and e.full_doors == {"d1"} for e in index.link_rooms([near, far]))
