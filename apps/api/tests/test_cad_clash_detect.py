"""Коллизии АР и КР на синтетических планах, включая точные границы допусков."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from math import inf, nan, sqrt
from uuid import UUID

import pytest

from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_clashes import (
    Box,
    ClashItemRead,
    ClashReportRead,
    ClashSeverity,
    HoldReason,
    RegistrationStatus,
)
from app.contracts.cad_clashes import ClashType as Kind
from app.models import Project
from app.services import cad_clash_report, monolith_compare
from app.services.cad_clash_detect import detect_clashes
from app.services.cad_clash_detect_ar import FloorElements, Opening, Shaft, Stair
from app.services.cad_sheet_axes import SheetView, Tear
from app.services.monolith_compare import ArSheet, Fit
from app.services.monolith_kr_views import Beam
from app.services.monolith_pairs import ArFloor, KrView
from tests.conftest import FakeObjectStorage
from tests.monolith_source_fixtures import (
    CORE,
    WALLS,
    X_AXES,
    Y_AXES,
    _pt,
    ar_floor,
    ar_sheet,
    kr_page,
    kr_views,
    ring,
    shifted,
)
from tests.test_cad_building3d_shafts import _level

PROJECT = UUID(int=17)
HOLE: Box = (2000, 2000, 4000, 4000)
DOOR: Box = (5000, 0, 6000, 200)
GUID = "2" + "a_$" * 7


def _views(hole: Box | None = None, beam: Box | None = None) -> list[KrView]:
    page = kr_page()
    if hole:
        page["elements"][-1]["polygons_pt"][0].append(_pt(hole))
    if beam:
        page["elements"].append(
            {
                "id": "b1",
                "class": "beam",
                "polygons_pt": [[_pt(beam)]],
                "details": {"bottom_mm": 11500, "global_id": GUID},
            }
        )
    return kr_views(page)


def _run(
    data: FloorElements | None = None,
    *,
    floor: ArFloor | None = None,
    views: list[KrView] | None = None,
) -> ClashReportRead:
    floor = floor or ar_floor(level_mm=12000)
    return detect_clashes(
        PROJECT,
        [floor],
        _views() if views is None else views,
        track_c={floor.key: data} if data else None,
    )


def _items(report: ClashReportRead, kind: Kind) -> list[ClashItemRead]:
    assert not report.holds
    return [row for row in report.clashes if row.clash_type == kind]


def test_concrete_all_spots_and_both_sheet_projections() -> None:
    extra = tuple((x, 4000, x + 100, 4050) for x in range(1000, 8000, 1000))
    sheet = replace(
        ar_sheet(WALLS + CORE + extra + ((9000, 4000, 9100, 4040),)),
        to_sheet_pt=lambda p: (p[0] / 10, 1000 - p[1] / 10),
    )
    rows = _items(_run(floor=ar_floor(sheet)), Kind.MONOLITH_CONCRETE_OFFSET)
    assert len(rows) == 7
    first = rows[0]
    assert first.bbox_mm == (1000, 4000, 1100, 4050)
    assert first.area_m2 == pytest.approx(0.005)
    assert first.ar_bbox_pt == (100, 595, 110, 600)
    assert first.kr_bbox_pt == pytest.approx((510, 459.5, 511, 460))
    assert first.registration_status == RegistrationStatus.PROVEN
    assert first.clash_id.startswith("CL-") and first.recommendation
    close = kr_views(kr_page(uprights=WALLS + shifted(CORE, 50)))
    assert not _items(_run(views=close), Kind.MONOLITH_CONCRETE_OFFSET)


def test_masonry_concrete_individual_and_total_limits() -> None:
    def hits(count: int, width: int) -> list[ClashItemRead]:
        walls = tuple((x, 0, x + width, 100) for x in range(1000, 1000 + 500 * count, 500))
        floor = ar_floor(ar_sheet(masonry=walls))
        return _items(_run(floor=floor), Kind.MASONRY_IN_KR_CONCRETE)

    assert not hits(1, 190)
    assert hits(1, 200)[0].area_m2 == pytest.approx(0.02)
    assert not hits(9, 100)
    assert hits(10, 100)[0].area_m2 == pytest.approx(0.1)


def test_masonry_support_respects_holes_beams_and_edge() -> None:
    def hits(wall: Box, beam: bool = False) -> list[ClashItemRead]:
        floor = ar_floor(ar_sheet(masonry=(wall,)))
        report = _run(floor=floor, views=_views(HOLE, wall if beam else None))
        return _items(report, Kind.MASONRY_UNSUPPORTED)

    assert not hits((1800, 2200, 2050, 2700))
    assert not hits((1800, 2200, 2060, 2600))
    assert hits((1800, 2200, 2060, 2700))[0].severity == ClashSeverity.MAJOR
    assert hits((1800, 2200, 2150, 2700))[0].severity == ClashSeverity.BLOCKER
    wall = (2100, 2200, 2200, 2400)
    assert hits(wall)[0].severity == ClashSeverity.BLOCKER
    assert not hits(wall, beam=True)


def test_every_displaced_axis_after_independent_registration() -> None:
    extra = X_AXES | {"3.5": 32000.0, "3.6": 40000.0}
    floor = ar_floor(ar_sheet(axes=(extra, Y_AXES)))
    moved = extra | {"3.4": 24200.0, "3.5": 32100.0}
    report = _run(floor=floor, views=kr_views(kr_page(axes=(moved, Y_AXES))))
    rows = _items(report, Kind.AXIS_OFFSET)
    assert [(r.axes_label, r.severity) for r in rows] == [("3.4", "blocker"), ("3.5", "major")]
    # Общий сдвиг листа не даёт коллизии.
    axes = ({name: x + 25 for name, x in X_AXES.items()}, Y_AXES)
    assert not _items(_run(views=kr_views(kr_page(axes=axes))), Kind.AXIS_OFFSET)


def test_levels_thickness_and_dates() -> None:
    kind = Kind.LEVEL_OR_SLAB_THICKNESS_MISMATCH
    cases = [(12100, 200, "major"), (12101, 200, "blocker"), (12000, 206, "major")]
    for level, mm, severity in cases:
        report = _run(floor=ar_floor(ar_sheet(slab_mm=mm), level_mm=level))
        assert _items(report, kind)[0].severity == severity
    fine = _run(floor=ar_floor(ar_sheet(slab_mm=205), level_mm=12050))
    assert not _items(fine, kind)
    assert not _items(fine, Kind.KR_OLDER_THAN_AR)
    old = _run(views=kr_views(kr_page(), dated=(2025, 12)))
    assert _items(old, Kind.KR_OLDER_THAN_AR)[0].severity == "info"


def test_same_center_has_distinct_fingerprints() -> None:
    x, y = X_AXES | {"3.5": 12000.0}, Y_AXES | {"3.Г": 24000.0}
    moved = (x | {"3.5": 12100.0}, y | {"3.Б": 8100.0})
    sheet = ar_sheet(axes=(x, y), slab_mm=210)
    outer = [ring(HOLE), ring((2200, 2200, 3800, 3800))]
    floor = ar_floor(replace(sheet, monolith=(*sheet.monolith, outer)))
    views = kr_views(kr_page(uprights=(*WALLS, *CORE, (2500, 2500, 3500, 3500)), axes=moved))
    report = _run(FloorElements(stairs=(Stair([ring(HOLE)], 1900),)), floor=floor, views=views)
    for kind in (
        Kind.MONOLITH_CONCRETE_OFFSET,
        Kind.AXIS_OFFSET,
        Kind.STAIR_OPENING_MISMATCH,
        Kind.LEVEL_OR_SLAB_THICKNESS_MISMATCH,
    ):
        a, b = _items(report, kind)
        assert (a.cx_mm, a.cy_mm) == pytest.approx((b.cx_mm, b.cy_mm))
        assert a.clash_fingerprint != b.clash_fingerprint


def _door(box: Box = DOOR) -> Opening:
    return Opening([ring(box)], 1000, 2100, 12000, 14100, GUID)


@pytest.mark.parametrize(
    ("depth", "width", "hit"), [(50, 500, False), (60, 80, False), (60, 100, True)]
)
def test_door_concrete_depth_area_and_guid(depth: int, width: int, hit: bool) -> None:
    door = _door((5000, 0, 5000 + width, depth))
    rows = _items(_run(FloorElements((door,))), Kind.DOOR_IN_KR_CONCRETE)
    assert bool(rows) == hit
    if hit:
        assert rows[0].global_id_ar == GUID and rows[0].severity == "blocker"
        for bad in ("bogus", "4" + "a" * 21, "0" + "a" * 20 + "!", None):
            invalid = replace(door, global_id=bad)
            assert _run(FloorElements((invalid,))).clashes[0].global_id_ar is None


def test_door_pair_centroid_width_and_height() -> None:
    kind = Kind.DOOR_OPENING_MISMATCH
    other = replace(_door(), width_mm=1050, height_mm=2130)

    def check(opening: Opening, dx: int) -> list[ClashItemRead]:
        shape = [ring(shifted((DOOR,), dx)[0])]
        return _items(_run(FloorElements((_door(),), (replace(opening, shape=shape),))), kind)

    assert not check(other, 0)
    assert check(replace(other, width_mm=949), 150)[0].severity == "major"
    assert check(replace(other, height_mm=2131), 0)[0].measured_value == 31
    assert not check(replace(other, width_mm=900), 151)


def test_beam_clearance_and_slab_soffit() -> None:
    data = FloorElements((_door(),), (_door(),), soffit_mm=14100)
    for bottom in (11500, 12000):
        support = replace(data, beams=(Beam([ring(DOOR)], bottom),))
        floor = _run(support, views=_views(beam=DOOR))
        assert not _items(floor, Kind.DOOR_OPENING_MISMATCH)
        assert not _items(floor, Kind.OPENING_LEVEL_MISMATCH)
    clear = _run(replace(data, beams=(Beam([ring(DOOR)], 14100),)))
    assert not _items(clear, Kind.DOOR_OPENING_MISMATCH)
    assert not _items(clear, Kind.OPENING_LEVEL_MISMATCH)
    low = _run(replace(data, beams=(Beam([ring(DOOR)], 14000, GUID),)), views=_views(beam=DOOR))
    (beam,) = _items(low, Kind.DOOR_OPENING_MISMATCH)
    assert beam.severity == "blocker" and beam.global_id_kr == GUID
    assert _items(low, Kind.OPENING_LEVEL_MISMATCH)[0].measured_value == 100
    slight = _run(replace(data, beams=(Beam([ring(DOOR)], 14001),)))
    assert _items(slight, Kind.DOOR_OPENING_MISMATCH)[0].severity == "major"
    soffit = _run(replace(data, soffit_mm=14099))
    assert _items(soffit, Kind.OPENING_LEVEL_MISMATCH)[0].measured_value == 1


def test_one_decision_per_door_and_type_keeps_all_causes() -> None:
    kr = replace(_door(), width_mm=850, height_mm=1900, head_mm=13900)
    report = _run(FloorElements((_door(),), (kr,), beams=(Beam([ring(DOOR)], 14000),)))
    (item,) = _items(report, Kind.DOOR_OPENING_MISMATCH)
    assert item.severity == "blocker" and item.measured_value == 100
    assert all(label in item.description for label in ("Ширина", "Высота", "Балка"))
    assert len({row.clash_fingerprint for row in report.clashes}) == len(report.clashes)


@pytest.mark.parametrize(("sill", "head", "hit"), [(30, -30, False), (-31, 0, True), (0, 31, True)])
def test_window_opening_levels(sill: int, head: int, hit: bool) -> None:
    window = replace(_door(), door=False)
    other = replace(window, sill_mm=12000 + sill, head_mm=14100 + head)
    report = _run(FloorElements((window,), (other,)))
    assert bool(_items(report, Kind.OPENING_LEVEL_MISMATCH)) == hit
    assert not _items(report, Kind.DOOR_IN_KR_CONCRETE)


def _shaft(box: Box = HOLE, missing: tuple[str, ...] = ()) -> FloorElements:
    return FloorElements(shafts=(Shaft("lift", [ring(box)], missing),))


def test_shaft_cutout_blockage_and_edge() -> None:
    kind = Kind.SHAFT_BLOCKED_BY_SLAB
    assert not _items(_run(_shaft(), views=_views(HOLE)), kind)
    assert _items(_run(_shaft()), kind)[0].severity == "blocker"
    assert not _items(_run(_shaft((2000, 2000, 2100, 2100))), kind)
    assert _items(_run(_shaft((2000, 2000, 2110, 2100))), kind)
    wider = (1949, 2000, 4000, 4000)
    assert _items(_run(_shaft(), views=_views(wider)), kind)[0].measured_value == 51


def test_rotated_overlap_and_cutout_normal() -> None:
    def rotated(box: Box, cx: float, cy: float) -> list[tuple[float, float]]:
        return [(cx + (x - y) / sqrt(2), cy + (x + y) / sqrt(2)) for x, y in ring(box)]

    for width in (30, 50, 60):
        shape = [rotated((-100, -width / 2, 100, width / 2), 5500, 100)]
        door = replace(_door(), shape=shape)
        rows = _items(_run(FloorElements((door,))), Kind.DOOR_IN_KR_CONCRETE)
        assert bool(rows) == (width > 50)
    shaft = Shaft("lift", [rotated((-500, -500, 500, 500), 3000, 3000)])
    wider = rotated((-560, -500, 500, 500), 3000, 3000)
    hole = [[500 + x / 100, 500 - y / 100] for x, y in wider]
    page = kr_page()
    page["elements"][-1]["polygons_pt"][0].append([*hole, hole[0]])
    report = _run(FloorElements(shafts=(shaft,)), views=kr_views(page))
    (hit,) = _items(report, Kind.SHAFT_BLOCKED_BY_SLAB)
    # Seat.ring округляет вершины КР до целых миллиметров.
    assert hit.measured_value == pytest.approx(60, abs=1) and hit.severity == "blocker"


def test_missing_storey_is_not_a_missing_cutout() -> None:
    kind = Kind.SHAFT_VERTICAL_DISCONTINUITY
    gap = "a:gap:z12000..z18000"
    report = _run(_shaft(missing=(gap,)), views=_views(HOLE))
    assert not _items(report, kind) and report.summary.by_type[kind] is None
    skips = [s for s in report.skipped_checks if s.clash_type == kind]
    assert len(skips) == 1 and skips[0].reason == "SKIPPED_NO_INPUT" and gap in skips[0].detail
    assert _items(_run(_shaft(missing=(gap, "a:z12000"))), kind)


def test_adjacent_shaft_overlap_edge_and_missing_openings() -> None:
    kind = Kind.SHAFT_VERTICAL_DISCONTINUITY

    def check(dx: int, width: int) -> list[ClashItemRead]:
        lower = ar_floor(level_mm=12000)
        upper = replace(lower, number=6, key="f2", level_mm=15000, label="6 эт.")
        box = (2000.0, 2000.0, 2000.0 + width, 4000.0)
        report = detect_clashes(
            PROJECT,
            [upper, lower],
            kr_views(kr_page(levels=(12000, 15000), floors=(5, 6))),
            track_c={"f1": _shaft(box), "f2": _shaft(shifted((box,), dx)[0])},
        )
        return _items(report, kind)

    assert not check(50, 1000)
    assert check(50, 900)[0].severity == "blocker"
    assert check(51, 2000)
    assert _items(_run(_shaft(missing=("a:z12000",))), kind)


def test_stair_clearance_and_opening() -> None:
    def check(dx: int, clearance: int) -> list[ClashItemRead]:
        shape = [ring(shifted((HOLE,), dx)[0])]
        report = _run(FloorElements(stairs=(Stair(shape, clearance),)), views=_views(HOLE))
        return _items(report, Kind.STAIR_OPENING_MISMATCH)

    assert not check(50, 2000)
    assert check(60, 2000)[0].severity == "blocker"
    assert check(0, 1999)[0].severity == "major"


def _held(report: ClashReportRead, reason: HoldReason) -> None:
    assert not report.clashes and report.summary.confirmed is None
    assert reason in {hold.reason for hold in report.holds}
    assert all(h.registration_status == "HOLD_DO_NOT_GUESS" for h in report.holds)
    assert all(count is None for count in report.summary.by_type.values())


def test_pair_failures_suppress_even_date_and_level_clashes() -> None:
    floor = ar_floor(dated=(2027, 1))
    _held(_run(floor=replace(floor, axes_confirmed=False)), HoldReason.AXES_UNCONFIRMED_AR)
    _held(_run(views=kr_views(kr_page(confirmed=False))), HoldReason.AXES_UNCONFIRMED_KR)
    _held(_run(floor=replace(floor, level_mm=None)), HoldReason.LEVEL_MISSING_AR)
    _held(_run(views=kr_views(kr_page(levels=()))), HoldReason.LEVEL_MISSING_KR)
    partial = HoldReason.PARTIAL_SHEET_COVERAGE
    _held(_run(floor=ar_floor(ar_sheet(slab=None))), partial)
    _held(_run(floor=ar_floor(ar_sheet(slab_mm=None))), partial)
    _held(_run(views=kr_views(kr_page(plate=None))), partial)
    _held(_run(views=kr_views(kr_page(plate_mm=None))), partial)
    unread = replace(_views()[0], view=None, levels_mm=())
    _held(_run(views=[unread]), HoldReason.UNREAD_KR_SHEET_OR_VOLUME)
    _held(_run(views=[]), HoldReason.UNREAD_KR_SHEET_OR_VOLUME)
    twin = ar_floor(ar_sheet(key="b"), key="f2", group_key="b")
    report = detect_clashes(PROJECT, [floor, twin], _views())
    _held(report, HoldReason.TWIN_SECTION_AMBIGUOUS)


def test_tear_holds_entire_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    original = monolith_compare.fit

    def torn(ar: ArSheet, view: SheetView) -> Fit:
        found = original(ar, view)
        tear = Tear((1, 0), 100, 200, (500, 0), ("1",))
        return replace(found, seat=replace(found.seat, tear=tear))

    monkeypatch.setattr(monolith_compare, "fit", torn)
    _held(_run(FloorElements((_door(),))), HoldReason.SHEET_TEAR_AMBIGUOUS)


def test_bad_extent_cancels_findings_for_the_whole_floor() -> None:
    invalid = _door((900000, 0, 901000, 200))
    report = _run(FloorElements((_door(), invalid)), floor=ar_floor(dated=(2027, 1)))
    _held(report, HoldReason.INVALID_PLAN_EXTENT)


def test_unread_volume_and_conflicting_floor_are_distinguished() -> None:
    floor = ar_floor()
    without_number = replace(_views()[0], floors=(), hints=())
    report = detect_clashes(PROJECT, [floor], [without_number], unread_volumes=("v",))
    _held(report, HoldReason.UNREAD_KR_SHEET_OR_VOLUME)
    _held(_run(floor=replace(floor, number=6)), HoldReason.FLOOR_IDENTITY_CONFLICT)


def test_skipped_types_are_visible_in_summary_and_details() -> None:
    report = _run()
    assert len(report.summary.by_type) == len(Kind) == 12
    absent = {row.clash_type for row in report.skipped_checks}
    assert absent == set(list(Kind)[6:])
    assert all(row.reason == "SKIPPED_NO_INPUT" and row.detail for row in report.skipped_checks)
    assert all(report.summary.by_type[k] is None for k in absent)
    data = FloorElements((replace(_door(), head_mm=None),), (_door(),))
    skips = _run(data).skipped_checks
    assert any(s.clash_type == Kind.DOOR_OPENING_MISMATCH and "балки" in s.detail for s in skips)
    assert any(s.clash_type == Kind.OPENING_LEVEL_MISMATCH for s in skips)


def test_excluded_door_is_reported_alongside_valid_door() -> None:
    floor = _level(4)
    floor.doors[1].excluded_reason = "no_gap"
    building = CadBuilding3dRead(units="mm", floors=[floor], groups=[], warnings=[])
    elements = cad_clash_report._elements(building, floor)
    assert len(elements.openings) == 1
    report = _run(elements)
    assert _items(report, Kind.DOOR_IN_KR_CONCRETE)
    skips = [s for s in report.skipped_checks if s.clash_type == Kind.DOOR_IN_KR_CONCRETE]
    assert len(skips) == 1 and skips[0].reason == "SKIPPED_NO_INPUT"


def test_nonfinite_values_are_not_measurements() -> None:
    door = replace(_door(), width_mm=inf, sill_mm=nan, head_mm=-inf)
    data = FloorElements((door,), (_door(),), stairs=(Stair([ring(HOLE)], nan),), soffit_mm=inf)
    report = _run(data, views=_views(HOLE))
    skipped = {s.clash_type for s in report.skipped_checks if s.reason == "SKIPPED_NO_INPUT"}
    for kind in (
        Kind.DOOR_OPENING_MISMATCH,
        Kind.OPENING_LEVEL_MISMATCH,
        Kind.STAIR_OPENING_MISMATCH,
    ):
        assert not _items(report, kind)
        assert kind in skipped


def test_fingerprint_survives_jitter_and_changes_with_either_revision() -> None:
    def fingerprint(dx: int, ar: int = 1, kr: int = 2) -> str:
        door = _door(shifted((DOOR,), dx)[0])
        floor = ar_floor(level_mm=12000, revision_id=UUID(int=ar))
        views = [replace(_views()[0], revision_id=UUID(int=kr))]
        report = _run(FloorElements((door,)), floor=floor, views=views)
        (row,) = _items(report, Kind.DOOR_IN_KR_CONCRETE)
        return row.clash_fingerprint

    first = fingerprint(0)
    assert len(first) == 24 and first == fingerprint(10)
    assert first != fingerprint(0, ar=3)
    assert first != fingerprint(0, kr=4)


async def test_stored_roundtrip_and_changed_inputs(fake_storage: FakeObjectStorage) -> None:
    report = _run(FloorElements((_door(),)))
    report.computed_at = datetime(2026, 12, 31, tzinfo=UTC)
    report.inputs.input_counts = [3, 1]
    data = cad_clash_report.serialize_report(report)
    assert cad_clash_report.deserialize_report(data) == report
    assert cad_clash_report.deserialize_report(b"bad") is None
    assert cad_clash_report.deserialize_report(data.replace(b'"version":1', b'"version":2')) is None
    project = Project(id=PROJECT, workspace_id=UUID(int=42))
    assert await cad_clash_report.load(fake_storage, project) is None
    await cad_clash_report.save(fake_storage, project, report)
    stored = await cad_clash_report.load(fake_storage, project)
    assert stored is not None and stored == report
    assert stored.stored_version == 1 and not stored.stale and not stored.submission_ready
    assert not cad_clash_report.is_stale(stored, [3, 1])
    assert cad_clash_report.is_stale(stored, [2, 1])
    assert cad_clash_report.is_stale(stored, [3, 1, 0])
