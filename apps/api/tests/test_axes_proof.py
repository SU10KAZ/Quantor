"""Признак «место доказано подтверждёнными осями» (`confirmed`, cad_walls v1.37): посадку он не
меняет, а `True` даёт только когда сошлись три оси в каждом из двух направлений и вся цепочка."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Collection
from typing import Any

import pytest

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dPlacement
from app.services import axes_proof
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_grid as grid
from app.services import model_sheets as ms
from tests.test_cad_building3d import FRAME, axes_block, built

X = {"1": 1000.0, "2": 5000.0, "3": 9000.0, "4": 14000.0}
Y = {"А": 2000.0, "Б": 8000.0, "В": 11000.0}
ALL = (*X, *Y)
# Здания тестов стоят одно над другим: на одной отметке это были бы близнецы.
UP = 60000


def marked(
    vertical: dict[str, float], horizontal: dict[str, float], doubt: Collection[str] | None = ()
) -> dict[str, Any]:
    """Блок `axes`; оси `doubt` не подтверждены, `None` - поля `confirmed` нет (старый файл)."""
    block = axes_block(vertical, horizontal)
    if doubt is not None:
        for item in block["items"]:
            item["confirmed"] = item["label"] not in doubt
    return block


def moved(
    source: dict[str, float], by: float, wrong: Collection[str] = (), off: float = 700.0
) -> dict[str, float]:
    """Оси со сдвигом; у `wrong` кружок отодвинут от оси ещё на `off`."""
    return {k: v + by + (off if k in wrong else 0.0) for k, v in source.items()}


def section(number: str, by: float = 0.0) -> tuple[dict[str, float], dict[str, float]]:
    return (
        {f"{number}.{k}": v + by for k, v in X.items()},
        {f"{number}.{k}": v for k, v in Y.items()},
    )


def floor_of(*blocks: dict[str, Any]) -> CadBuilding3dFloorRead:
    """Последний лист здания, совмещённый с первым (эталоном)."""
    return stack_of(*(built(axes=b, order=i) for i, b in enumerate(blocks)))[0][-1]


def stack_of(
    *items: b3d.BuiltFloor, model: int | None = None
) -> tuple[list[CadBuilding3dFloorRead], dict[str, b3d.GroupPlacement]]:
    floors = b3d.align_floors(items)
    placements = b3d.place_site(items, floors)
    if model is not None:
        placements, floors = grid.place_and_align_by_grid(items, floors, placements, model)
    marked_floors, marked_placements = axes_proof.mark(items, floors, placements)
    # признак ничего не двигает
    for before, after in zip(floors, marked_floors, strict=True):
        assert after.model_copy(update={"alignment_axes_confirmed": None}) == before
    for key, placement in placements.items():
        assert dataclasses.replace(marked_placements[key], axes_confirmed=None) == placement
    return marked_floors, marked_placements


# --------------------------------------------------------------------------- этаж к эталону


@pytest.mark.parametrize(
    ("ours", "expected"),
    [
        (marked(X, Y), True),
        (marked(moved(X, 0, ["4"]), Y, ["4"]), False),  # разошлась неподтверждённая: противоречие
        (marked({**X, "4": X["4"] + 20.0}, Y, ["4"]), True),
        (marked(moved(X, 0, ["4"]), Y), False),  # разошлась подтверждённая, посадка её отбросила
        (marked({**X, "4": X["4"] + 5.0}, Y), True),
        (marked({**X, "4": X["4"] + 26.0}, Y), False),  # посадка её взяла: допуск там 150 мм
        (marked(X, Y, ["В"]), False),  # в одном направлении только две
        (marked(X, Y, ALL), False),
        (marked(X, Y, None), None),
    ],
)
def test_floor_is_proven_by_three_confirmed_axes_each_way(
    ours: dict[str, Any], expected: bool | None
) -> None:
    floor = floor_of(marked(X, Y), ours)
    assert floor.alignment == "axes" and floor.offset_mm == (0.0, 0.0)
    assert floor.alignment_axes_confirmed is expected


def test_flag_missing_on_the_reference_or_on_one_axis_is_unknown() -> None:
    assert floor_of(marked(X, Y, None), marked(X, Y)).alignment_axes_confirmed is None
    partly = marked(X, Y)
    del partly["items"][0]["confirmed"]
    assert floor_of(marked(X, Y), partly).alignment_axes_confirmed is None


def test_different_confirmed_marks_keep_the_place_and_are_not_a_proof() -> None:
    floor = floor_of(marked(X, Y, ["3", "4"]), marked(moved(X, 400.0), Y, ["1", "2"]))
    assert floor.alignment == "axes" and floor.offset_mm == (-400.0, 0.0)
    assert floor.alignment_axes_confirmed is False


@pytest.mark.parametrize("doubt", [(), ("В",), None])
def test_reference_is_proven_only_by_enough_axes_of_its_own(doubt: Collection[str] | None) -> None:
    (floor,), placements = stack_of(built(axes=marked(X, Y, doubt)))
    expected = None if doubt is None else not doubt
    assert floor.alignment == "reference" and floor.alignment_axes_confirmed is expected
    assert [p.axes_confirmed for p in placements.values()] == [expected]


def test_turned_sheet_is_checked_in_its_turned_place() -> None:
    # лист повёрнут на 90°: x эталона = y листа, y эталона = -x листа
    for wrong, expected in (((), True), (("Б",), False)):
        back = {k: -v for k, v in moved(Y, 0, wrong).items()}
        items = [built(axes=marked(X, Y)), built(axes=marked(back, X), order=1)]
        # контур листа вместе с осями не повёрнут: без габарита он в посадке не участвует
        items = [
            dataclasses.replace(i, floor=i.floor.model_copy(update={"bbox": None})) for i in items
        ]
        floor = stack_of(*items)[0][1]
        assert floor.alignment == "axes" and floor.rotation_deg != 0.0
        assert floor.alignment_axes_confirmed is expected


def test_place_given_by_ai_coordination_is_unknown() -> None:
    items = [built(axes=marked(X, Y)), built(axes=marked(X, Y), order=1)]
    floors = b3d.align_floors(items)
    floors[1] = floors[1].model_copy(update={"alignment_source": "ai_coordination"})
    result, _placements = axes_proof.mark(items, floors, {})
    assert [f.alignment_axes_confirmed for f in result] == [True, None]


# --------------------------------------------------------------------------- прямые


def _line(label: str, angle: float, at: float) -> axes_proof.Line:
    a = math.radians(angle)
    x, y = -at * math.sin(a), at * math.cos(a)
    return axes_proof.Line(label, (x, y), (x + math.cos(a), y + math.sin(a)))


def _family(tag: str, angle: float, count: int = 3, step: float = 6000.0) -> list[axes_proof.Line]:
    return [_line(f"{tag}{i}", angle, i * step) for i in range(count)]


def _flat(lines: list[axes_proof.Line], size: float = 20000.0) -> axes_proof.Plan:
    return axes_proof.plan(lines, (0.0, 0.0, size, size))


def test_close_slanted_families_are_one_direction() -> None:
    first = _family("а", 63.4)
    for turn, expected in ((0.4, False), (15.0, False), (25.0, True), (90.0, True)):
        lines = [*first, *_family("б", 63.4 + turn)]
        assert axes_proof.proven(_flat(lines), _flat(lines)) is expected


def test_marks_on_one_line_are_one_axis() -> None:
    lines = [*_family("а", 90.0), *_family("б", 0.0, 2)]
    twice = [*lines, _line("бб1", 0.0, 6045.0)]
    assert axes_proof.proven(_flat(twice), _flat(twice)) is False
    # сами себе марки не противоречат, а сбитая вторая марка видна
    enough = [*twice, _line("б2", 0.0, 12000.0)]
    assert axes_proof.proven(_flat(enough), _flat(enough)) is True
    off = [_line("бб1", 0.0, 6025.0) if a.label == "бб1" else a for a in enough]
    assert axes_proof.proven(_flat(off), _flat(enough)) is False
    third = [*lines, _line("б2", 0.0, 12000.0)]
    assert axes_proof.proven(_flat(third), _flat(third)) is True


def test_mark_with_another_direction_is_a_contradiction() -> None:
    base = [*_family("а", 90.0), *_family("б", 0.0), _line("в", 0.0, 20000.0)]
    ours = [*base[:-1], _line("в", 90.0, 20000.0)]
    assert axes_proof.proven(_flat(ours), _flat(base)) is False


@pytest.mark.parametrize(("confirmed", "expected"), [(True, True), (False, False)])
def test_bubble_of_a_cut_is_not_an_axis_only_when_the_axis_itself_agrees(
    confirmed: bool, expected: bool
) -> None:
    """Кружок «б1» под сечением прочитан осью поперёк; сама «б1» на листе есть."""
    base = [*_family("а", 90.0, 4), *_family("б", 0.0, 4)]
    cut = dataclasses.replace(_line("б1", 90.0, -9000.0), confirmed=False)
    own = [dataclasses.replace(a, confirmed=confirmed or a.label != "б1") for a in base]
    assert axes_proof.proven(_flat([*own, cut]), _flat(base)) is expected
    assert axes_proof.proven(_flat(base), _flat([*own, cut])) is expected
    both = [*base, _line("б1", 90.0, -9000.0)]
    assert axes_proof.proven(_flat(both), _flat(base)) is False
    assert axes_proof.proven(_flat(base), _flat(both)) is False
    alone = [a for a in own if a.label != "б1"]
    assert axes_proof.proven(_flat([*alone, cut]), _flat(base)) is False


@pytest.mark.parametrize(("angle", "expected"), [(1.5, False), (19.0, False), (21.0, True)])
def test_bubble_at_a_small_angle_is_a_contradiction(angle: float, expected: bool) -> None:
    base = [*_family("а", 90.0, 4), *_family("б", 0.0, 4)]
    cut = dataclasses.replace(_line("б1", angle, 6000.0), confirmed=False)
    assert axes_proof.proven(_flat([*base, cut]), _flat(base)) is expected


# --------------------------------------------------------------------------- край плана


@pytest.mark.parametrize(
    ("scale", "far", "expected"), [(1.004, True, False), (1.004, False, True), (1.0, True, True)]
)
def test_short_base_does_not_hold_a_long_plan(scale: float, far: bool, expected: bool) -> None:
    """Три оси на 4 м при 4 ‰ сходятся в 8 мм, а на 80 м лист уходит на 320 мм."""
    v = {"1": 0.0, "2": 2000.0, "3": 4000.0} | ({"4": 40000.0, "5": 80000.0} if far else {})
    h = {"А": 0.0, "Б": 2000.0, "В": 4000.0} | ({"Г": 60000.0} if far else {})
    # дальние оси на втором листе называются иначе: место между ними никто не сверяет
    other = {"4": "7", "5": "8", "Г": "Ж"}
    ours = [{other.get(k, k): x * scale for k, x in rows.items()} for rows in (v, h)]
    lines = [axes_proof.sheet_lines({"axes": marked(*rows)}) for rows in ((v, h), ours)]
    base, mine = (axes_proof.plan(own or (), None) for own in lines)
    assert axes_proof.proven(mine, base) is expected
    if far:
        floor = floor_of(marked(v, h), marked(*ours))
        assert floor.alignment == "axes" and floor.alignment_axes_confirmed is expected


def test_edge_of_the_plan_is_the_walls_too() -> None:
    lines = [*_family("а", 90.0, 3, 2000.0), *_family("б", 0.0, 3, 2000.0)]
    ours = [a.moved(lambda x, y: (x * 1.004, y * 1.004)) for a in lines]
    for size, expected in ((4000.0, True), (80000.0, False)):
        assert axes_proof.proven(_flat(ours, size), _flat(lines, 4000.0)) is expected
        # велик план опоры, а не ставимый: на своём краю лист держится
        assert axes_proof.proven(_flat(ours, 4000.0), _flat(lines, size)) is True


def test_small_section_on_a_long_common_plan_is_proven() -> None:
    """Секция 13 × 9 м с неточностью чертежа в 5 мм стоит на общем плане 189 м."""
    (v, h), far = section("15"), {"20.1": 100000.0, "20.2": 189000.0}
    items = [
        built(corps="1", section=None, axes=marked({**v, **far}, {**h, "20.А": 126000.0})),
        built(
            corps="2",
            section=None,
            axes=marked({**v, "15.4": v["15.4"] + 5.0}, h),
            order=1,
            elevation=UP,
        ),
    ]
    floors, placements = stack_of(*items)
    joined = placements[floors[1].group_key]
    assert joined.placement == "axes" and joined.axes_confirmed is True


@pytest.mark.parametrize(("link", "expected"), [(10.0, True), (20.0, False)])
def test_drift_adds_up_along_the_chain(link: float, expected: bool) -> None:
    """Два звена по 20 мм: каждое в допуске, вместе 40 мм."""
    (v15, h15), (v16, h16) = section("15"), section("16", 30000)
    rows = [
        (v15, h15),
        ({**moved(v15, link), **moved(v16, link)}, {**h15, **h16}),
        (moved(v16, 2 * link), h16),
    ]
    items = [
        built(corps=str(n + 1), section=None, axes=marked(*row), order=n, elevation=n * UP)
        for n, row in enumerate(rows)
    ]
    floors = b3d.align_floors(items)
    keys = [f.group_key for f in floors]
    placements = {
        key: b3d.GroupPlacement(
            "axes" if n else "reference", (0.0, 0.0), (), keys[n - 1] if n else None, None
        )
        for n, key in enumerate(keys)
    }
    _floors, result = axes_proof.mark(items, floors, placements)
    assert [result[k].axes_confirmed for k in keys] == [True, True, expected]


@pytest.mark.parametrize(("scale", "expected"), [(1.0, True), (1.0015, False)])
def test_drift_of_a_short_support_is_measured_at_the_far_building(
    scale: float, expected: bool
) -> None:
    """Корпус 3 длиной 60 м стоит на корпусе 2 длиной 15 м, оба сбиты на 1,5 промилле: на краю
    корпуса 2 это 23 мм, а на краю корпуса 3 - 90. Прямо на корпусе 1 он не доказан - и по цепочке
    тоже."""
    v = {f"15.{i}": 3000.0 * i for i in range(6)}
    h = {"15.А": 0.0, "15.Б": 6000.0, "15.В": 12000.0}

    def grown(n: int, axes: dict[str, float]) -> b3d.BuiltFloor:
        own = marked({k: x * scale for k, x in axes.items()}, h)
        return built(corps=str(n), section=str(n), axes=own, order=n, elevation=n * UP)

    first = built(corps="1", section="1", axes=marked({**v, "16.1": 19000.0}, h))
    near, far = grown(2, v), grown(3, {**v, "15.20": 60000.0})
    assert _chained([first, near, far]) == [True, True, expected]
    assert _chained([first, far]) == [True, expected]


@pytest.mark.parametrize(
    "box",
    [
        [0.0, 0.0, math.nan, 1e4],
        [math.nan] * 4,
        [0.0, 0.0, math.inf, 1e4],
        [0.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1e4, 0.0],
    ],
)
def test_plan_with_a_broken_box_has_no_edge_to_prove(box: list[float]) -> None:
    lines = [*_family("а", 90.0), *_family("б", 0.0)]
    base = axes_proof.plan(lines, None)
    assert axes_proof.proven(axes_proof.plan(lines, None), base) is True
    assert axes_proof.proven(axes_proof.plan(lines, box), base) is False


def test_scatter_on_a_short_base_leaves_the_far_edge_unknown() -> None:
    lines = [*_family("а", 90.0, 3, 2000.0), *_family("б", 0.0, 3, 2000.0)]
    ours = [_line("б1", 0.0, 2010.0) if a.label == "б1" else a for a in lines]
    assert axes_proof.proven(_flat(ours, 4000.0), _flat(lines, 4000.0)) is True
    assert axes_proof.proven(_flat(ours, 80000.0), _flat(lines, 80000.0)) is False


def test_edge_keeps_a_margin_of_two_standard_errors() -> None:
    """Три оси через 6 м, средняя сбита на 8 мм; лист 24 м: 19 мм с одной ошибкой, 35 с двумя."""
    lines = [*_family("а", 90.0), *_family("б", 0.0)]
    ours = [_line("б1", 0.0, 6008.0) if a.label == "б1" else a for a in lines]
    assert axes_proof.proven(_flat(ours, 24000.0), _flat(lines, 24000.0)) is False
    assert axes_proof.proven(_flat(ours, 12000.0), _flat(lines, 12000.0)) is True


def test_small_turn_of_the_axes_is_seen_at_the_edge() -> None:
    lines = [*_family("а", 90.0), *_family("б", 0.0)]
    a = math.radians(0.1)  # 14 мм на 8 м, 140 мм на 80 м
    ours = [
        line.moved(
            lambda x, y: (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))
        )
        for line in lines
    ]
    assert axes_proof.proven(_flat(ours, 8000.0), _flat(lines, 8000.0)) is True
    assert axes_proof.proven(_flat(ours, 80000.0), _flat(lines, 80000.0)) is False


# --------------------------------------------------------------------------- чужая секция


def test_section_on_the_place_of_another_one_is_not_a_proof() -> None:
    """Паркинг несёт оси секции 1, её листа нет: на её место встал лист секции 2."""
    far = {f"9{k}": x + 40000.0 for k, x in X.items()}
    floors, placements = stack_of(
        built(corps="1", section="1-4", axes=marked({**X, **far}, Y), elevation=-4000),
        built(corps="1", section="2", axes=marked(X, Y), order=1, elevation=3000),
    )
    joined = placements[floors[1].group_key]
    assert joined.placement == "axes" and joined.axes_confirmed is False
    assert [f.alignment_axes_confirmed for f in floors] == [True, True]


@pytest.mark.parametrize("place", ["другое", "то же", "неизвестно"])
def test_mark_of_two_buildings_on_different_places_proves_neither(place: str) -> None:
    """Секции 15 есть в двух корпусах: по маркам 15.x место корпуса 2 не доказано. «То же» место
    на других отметках - согласие, на одной - близнецы (следующий тест)."""
    (v15, h15), (v17, h17) = section("15"), section("17", 60000)
    away = moved(v15, 30000.0) if place == "другое" else v15
    items = [
        built(corps="1", section=None, axes=marked({**v15, **v17}, {**h15, **h17})),
        built(corps="2", section=None, axes=marked(v15, h15), order=1, elevation=UP),
        built(
            corps="3",
            section=None,
            axes=marked({**away, **v17}, {**h15, **h17}),
            order=2,
            elevation=2 * UP,
        ),
    ]
    floors = b3d.align_floors(items)
    first, second, third = (f.group_key for f in floors)
    seat = b3d.GroupPlacement("axes", (0.0, 0.0), (), first, None)
    lost = b3d.GroupPlacement("none", (0.0, 0.0), (), None, None)
    placements = {
        first: b3d.GroupPlacement("reference", (0.0, 0.0), (), None, None),
        second: seat,
        third: lost if place == "неизвестно" else seat,
    }
    _floors, result = axes_proof.mark(items, floors, placements)
    assert result[second].axes_confirmed is (place == "то же")


def _chained(items: list[b3d.BuiltFloor]) -> list[bool | None]:
    """Признаки зданий: первое - эталон площадки, каждое следующее стоит на предыдущем."""
    floors = b3d.align_floors(items)
    keys = list(dict.fromkeys(f.group_key for f in floors))
    placements = {
        key: b3d.GroupPlacement(
            "axes" if n else "reference", (0.0, 0.0), (), keys[n - 1] if n else None, None
        )
        for n, key in enumerate(keys)
    }
    _floors, result = axes_proof.mark(items, floors, placements)
    return [result[key].axes_confirmed for key in keys]


def _twins(level: int | None, low: int = -4000, other: int | None = None) -> list[bool | None]:
    """Паркинг и два корпуса с одними марками на одном месте; `other` - отметка второго этажа
    типового листа третьего здания."""
    v, h = section("15")
    items = [
        built(corps="1", section=None, axes=marked(v, h), elevation=low),
        built(corps="2", section=None, axes=marked(v, h), order=1, elevation=0),
        built(corps="3", section=None, axes=marked(v, h), order=2, elevation=level),
    ]
    floors = b3d.align_floors(items)
    if level is not None and other is not None:
        items[2] = dataclasses.replace(
            items[2], typical=b3d.TypicalPlan("1", (("2", other - level),))
        )
    first, second, third = (f.group_key for f in floors)
    placements = {
        first: b3d.GroupPlacement("reference", (0.0, 0.0), (), None, None),
        second: b3d.GroupPlacement("axes", (0.0, 0.0), (), first, None),
        third: b3d.GroupPlacement("axes", (0.0, 0.0), (), first, None),
    }
    _floors, result = axes_proof.mark(items, floors, placements)
    return [result[key].axes_confirmed for key in (first, second, third)]


def test_twins_on_one_place_and_level_are_not_proven() -> None:
    assert _twins(0) == [True, False, False]
    assert _twins(60000) == [True, True, True]
    assert _twins(60000, other=0) == [True, False, False]
    # отметка третьего неизвестна: он может стоять на любой
    assert _twins(None) == [False, False, False]
    # опора на отметке корпуса - не паркинг под ним; третий корпус стоит на ней же
    assert _twins(60000, low=0) == [False, False, False]


@pytest.mark.parametrize(
    ("lower", "upper", "expected"),
    [
        ((-4000, 0), (0,), True),
        ((-4000, None), (0,), True),
        ((-4000,), (None,), False),
        ((-4000, 3000), (3000,), False),  # опора поднимается выше нуля - не подземная часть
        ((0,), (0, 3000), False),
        ((0, 3000), (0,), False),
        ((0, 3000), (3000, 6000), False),
        ((0, 3000), (1500, 4500), False),
        ((0, 3000), (6000,), True),  # здание целиком над зданием по осям неразличимо
    ],
)
def test_building_shares_levels_only_with_its_basement(
    lower: tuple[int | None, ...], upper: tuple[int | None, ...], expected: bool
) -> None:
    v, h = section("15")
    rows = [("1", z) for z in lower] + [("2", z) for z in upper]
    items = [
        built(corps=corps, section=None, axes=marked(v, h), order=k, elevation=z)
        for k, (corps, z) in enumerate(rows)
    ]
    assert _chained(items) == [expected, expected]


def test_neighbours_that_only_touch_are_not_twins() -> None:
    """Общая стена соседей - полметра перекрытия."""
    walls = built(axes=marked(*section("15"))).floor.bbox
    assert walls is not None
    width = walls[2] - walls[0] - 500.0
    v, h = section("15")
    far = {k.replace("15.", "16."): x + width for k, x in v.items()}
    far_h = {k.replace("15.", "16."): y for k, y in h.items()}
    items = [
        built(corps="1", section=None, axes=marked({**v, **far}, {**h, **far_h}), elevation=-4000),
        built(corps="2", section=None, axes=marked(v, h), order=1, elevation=0),
        built(
            corps="3",
            section=None,
            axes=marked(far, far_h),
            order=2,
            elevation=0,
            shift=(width, 0.0),
        ),
    ]
    floors, placements = stack_of(*items)
    assert [placements[f.group_key].axes_confirmed for f in floors] == [True, True, True]


def _two_grids(scale: float, wide: float) -> tuple[b3d.BuiltFloor, b3d.BuiltFloor]:
    """Корпус 2: эталон сбит в `scale` раз и широк, этаж над ним точен и несёт ещё оси 16.x."""
    v = {f"15.{i}": i * 3000.0 for i in range(1, 6)}
    h = {f"15.{c}": i * 3000.0 for i, c in enumerate("АБВГД", 1)}
    off = {k: x * scale for k, x in v.items()} | {"15.90": wide}
    v16, h16 = section("16")
    return (
        built(corps="2", section=None, axes=marked(off, h), order=1, elevation=0),
        built(corps="2", section=None, axes=marked(v | v16, h | h16), order=2, elevation=UP),
    )


def test_building_edge_is_measured_by_all_its_proven_floors() -> None:
    """Эталон здания мал и сбит на 4 промилле, другой его этаж тянется на 80 м: край - у этажа."""
    v = {"15.1": 0.0, "15.2": 2000.0, "15.3": 4000.0}
    h = {"15.А": 0.0, "15.Б": 2000.0, "15.В": 4000.0}
    off = {k: x * 1.004 for k, x in v.items()}
    for far, expected in (({}, True), ({"15.9": 80000.0}, False)):
        items = [
            built(corps="1", section="1", axes=marked({**v, "16.1": 9000.0}, h)),
            built(corps="2", section="2", axes=marked(off, h), order=1, elevation=UP),
            built(corps="2", section="2", axes=marked(off | far, h), order=2, elevation=2 * UP),
        ]
        assert _chained(items) == [True, expected]


def test_building_is_tied_by_its_reference_floor() -> None:
    """Место здания задаёт эталон: общие с опорой оси другого этажа его не доказывают."""
    wide, exact = _two_grids(1.0013, 60000.0)
    podium = built(corps="1", section=None, axes=marked(*section("16")), elevation=-UP)
    assert _chained([podium, wide, exact]) == [True, False]
    # то же на стороне опоры: у её эталона осей 16.x нет
    above = built(corps="3", section=None, axes=marked(*section("16")), order=3, elevation=3 * UP)
    assert _chained([wide, exact, above]) == [True, False]


@pytest.mark.parametrize("swap", [False, True])
def test_exact_floor_does_not_hide_the_drift_of_the_reference(swap: bool) -> None:
    wide, exact = _two_grids(1.0013, 60000.0)
    v = {f"15.{i}": i * 3000.0 for i in range(1, 6)}
    h = {f"15.{c}": i * 3000.0 for i, c in enumerate("АБВГД", 1)}
    podium = built(corps="1", section=None, axes=marked(v, h), elevation=-UP)
    assert _chained([podium, *((exact, wide) if swap else (wide, exact))]) == [True, False]


@pytest.mark.parametrize(
    ("anchors", "expected"),
    [
        ({"1": "2", "2": "1"}, {"1": False, "2": False}),
        ({"1": "1", "2": "1"}, {"1": False, "2": False}),
        ({"2": "1"}, {"2": None}),
    ],
)
def test_broken_chain_is_not_a_proof(
    anchors: dict[str, str], expected: dict[str, bool | None]
) -> None:
    """Опоры по кругу, сама себе опора, опора без постановки."""
    v, h = section("15")
    items = [
        built(corps=c, section=None, axes=marked(v, h), order=k, elevation=k * UP)
        for k, c in enumerate(("1", "2"))
    ]
    key = {f.corps: f.group_key for f in b3d.align_floors(items)}
    placements = {
        key[c]: b3d.GroupPlacement("axes", (0.0, 0.0), (), key[on], None)
        for c, on in anchors.items()
    }
    _floors, result = axes_proof.mark(items, b3d.align_floors(items), placements)
    assert {c: result[key[c]].axes_confirmed for c in anchors} == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [(("1", "1"), True), (("1", "2"), False), (("2", "1"), False), (("1", "1-4"), False)],
)
def test_floor_of_another_section_in_a_merged_group_is_not_a_proof(
    title: tuple[str, str], expected: bool
) -> None:
    v, h = section("15")
    items = [built(corps="1", section="1", axes=marked(v, h), order=k) for k in range(2)]
    floors = b3d.align_floors(items)
    floors[1] = floors[1].model_copy(update={"corps": title[0], "section": title[1]})
    marks, _placements = axes_proof.mark(items, floors, {})
    assert [f.alignment_axes_confirmed for f in marks] == [True, expected]


def test_latin_and_cyrillic_marks_are_one_mark() -> None:
    v, h = section("15")
    h |= {"15.Г": 13000.0, "15.Д": 15000.0}
    for mark in ("15.A", "15.А"):  # латиница, кириллица
        ours = {mark: h["15.А"] + 700.0} | {k: y for k, y in h.items() if k != "15.А"}
        assert floor_of(marked(v, h), marked(v, ours, [mark])).alignment_axes_confirmed is False


@pytest.mark.parametrize(
    ("corps", "number", "numbered", "expected"),
    [
        ("9", "3", False, True),
        ("9", None, False, False),
        (None, "3", False, False),
        (None, None, False, False),
        (None, None, True, True),
    ],
)
def test_floor_without_corps_or_section_in_the_title_may_be_of_another_section(
    corps: str | None, number: str | None, numbered: bool, expected: bool
) -> None:
    v, h = section("15") if numbered else (X, Y)
    floors, _placements = stack_of(
        *(built(corps=corps, section=number, axes=marked(v, h), order=k) for k in range(2))
    )
    assert [f.alignment for f in floors] == ["reference", "axes"]
    assert floors[1].alignment_axes_confirmed is expected


# --------------------------------------------------------------------------- здания по цепочке


@pytest.mark.parametrize(
    ("error", "doubt", "chain"),
    [(0.0, False, [True, True, True, True]), (700.0, True, [True, False, False, True])],
)
def test_building_takes_the_mark_of_the_whole_chain(
    error: float, doubt: bool, chain: list[bool]
) -> None:
    """1 - опора; 2 стоит по маркам 15.x, 3 - по 16.x от второго, 4 - по 17.x от опоры."""
    (v15, h15), (v16, h16), (v17, h17) = section("15"), section("16", 30000), section("17", 60000)
    shaky = (*v15, *h15) if doubt else ()
    items = [
        built(corps="1", section=None, axes=marked({**v15, **v17}, {**h15, **h17})),
        built(
            corps="2",
            section=None,
            order=1,
            elevation=UP,
            axes=marked({**moved(v15, error), **v16}, {**h15, **h16}, shaky),
        ),
        built(corps="3", section=None, axes=marked(v16, h16), order=2, elevation=2 * UP),
        built(corps="4", section=None, axes=marked(v17, h17), order=3, elevation=3 * UP),
    ]
    floors, placements = stack_of(*items)
    assert all(f.alignment_axes_confirmed for f in floors)
    rows = [placements[f.group_key] for f in floors]
    assert [p.placement for p in rows] == ["reference", "axes", "axes", "axes"]
    assert rows[2].anchor_key == floors[1].group_key and rows[2].offset_mm == (-error, 0.0)
    assert [p.axes_confirmed for p in rows] == chain


def test_axes_that_disagree_between_two_buildings_are_not_a_proof() -> None:
    v, h = section("15")
    for wrong, expected in (((), True), (("15.4",), False)):
        items = [
            built(corps="1", section=None, axes=marked(v, h)),
            built(
                corps="2",
                section=None,
                axes=marked(moved(v, 300.0, wrong), h),
                order=1,
                elevation=UP,
            ),
        ]
        floors, placements = stack_of(*items)
        joined = placements[floors[1].group_key]
        assert joined.placement == "axes" and joined.offset_mm == (-300.0, 0.0)
        assert joined.axes_confirmed is expected


@pytest.mark.parametrize("kind", ["cores", "manual", "none"])
def test_place_not_given_by_axes_is_unknown_down_the_chain(
    kind: CadBuilding3dPlacement,
) -> None:
    v, h = section("15")
    items = [
        built(corps=c, section=None, axes=marked(v, h), order=k, elevation=k * UP)
        for k, c in enumerate(("1", "2"))
    ]
    floors = b3d.align_floors(items)
    first, second = (f.group_key for f in floors)
    placements = {
        first: b3d.GroupPlacement(kind, (0.0, 0.0), (), None, None),
        second: b3d.GroupPlacement("axes", (0.0, 0.0), ("15.1",), first, None),
    }
    _floors, result = axes_proof.mark(items, floors, placements)
    assert [result[k].axes_confirmed for k in (first, second)] == [None, None]


def test_place_by_the_model_grid_is_not_a_proof() -> None:
    """Переход «модель - объект» дают другие этажи, с точностью до сотен миллиметров."""
    (v15, h15), (v16, _h16) = section("15"), section("16", 30000)
    model = [ms.ModelAxis(t, (x, -5000.0), (x, 20000.0)) for t, x in {**v15, **v16}.items()]
    model += [ms.ModelAxis(t, (-5000.0, y), (90000.0, y)) for t, y in h15.items()]

    def item(vertical: dict[str, float], corps: str, order: int) -> b3d.BuiltFloor:
        made = built(
            corps=corps,
            section=None,
            axes=marked(vertical, h15),
            order=order,
            elevation=3000 * order,
        )
        return dataclasses.replace(made, grid=grid.floor_fit(made.axes, model))

    lower = [item(v15, "1", k) for k in range(3)]
    floors, _placements = stack_of(*lower, item(v16, "1", 5), model=1)
    assert floors[-1].alignment == "axes" and "по сетке" in (floors[-1].alignment_message or "")
    assert floors[-1].alignment_axes_confirmed is False

    # здание целиком: свои оси доказаны, а опоры у него нет
    items = [*lower, item(v16, "2", 5)]
    aligned = b3d.align_floors(items)
    alone = aligned[-1].group_key
    placements = b3d.place_site(items, aligned)
    placements[alone] = dataclasses.replace(placements[alone], placement="none")
    placements, aligned = grid.place_and_align_by_grid(items, aligned, placements, 1)
    marks, result = axes_proof.mark(items, aligned, placements)
    assert result[alone].placement == "axes" and result[alone].anchor_key is None
    assert marks[-1].alignment_axes_confirmed is True and result[alone].axes_confirmed is False


def test_answer_of_the_building_carries_both_marks() -> None:
    v, h = section("15")
    items = [
        built(corps="1", section=None, axes=marked(v, h)),
        built(corps="2", section=None, axes=marked(moved(v, 300.0), h), order=1, elevation=UP),
    ]
    stack = assembly.build_stack(items)
    assert [f.alignment_axes_confirmed for f in stack.floors] == [True, True]
    assert [g.placement_axes_confirmed for g in stack.groups] == [True, True]


# --------------------------------------------------------------------------- лист к сетке модели


V15, H15 = section("15")


def _sheet(axes: dict[str, Any], size: float = 15000.0) -> dict[str, Any]:
    """walls.json: оси и одна стена через угол плана `size` × `size` мм."""
    return {"axes": axes, "constructions": [{"polygon": {"shell": [[0, 0], [size, size]]}}]}


def _model(turn_deg: float = 0.0) -> list[ms.ModelAxis]:
    a = math.radians(turn_deg)

    def point(x: float, y: float) -> tuple[float, float]:
        return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)

    rows = [ms.ModelAxis(t, point(x, -5000.0), point(x, 20000.0)) for t, x in V15.items()]
    return rows + [ms.ModelAxis(t, point(-5000.0, y), point(20000.0, y)) for t, y in H15.items()]


@pytest.mark.parametrize("turn_deg", [0.0, 37.0])
@pytest.mark.parametrize(
    ("wrong", "doubt", "expected"),
    [
        ((), (), True),
        (("15.4",), ("15.4",), False),
        (("15.4",), (), False),
        ((), ("15.В",), False),
        ((), None, None),
    ],
)
def test_overlay_is_proven_against_the_model_grid(
    wrong: Collection[str], doubt: Collection[str] | None, expected: bool | None, turn_deg: float
) -> None:
    raw = _sheet(marked(moved(V15, 0, wrong, 2000.0), H15, doubt))
    model, scale = _model(turn_deg), FRAME.mm_per_pdf_point
    fit, why = ms.fit_sheet(ms.sheet_axes(raw), model, frame_scale=scale)
    assert why is None and fit is not None and fit.rejected == tuple(wrong)
    assert ms.axes_confirmed(raw, model, fit, FRAME) is expected


def test_mark_repeated_in_the_model_grid_is_not_a_proof() -> None:
    raw = _sheet(marked(V15, H15))
    model = [*_model(), ms.ModelAxis("15.1", (30000.0, -5000.0), (30000.0, 20000.0))]
    fit, _why = ms.fit_sheet(ms.sheet_axes(raw), model, frame_scale=FRAME.mm_per_pdf_point)
    assert fit is not None and ms.axes_confirmed(raw, model, fit, FRAME) is False


def test_overlay_by_marks_without_a_section_number_is_not_a_proof() -> None:
    raw = _sheet(marked(X, Y))
    model = [dataclasses.replace(a, tag=a.tag.removeprefix("15.")) for a in _model()]
    fit, _why = ms.fit_sheet(ms.sheet_axes(raw), model, frame_scale=FRAME.mm_per_pdf_point)
    assert fit is not None and ms.axes_confirmed(raw, model, fit, FRAME) is False


def test_overlay_must_hold_the_whole_sheet() -> None:
    for far, expected in (({}, True), ({"15.99": 200000.0}, False)):
        raw = _sheet(marked({**V15, "15.4": V15["15.4"] + 10.0, **far}, H15))
        fit, _why = ms.fit_sheet(ms.sheet_axes(raw), _model(), frame_scale=FRAME.mm_per_pdf_point)
        assert fit is not None and ms.axes_confirmed(raw, _model(), fit, FRAME) is expected


def test_overlay_edge_is_the_walls_of_the_sheet() -> None:
    """Оси на 13 м с ошибкой 5 мм держат лист 15 м, но не стены на 200 м."""
    axes = marked({**V15, "15.4": V15["15.4"] + 5.0}, H15)
    fit, _why = ms.fit_sheet(
        ms.sheet_axes({"axes": axes}), _model(), frame_scale=FRAME.mm_per_pdf_point
    )
    assert fit is not None
    for size, expected in ((15000.0, True), (200000.0, False)):
        assert ms.axes_confirmed(_sheet(axes, size), _model(), fit, FRAME) is expected
        slab = {"shell": [[0, 0]], "area_mm2": 1, "parts": [{"shell": [[0, 0], [size, size]]}]}
        raw = _sheet(axes) | {"slab": slab}
        assert ms.axes_confirmed(raw, _model(), fit, FRAME) is expected


@pytest.mark.parametrize(
    "walls",
    [
        None,
        [],
        "нет",
        [{}],
        [{"polygon": None}],
        [{"polygon": {"shell": [["x", 0], [1, 1]]}}],
        [{"polygon": {"shell": [[0, 0], [0, 9000]]}}],
        [{"polygon": {"shell": [[0, 0], [9000, 0]]}}],
    ],
)
def test_overlay_without_readable_walls_is_unknown(walls: object) -> None:
    raw = {"axes": marked(V15, H15), "constructions": walls}
    fit, _why = ms.fit_sheet(ms.sheet_axes(raw), _model(), frame_scale=FRAME.mm_per_pdf_point)
    assert fit is not None and ms.axes_confirmed(raw, _model(), fit, FRAME) is None
    good = _sheet(marked(V15, H15))
    assert ms.axes_confirmed(good, _model(), fit, FRAME) is True
    assert ms.axes_confirmed(good, _model(), fit, None) is None
