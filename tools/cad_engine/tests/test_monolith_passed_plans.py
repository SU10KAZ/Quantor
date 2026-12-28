"""Вертикаль дотягивается через этаж, только если пройденный план её показывает или места не видит.

Своя плита — на листе 6 (0,000), пройденный план — лист 7 (+3,600), закрывает лист 8 (+7,200).
"""

from collections.abc import Callable
from typing import Any

import monolith_plan_heights as heights
import pytest
from cad_monolith.opening_marks import Stroke
from monolith_passed_plans import Drawing
from test_monolith_plan_heights import AXES, _box, _element, _page, _titled, _view

type Rect = tuple[float, float, float, float]

COLUMN: Rect = (150, 150, 155, 155)
OTHER: Rect = (250, 250, 255, 255)
# Плита пройденного плана с проёмом у края: вертикаль стоит в нём. Проём внутри плиты вертикаль
# не пропускает — её высота кончается под этой плитой.
NOTCH = [[100, 100], [140, 100], [140, 170], [170, 170], [170, 100], [300, 100], [300, 300]]
HOLED = [[[*NOTCH, [100, 300], [100, 100]]]]
WIDE = {"x_pt": {**AXES["x_pt"], "4": 400}, "y_pt": AXES["y_pt"]}


def _outline(x: float, y: float, u: float, v: float, pen: float) -> list[Stroke]:
    return [
        ((x, y), (u, y), pen),
        ((u, y), (u, v), pen),
        ((u, v), (x, v), pen),
        ((x, v), (x, y), pen),
    ]


def _volume(passed: dict[str, Any], own: Rect = COLUMN) -> list[dict[str, Any]]:
    return [_page(6, [0], column=own), passed, _page(8, [7200], column=OTHER)]


def _row(
    pages: list[dict[str, Any]], strokes: list[Stroke] | None = None, texts: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    """Строки вертикали листа 6; `strokes` — линии пройденного листа, None — чертежа нет."""

    def draw(number: int) -> Drawing | None:
        assert number == 7
        return None if strokes is None else Drawing(strokes, texts)

    heights.add_heights(pages, draw)
    rows: list[dict[str, Any]] = _view(pages[0])["uprights"]["v1"]
    return rows


REFUSED = [{"reason": "upright_not_drawn", "above": "7", "candidate_mm": 7000}]
THROUGH = [{"height_mm": 7000, "above": "8"}]


def _opening() -> dict[str, Any]:
    page = _page(7, [3600], column=OTHER)
    next(e for e in page["elements"] if e["id"] == "s1")["polygons_pt"] = HOLED
    return page


def _aside() -> dict[str, Any]:
    """Плита пройденного плана места не накрывает: край прошёл мимо или участок не построен."""
    return _page(7, [3600], slab=(200, 200, 300, 300), column=OTHER)


@pytest.mark.parametrize("passed", [_opening, _aside])
def test_column_missing_on_the_passed_plan_is_not_stretched(
    passed: Callable[[], dict[str, Any]],
) -> None:
    # Обведена только соседняя колонна; тонкий контур на месте — проекция, а не сечение.
    lines = [*_outline(*OTHER, 1.08), *_outline(*COLUMN, 0.48)]
    assert _row(_volume(passed()), lines) == REFUSED
    # Чертежа нет — доказательства тоже нет.
    assert _row(_volume(passed())) == REFUSED


@pytest.mark.parametrize("passed", [_opening, _aside])
def test_column_drawn_through_the_passed_plan_keeps_its_height(
    passed: Callable[[], dict[str, Any]],
) -> None:
    lines = [*_outline(*OTHER, 1.32), *_outline(*COLUMN, 1.08)]
    assert _row(_volume(passed()), lines) == THROUGH


@pytest.mark.parametrize("passed", [_opening, _aside])
def test_disputed_section_on_the_passed_plan_is_a_proof(
    passed: Callable[[], dict[str, Any]],
) -> None:
    page = passed()
    section = _element("r1", "review", 149, 149, 156, 160, reason="outside_grid")
    page["elements"].append(section)
    assert _row(_volume(page)) == THROUGH
    # Такой же спорный кусок штриховки плиты о вертикали не говорит.
    section["details"]["origin"] = "slab"
    assert _row(_volume(page)) == REFUSED


def test_column_in_an_inner_opening_ends_under_that_plate() -> None:
    # Проём не у края плиту не размыкает: протяжки нет, что бы ни было начерчено на плане.
    page = _page(7, [3600], column=OTHER)
    slab = next(e for e in page["elements"] if e["id"] == "s1")
    slab["polygons_pt"] = [[*slab["polygons_pt"][0], *_box(140, 140, 170, 170)[0]]]
    assert _row(_volume(page)) == [{"height_mm": 3400, "above": "7"}]


def test_unbuilt_plate_of_the_passed_plan_is_still_its_own_reason() -> None:
    page = _page(7, [3600], slab=None, column=OTHER)
    page["diagnostics"]["plan_views"]["views"][0]["plates"] = {}
    assert _row(_volume(page)) == [{"reason": "above_plate_missing", "above": "7"}]


def test_only_the_missing_part_of_a_wall_is_refused() -> None:
    # Стена 10 м начерчена на пройденном плане наполовину: место раздела контуром не считается.
    wall, page = (110, 150, 210, 152), _aside()
    page["elements"].append(_element("r1", "review", 110, 150, 160, 152, reason="outside_grid"))
    assert _row(_volume(page, wall), _outline(*OTHER, 1.08)) == [
        {"share": 0.5, "height_mm": 7000, "above": "8"},
        {"share": 0.5, **REFUSED[0]},
    ]


def test_plate_of_the_same_storey_closes_the_column_itself() -> None:
    # Плита пройденного листа, поднятая над основной на 1,5 м: колонна кончается под ней.
    page = _aside()
    page["elements"].append(_element("s2", "slab", 100, 100, 199, 199))
    page["diagnostics"]["plan_views"]["views"][0]["plates"]["s2"] = {"mm": 200, "top_mm": 5100}
    assert _row(_volume(page)) == [{"height_mm": 4900, "above": "7"}]


@pytest.mark.parametrize(("top", "height"), [(4700, 4500), (4900, None)])
def test_no_storey_fits_under_a_low_plate(top: int, height: int | None) -> None:
    # Просвет до плиты следующего листа 0,9 м — не этаж; 1,1 м — уже этаж.
    pages = [_page(6, [0]), _aside(), _page(8, [top], column=OTHER)]
    (row,) = _row(pages)
    assert row.get("height_mm") == height


def _narrow(**axes: Any) -> dict[str, Any]:
    """Пройденный план кончается на оси 3, у листов ниже и выше есть ось 4."""
    page = _page(7, [3600], slab=(100, 100, 310, 300), column=OTHER)
    page["axes"] = {**AXES, **axes}
    return page


BEYOND: Rect = (350, 150, 355, 155)


def _wide(passed: dict[str, Any], above: dict[str, Any] = WIDE) -> list[dict[str, Any]]:
    own = _page(6, [0], slab=(100, 100, 400, 300), column=BEYOND)
    top = _page(8, [7200], slab=(100, 100, 400, 300), column=OTHER)
    return [own | {"axes": WIDE}, passed, top | {"axes": above}]


def test_fragment_says_nothing_about_the_place_beyond_its_last_axis() -> None:
    assert _row(_wide(_narrow()), []) == THROUGH
    # Ось 4 на листе напечатана, но не прочитана: лист мог показать и это место.
    assert _row(_wide(_narrow()), [], ("1", "4")) == REFUSED
    # Чертежа нет: напечатана ли ось, не узнать.
    assert _row(_wide(_narrow())) == REFUSED
    # Дальше оси 3 не идёт и лист выше: это край здания, а не фрагмента.
    assert _row(_wide(_narrow(), AXES), []) == REFUSED


def test_place_before_something_built_is_shown_by_the_fragment() -> None:
    page = _narrow()
    page["elements"].append(_element("s2", "slab", 360, 140, 380, 160))
    assert _row(_wide(page), []) == REFUSED
    # Построенное в стороне места не показывает.
    page["elements"][-1]["polygons_pt"] = _box(360, 200, 380, 220)
    assert _row(_wide(page), []) == THROUGH


def test_one_sheet_of_the_storey_is_enough_to_draw_the_column() -> None:
    pages = _volume(_aside())
    second = _page(9, [3600], slab=(200, 200, 300, 300), column=OTHER)
    second["elements"].append(_element("r1", "review", *COLUMN, reason="outside_grid"))
    assert _row([*pages, second]) == THROUGH


def test_refusal_names_the_plan_where_the_column_is_missing() -> None:
    # Пройдено два плана: на листе 7 колонна есть, пропала она на листе 8.
    seventh, eighth = _aside(), _page(8, [7200], slab=(200, 200, 300, 300), column=OTHER)
    seventh["elements"].append(_element("r1", "review", *COLUMN, reason="outside_grid"))
    pages = [_page(6, [0]), seventh, eighth, _page(9, [10800], column=OTHER)]
    heights.add_heights(pages)
    assert _view(pages[0])["uprights"]["v1"] == [
        {"reason": "upright_not_drawn", "above": "8", "candidate_mm": 10600}
    ]


def test_sheet_with_a_disputed_level_is_still_a_passed_plan() -> None:
    # Лист 8 повторяет этаж листа 7, его отметка — только из заголовка. Колонна есть на листе 7,
    # но не на листе 8: что из них верно, не видно, поэтому высота — лишь справка.
    seventh, eighth = _aside(), _titled(8, 3700)
    seventh["elements"].append(_element("r1", "review", *COLUMN, reason="outside_grid"))
    eighth["elements"] = [
        _element("v1", "vertical", *OTHER),
        _element("s1", "slab", 200, 200, 300, 300),
    ]
    pages = [_page(6, [0]), seventh, eighth, _page(9, [7200], column=OTHER)]
    heights.add_heights(pages)
    assert _view(pages[2])["uprights"]["v1"] == [{"reason": "ambiguous_levels"}]
    assert _view(pages[0])["uprights"]["v1"] == [
        {"reason": "upright_not_drawn", "above": "8", "candidate_mm": 7000}
    ]


def test_continuation_through_a_passed_plan_needs_the_same_proof() -> None:
    # Плиты листа 8 над колонной нет, но она там начерчена.
    pages = [_page(6, [0]), _aside(), _page(8, [7200], slab=(200, 200, 300, 300))]
    assert _row(pages) == [{"reason": "upright_not_drawn", "above": "7", "candidate_mm": 7200}]
    assert _row(pages, [*_outline(*OTHER, 1.08), *_outline(*COLUMN, 1.08)]) == [
        {"height_mm": 7200, "above": "8", "continues": True}
    ]


COMMON = "Схема расположения несущих конструкций 2-го этажа на отм. +3,600"
UPRIGHT = "Схема расположения вертикальных несущих конструкций на отм. +3,600"
ROOF = "Схема расположения несущих конструкций покрытия на отм. +3,600"
SLABS = (
    "Схема расположения горизонтальных несущих конструкций на отм. +3,600",
    "План плиты перекрытия на отм. +3,600",
    "Схема расположения фундаментной плиты на отм. +3,600",
)


def _bare(title: str, *extra: dict[str, Any]) -> dict[str, Any]:
    """Пройденный план без единой принятой вертикали; места его плита не накрывает."""
    page = _aside()
    page["elements"] = [e for e in page["elements"] if e["class"] != "vertical"] + list(extra)
    page["diagnostics"]["plan_views"]["views"][0]["title"] = title
    return page


@pytest.mark.parametrize("title", [COMMON, UPRIGHT, ROOF, "План плиты и вертикальных элементов"])
def test_plan_that_shows_columns_but_has_none_accepted_is_not_jumped_over(title: str) -> None:
    # Пера обводки на таком листе не узнать: линии у места ничего не доказывают.
    assert _row(_volume(_bare(title)), _outline(*COLUMN, 1.08)) == REFUSED
    # Все сечения листа спорные: на месте вертикали — довод, в стороне — нет.
    for why in ({"reason": "outside_grid"}, {"reason": "upright_unmarked", "origin": "vertical"}):
        assert _row(_volume(_bare(title, _element("r1", "review", *COLUMN, **why)))) == THROUGH
        assert _row(_volume(_bare(title, _element("r1", "review", *OTHER, **why)))) == REFUSED


@pytest.mark.parametrize("title", SLABS)
def test_plan_of_slabs_says_nothing_about_columns(title: str) -> None:
    assert _row(_volume(_bare(title))) == THROUGH
    # Но если сечения на нём есть, вертикали он показывает, как бы ни назывался.
    aside = _element("r1", "review", *OTHER, reason="outside_grid")
    assert _row(_volume(_bare(title, aside))) == REFUSED
    unmarked = _element("r1", "review", *OTHER, reason="upright_unmarked", origin="vertical")
    assert _row(_volume(_bare(title, unmarked))) == REFUSED


def test_plan_of_slabs_without_an_accepted_slab_is_not_jumped_over() -> None:
    # Плита этажа не построена: стоит ли она над колонной, не видно.
    page = _bare(SLABS[0], _element("r1", "review", 200, 200, 300, 300, reason="narrow_gap"))
    page["elements"] = [e for e in page["elements"] if e["class"] != "slab"]
    page["diagnostics"]["plan_views"]["views"][0]["plates"] = {}
    assert _row(_volume(page)) == [{"reason": "above_plate_missing", "above": "7"}]
    # Плиту того же этажа построил другой лист: этот план о вертикали по-прежнему молчит.
    other = _page(9, [3600], slab=(200, 200, 300, 300))
    other["elements"] = [e for e in other["elements"] if e["class"] == "slab"]
    other["diagnostics"]["plan_views"]["views"][0]["title"] = SLABS[0]
    assert _row([*_volume(page), other]) == THROUGH


def test_plan_with_columns_and_no_level_is_not_jumped_over() -> None:
    # Схема вертикалей без плиты: отметки в заголовке две, какая из них чья — не прочитано.
    page = _page(7, [], slab=None, column=OTHER)
    page["diagnostics"]["plan_views"]["views"][0] |= {"title_mm": [2800, 3600], "plates": {}}
    refused = {"reason": "sheet_unread", "above": "7", "candidate_mm": 7000}
    assert _row(_volume(page)) == [refused]


def test_fragment_without_accepted_columns_says_nothing_beyond_its_last_axis() -> None:
    page = _narrow()
    page["elements"] = [e for e in page["elements"] if e["class"] != "vertical"]
    page["diagnostics"]["plan_views"]["views"][0]["title"] = COMMON
    assert _row(_wide(page), []) == THROUGH
    assert _row(_wide(page), [], ("4",)) == REFUSED


def test_slab_of_the_storey_without_accepted_columns_closes_the_column_itself() -> None:
    page = _bare(COMMON, _element("s2", "slab", 100, 100, 199, 199))
    page["diagnostics"]["plan_views"]["views"][0]["plates"]["s2"] = {"mm": 200, "top_mm": 5100}
    assert _row(_volume(page)) == [{"height_mm": 4900, "above": "7"}]
