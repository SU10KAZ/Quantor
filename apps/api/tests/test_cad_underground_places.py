"""Подземная гидроизоляция (ADR-0073): стык листов, повторы места, пропуски контура."""

from __future__ import annotations

import cmath
import math
import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from app.contracts.cad_underground import CadUndergroundSettings
from app.services.cad_underground_sheet import INCOMPLETE
from app.services.cad_zones import PageScale
from tests.cad_underground_support import (
    OTHER,
    SCALE,
    SHEET,
    Metres,
    box,
    codes,
    facade,
    ledger,
    marks,
    norm,
    only,
    page_scale,
    part,
    settings,
    yard,
)

# Второй лист - в другом масштабе (200 на 200 м), повёрнут и сдвинут относительно первого.
SECOND = page_scale("200")
SECOND_M = 200.0
BOTH = {SHEET: SCALE, OTHER: SECOND}
TURN = cmath.exp(1j * math.radians(30))
SLAB = {"kind": "slab"}
EDGE = {"kind": "edge", "height_mm": 1000}


def there(points: Sequence[Metres]) -> list[Metres]:
    """Те же точки объекта на втором листе, м."""
    moved = [complex(x, y) * TURN + complex(70, 20) for x, y in points]
    return [(point.real, point.imag) for point in moved]


def joint(
    mode: str = "cut",
    *,
    at: float = 40,
    stretch: float = 1.0,
    length: float = 60,
    miss: float = 0.0,
) -> dict[str, Any]:
    """Стык по вертикали `x = at`; на первом листе считается то, что левее. `miss` - промах мимо
    второй точки на втором листе, м."""
    line = [(at, 5.0), (at, 5.0 + length)]
    far = there([line[0], (at + miss, 5 + length * stretch)])
    first: dict[str, Any] = {"revision_id": SHEET[0], "page_index": SHEET[1]}
    second: dict[str, Any] = {"revision_id": OTHER[0], "page_index": OTHER[1]}
    if mode == "separate":
        return {"mode": mode, "first": first, "second": second}
    first["line"], second["line"] = norm(line), norm(far, SECOND_M)
    keep = {"keep": norm([(at - 10, 30)])[0]} if mode == "cut" else {}
    return {"mode": mode, "first": first, "second": second, **keep}


def joined(*args: Any, **kwargs: Any) -> CadUndergroundSettings:
    return settings(joints=[joint(*args, **kwargs)])


def on_second(params: dict[str, Any], points: Sequence[Metres], **extra: Any) -> Any:
    return part(params, there(points), sheet=OTHER, scale=SECOND, sheet_m=SECOND_M, **extra)


# --------------------------------------------------------------------------- стык


def test_overlap_of_two_sheets_is_counted_once() -> None:
    # Плита 10..70, на листах - внахлёст: 10..50 и 30..70; стык - по 40.
    sheet = ledger(
        part(SLAB, box(10, 10, 50, 30)),
        on_second(SLAB, box(30, 10, 70, 30)),
        part(EDGE, [(10, 10), (50, 10)]),
        on_second(EDGE, [(30, 10), (70, 10)]),
        of=joined(),
        scales=BOTH,
    )
    left, right, first, second = sheet.parts
    assert left.area_m2 == pytest.approx(600) and left.cut_m2 == pytest.approx(200)
    assert right.area_m2 == pytest.approx(600) and right.cut_m2 == pytest.approx(200)
    assert first.length_m == pytest.approx(30) and first.cut_m == pytest.approx(10)
    assert second.length_m == pytest.approx(30) and second.area_m2 == pytest.approx(30)
    assert all(item.counted for item in sheet.parts)
    assert sheet.totals.accepted is not None
    assert sheet.totals.accepted.area_m2 == pytest.approx(1260)
    assert "joint_cut_lost" not in codes(sheet)


def test_heights_beyond_the_joint_keep_their_distance() -> None:
    # Земля падает по 40 м участка; счёт - только по 30..40 м от его начала.
    ground = facade(((0, 100_000), (40, 98_000)))
    wall = only(on_second(ground, [(10, 10), (50, 10)]), of=joined(), scales=BOTH)
    assert wall.length_m == pytest.approx(10)
    assert (wall.height_max_m, wall.height_min_m) == (pytest.approx(2.8), pytest.approx(2.3))
    assert wall.area_m2 == pytest.approx(25.5)


def test_part_wholly_beyond_the_joint_is_left_to_the_other_sheet() -> None:
    sheet = ledger(
        part(SLAB, box(45, 10, 60, 30)),
        part(EDGE, [(45, 10), (60, 10)]),
        of=joined(),
        scales=BOTH,
    )
    for item in sheet.parts:
        assert item.reasons == ["outside_joint"] and item.area_m2 is None


def test_two_sheets_without_a_joint_are_not_added() -> None:
    parts = (part(SLAB, box(10, 10, 40, 30)), on_second(SLAB, box(40, 10, 70, 30)))
    sheet = ledger(*parts, scales=BOTH)
    assert all(item.reasons == ["sheets_not_joined"] for item in sheet.parts)
    # Площадь видно, но в итог она не идёт, пока человек не сказал, как связаны листы.
    assert all(item.area_m2 == pytest.approx(600) for item in sheet.parts)
    assert sheet.totals.accepted is None and "sheets_not_joined" in codes(sheet)
    apart = ledger(*parts, of=joined("separate"), scales=BOTH)
    assert apart.totals.accepted is not None
    assert apart.totals.accepted.area_m2 == pytest.approx(1200)


def test_unreviewed_part_does_not_push_out_the_accepted_one() -> None:
    mine = part(SLAB, box(10, 10, 40, 30))
    sheet = ledger(mine, on_second(SLAB, box(40, 10, 70, 30), decision=None), scales=BOTH)
    assert sheet.parts[0].counted
    assert sheet.parts[1].reasons == ["sheets_not_joined"]


def test_different_kinds_may_live_on_unrelated_sheets() -> None:
    # Стены и края приняты и есть, но с плитой не связаны: проверить пропуски нельзя - «неполно».
    ring = [*box(10, 10, 40, 30), (10.0, 10.0)]
    sheet = ledger(
        part(SLAB, box(10, 10, 40, 30)),
        on_second(EDGE, ring),
        on_second(facade(), ring),
        scales=BOTH,
    )
    assert all(item.counted for item in sheet.parts)
    assert codes(sheet) == {"sheets_not_linked"} and sheet.incomplete


@pytest.mark.parametrize("scale", [None, SECOND])
def test_joint_that_does_not_fit_is_reported(scale: PageScale | None) -> None:
    parts = (part(SLAB, box(10, 10, 50, 30)), on_second(SLAB, box(30, 10, 70, 30)))
    scales = {SHEET: SCALE, OTHER: scale or PageScale(SECOND.geometry, None)}
    # Отрезок стыка на втором листе на 3 % длиннее либо лист не откалиброван.
    of = joined(stretch=1.0 if scale is None else 1.03)
    sheet = ledger(*parts, of=of, scales=scales)
    assert "joint_broken" in codes(sheet) and sheet.incomplete
    assert "sheets_not_joined" in sheet.parts[0].reasons
    assert "joint_broken" not in codes(ledger(*parts, of=joined(stretch=1.005), scales=BOTH))


def test_what_the_joint_cut_off_is_not_lost_silently() -> None:
    slab, edge = part(SLAB, box(10, 10, 50, 30)), part(EDGE, [(10, 10), (50, 10)])
    alone = ledger(slab, edge, of=joined(), scales=BOTH)
    (warning,) = [item for item in alone.warnings if item.code == "joint_cut_lost"]
    assert warning.value_m == pytest.approx(10) and warning.value_m2 == pytest.approx(200, rel=0.01)
    assert set(warning.part_ids) == {slab.id, edge.id} and alone.incomplete
    # Вид другой или часть снята - это не продолжение.
    for other in (
        on_second({"kind": "step", "height_mm": 1000}, [(40, 10), (70, 10)]),
        on_second(EDGE, [(40, 10), (70, 10)], decision="excluded"),
        on_second(EDGE, [(40, 30), (70, 30)]),
    ):
        assert "joint_cut_lost" in codes(ledger(edge, other, of=joined(), scales=BOTH))
    # Продолжение короче отрезанного: видно, сколько не хватает.
    short = on_second(EDGE, [(40, 10), (44, 10)])
    sheet = ledger(edge, short, of=joined(), scales=BOTH)
    (warning,) = [item for item in sheet.warnings if item.code == "joint_cut_lost"]
    assert warning.value_m == pytest.approx(6, abs=0.4)
    # Перешёл стык на полметра - неточность обводки, а не потеря.
    near = ledger(part(EDGE, [(10, 10), (40.5, 10)]), of=joined(), scales=BOTH)
    assert "joint_cut_lost" not in codes(near)


def _doored(points: Sequence[Metres], put: Any, doors: list[dict[str, Any]]) -> Any:
    return put(yard(doors=doors), points)


def test_door_of_a_cut_wall_is_taken_once() -> None:
    """Стена 10..70 проведена на обоих листах целиком; дверь 2 м - на 20-м метре объекта."""
    line = [(10.0, 10.0), (70.0, 10.0)]
    door = {"width_mm": 2000, "count": 1}
    unknown = ledger(
        _doored(line, part, [door]), _doored(line, on_second, [door]), of=joined(), scales=BOTH
    )
    assert [item.reasons for item in unknown.parts] == [["door_place_missing"]] * 2
    assert all(item.area_m2 is None for item in unknown.parts)

    placed = [door | {"at_mm": 10_000}]
    left, right = ledger(
        _doored(line, part, placed), _doored(line, on_second, placed), of=joined(), scales=BOTH
    ).parts
    assert left.doors_m2 == pytest.approx(0.6) and right.doors_m2 == 0
    assert left.area_m2 == pytest.approx(1.3 * 30 - 0.6)
    assert right.area_m2 == pytest.approx(1.3 * 30)
    # Дверь на самом стыке делится, а не вычитается дважды.
    split = [door | {"at_mm": 29_000}]
    halves = ledger(
        _doored(line, part, split), _doored(line, on_second, split), of=joined(), scales=BOTH
    ).parts
    assert [item.doors_m2 for item in halves] == [pytest.approx(0.3), pytest.approx(0.3)]


def test_doors_are_compared_with_what_the_joint_left() -> None:
    # Стена перешла стык на 0,2 м: место дверей не нужно, но ширина - от оставшегося метра.
    wall = part(yard(doors=[{"width_mm": 1100, "count": 1}]), [(39, 10), (40.2, 10)])
    assert only(wall, of=joined(), scales=BOTH).reasons == ["doors_too_wide"]


def test_short_joint_is_refused() -> None:
    sheet = ledger(
        part(SLAB, box(10, 10, 40, 30)),
        on_second(SLAB, box(40, 10, 70, 30)),
        of=joined(stretch=1.0, length=6),
        scales=BOTH,
    )
    assert "joint_short" in codes(sheet) and sheet.incomplete
    assert "sheets_not_joined" in sheet.parts[0].reasons


def test_points_in_the_reverse_order_are_noticed() -> None:
    turned = joint()
    turned["second"]["line"] = turned["second"]["line"][::-1]
    parts = (part(SLAB, box(10, 10, 50, 30)), on_second(SLAB, box(30, 10, 70, 30)))
    assert "joint_turned" in codes(ledger(*parts, of=settings(joints=[turned]), scales=BOTH))
    assert "joint_turned" not in codes(ledger(*parts, of=joined(), scales=BOTH))


def test_slopes_have_no_place_on_a_sheet() -> None:
    # Лист скосов - ссылка на источник: стык листов им не нужен.
    row = {"shape": "strip", "length_mm": 1000, "depth_mm": 500, "angle_deg": 90, "count": 1}
    slope = {"kind": "slope", "rows": [row]}
    sheet = ledger(*(replace(part(slope), sheet=sheet) for sheet in (SHEET, OTHER)), scales=BOTH)
    assert all(item.counted for item in sheet.parts)
    assert "sheets_not_joined" not in codes(sheet)


# --------------------------------------------------------------------------- повторы места


def test_same_place_twice_leaves_the_choice_to_a_person() -> None:
    for params, first, second in (
        (SLAB, box(10, 10, 40, 30), box(35, 10, 60, 30)),
        (EDGE, [(10, 10), (40, 10)], [(60, 10.1), (30, 10.1)]),
    ):
        twice = (part(params, first), part(params, second))
        sheet = ledger(*twice)
        assert [item.reasons for item in sheet.parts] == [["parts_overlap"]] * 2
        assert sheet.parts[0].overlaps_with == [twice[1].id]
        assert sheet.totals.accepted is None and "parts_overlap" in codes(sheet)
        kept = ledger(twice[0], part(params, second, decision="excluded"))
        assert kept.parts[0].counted and kept.parts[1].reasons == []


def test_same_place_is_found_across_sheets() -> None:
    first, second = part(EDGE, [(10, 10), (30, 10)]), on_second(EDGE, [(10, 10), (30, 10)])
    sheet = ledger(first, second, of=joined("overlay"), scales=BOTH)
    assert [item.reasons for item in sheet.parts] == [["parts_overlap"]] * 2
    # Наложение листов ничего не режет.
    assert sheet.parts[0].cut_m is None


def test_repeat_is_found_far_from_the_joint() -> None:
    """Промах в 0,2 м на отрезке 12 м разводит листы на метр в 60 м от стыка."""
    of = joined("overlay", at=5, length=12, miss=0.2)
    line = [(66.0, 10.0), (66.0, 40.0)]
    sheet = ledger(part(EDGE, line), on_second(EDGE, line), of=of, scales=BOTH)
    assert [item.reasons for item in sheet.parts] == [["parts_overlap"]] * 2
    # Рядом со стыком и на одном листе допуск прежний: метр - это другое место.
    for first, second in (
        (part(EDGE, [(6, 8), (6, 14)]), on_second(EDGE, [(7, 8), (7, 14)])),
        (part(EDGE, line), part(EDGE, [(67, 10), (67, 40)])),
    ):
        assert all(item.counted for item in ledger(first, second, of=of, scales=BOTH).parts)


def test_nearly_parallel_repeat_is_found() -> None:
    # К концу участки разошлись на 0,6 м, но первые 15 м - одно место.
    first, second = part(EDGE, [(10, 10), (40, 10)]), part(EDGE, [(10, 10), (40, 10.6)])
    assert [item.reasons for item in ledger(first, second).parts] == [["parts_overlap"]] * 2


def test_small_overlap_of_slabs_is_shown() -> None:
    # 1 % плиты: на одном листе - повтор, на разных - неточность стыка, но не молча.
    first, second = box(10, 10, 40, 30), box(39.7, 10, 70, 30)
    same = ledger(part(SLAB, first), part(SLAB, second))
    assert [item.reasons for item in same.parts] == [["parts_overlap"]] * 2
    apart = ledger(part(SLAB, first), on_second(SLAB, second), of=joined("overlay"), scales=BOTH)
    assert all(item.counted for item in apart.parts)
    (warning,) = [item for item in apart.warnings if item.code == "slabs_overlap_slightly"]
    assert warning.value_m2 == pytest.approx(6, rel=0.05) and len(warning.part_ids) == 2


def test_walls_one_above_the_other_are_two_places() -> None:
    line = [(10.0, 10.0), (30.0, 10.0)]
    wall = {"kind": "wall", "location": "yard"}
    lower = part(wall | {"top": marks((0, -2000))}, line)
    upper = part(wall | {"bottom_mm": -2000, "top": marks((0, -500))}, line)
    sheet = ledger(lower, upper)
    assert all(item.counted for item in sheet.parts)
    assert sheet.totals.accepted is not None
    assert sheet.totals.accepted.area_m2 == pytest.approx(20 * 3.5)
    # Полметра общей высоты - уже повтор.
    deeper = part(wall | {"bottom_mm": -2500, "top": marks((0, -500))}, line)
    assert [item.reasons for item in ledger(lower, deeper).parts] == [["parts_overlap"]] * 2


@pytest.mark.parametrize("kind", ["slab", "edge", "wall"])
def test_hundred_detailed_parts_are_fast(kind: str) -> None:
    """100 частей по 100 точек вокруг одного места; раньше - около минуты."""
    params = {"slab": SLAB, "edge": EDGE, "wall": facade()}[kind]

    def circle(radius: float) -> list[Metres]:
        turns = [2 * math.pi * number / 100 for number in range(100)]
        return [(50 + radius * math.cos(at), 50 + radius * math.sin(at)) for at in turns]

    apart = [part(params, circle(20 + number * 0.25)) for number in range(100)]
    alike = [part(params, circle(30)) for _ in range(100)]
    started = time.process_time()
    ledger(*apart)
    assert ledger(*alike).totals.left_out == 100
    # Запас на медленную машину: каждая из двух ведомостей считается меньше секунды.
    assert time.process_time() - started < 10


def test_touching_parts_are_not_the_same_place() -> None:
    sheet = ledger(
        part(SLAB, box(10, 10, 40, 30)),
        part(SLAB, box(40, 10, 60, 30)),
        part(EDGE, [(10, 10), (40, 10)]),
        part(EDGE, [(39.5, 10), (60, 10)]),
        part(EDGE, [(60, 10), (60, 30)]),
    )
    assert all(item.counted for item in sheet.parts)


# --------------------------------------------------------------------------- дворы и кровля


def test_yard_wall_starts_where_the_wall_below_ends() -> None:
    line = [(10.0, 10.0), (30.0, 10.0)]
    # Стена под двором - до -1,5 (низ стены двора) либо до -1,0: полметра посчитаны дважды.
    for top, area in ((-1500, None), (-1000, 10)):
        below = part({"kind": "wall", "location": "yard", "top": marks((0, top))}, line)
        above = part(yard(), [(30.0, 10.1), (10.0, 10.1)])
        sheet = ledger(below, above)
        found = {item.code: item for item in sheet.warnings}
        assert all(item.counted for item in sheet.parts)
        if area is None:
            assert "yard_wall_overlaps_wall" not in found
        else:
            warning = found["yard_wall_overlaps_wall"]
            assert warning.value_m2 == pytest.approx(area)
            assert set(warning.part_ids) == {below.id, above.id}
            # Площадь в итоге дважды: такая ведомость не полна.
            assert warning.code in INCOMPLETE and sheet.incomplete


def test_roof_upstand_is_reported_only_next_to_yard_walls() -> None:
    wall = part(yard(), [(10, 10), (30, 10)])
    sheet = ledger(wall, roof_upstands=["Ковёр"])
    (warning,) = [item for item in sheet.warnings if item.code == "roof_upstand"]
    assert warning.names == ["Ковёр"] and warning.part_ids == [wall.id]
    assert "roof_upstand" not in codes(ledger(part(EDGE, [(1, 1), (5, 1)]), roof_upstands=["К"]))


# --------------------------------------------------------------------------- пропуски


def test_gap_along_the_slab_contour_is_measured() -> None:
    slab = part(SLAB, box(10, 10, 40, 30))
    ring = [*box(10, 10, 40, 30), (10.0, 10.0)]
    whole = ledger(slab, part(EDGE, ring), part(facade(), ring))
    assert whole.warnings == [] and not whole.incomplete
    # Без нижней стороны (30 м) и куска стены в 1 м: короткий пропуск - это выступ.
    open_ring = [(10.0, 30.0), (10.0, 10.0), (40.0, 10.0), (40.0, 30.0)]
    wall = [(11.5, 30.0), (10.0, 30.0), (10.0, 10.0), (40.0, 10.0), (40.0, 30.0), (12.5, 30.0)]
    sheet = ledger(slab, part(EDGE, open_ring), part(facade(), wall))
    found = {item.code: item.value_m for item in sheet.warnings}
    # Край у углов «дотягивается» на 0,3 м только вдоль своей стороны.
    assert found == {"edges_gap": pytest.approx(30, abs=0.7)}
    assert sheet.incomplete


def test_slab_without_walls_and_walls_without_a_slab() -> None:
    bare = ledger(part(SLAB, box(10, 10, 40, 30)))
    found = {item.code: item.value_m for item in bare.warnings}
    assert found == {"walls_gap": pytest.approx(100), "edges_gap": pytest.approx(100)}
    assert codes(ledger(part(facade(), [(10, 10), (40, 10)]))) == {"slab_missing"}


def test_part_without_a_line_does_not_switch_the_check_off() -> None:
    slab = part(SLAB, box(10, 10, 40, 30))
    ring = [*box(10, 10, 40, 30), (10.0, 10.0)]
    # Стена на листе без масштаба и край целиком за стыком ничего не закрывают.
    blind = PageScale(SCALE.geometry, None)
    idle = part(facade(), ring, sheet=OTHER)
    found = {
        item.code: item.value_m
        for item in ledger(
            slab,
            idle,
            part(EDGE, [(45, 10), (60, 10)]),
            of=joined(),
            scales={SHEET: SCALE, OTHER: blind},
        ).warnings
    }
    # Правая сторона лежит на стыке: стены там нет и не нужно.
    assert found["walls_gap"] == pytest.approx(80) and found["edges_gap"] == pytest.approx(80)
    # «Не считать» пропуск не закрывает.
    sheet = ledger(slab, part(EDGE, ring), part(facade(), ring, decision="excluded"))
    assert codes(sheet) == {"walls_gap"}


def test_contour_along_the_joint_needs_no_wall() -> None:
    left = [(40.0, 10.0), (10.0, 10.0), (10.0, 30.0), (40.0, 30.0)]
    right = [(40.0, 10.0), (70.0, 10.0), (70.0, 30.0), (40.0, 30.0)]
    parts = [part(SLAB, box(10, 10, 40, 30)), on_second(SLAB, box(40, 10, 70, 30))]
    for params in (EDGE, facade()):
        parts += [part(params, left), on_second(params, right)]
    sheet = ledger(*parts, of=joined(), scales=BOTH)
    assert sheet.warnings == []
    assert sheet.totals.accepted is not None and sheet.totals.accepted.parts == 6
