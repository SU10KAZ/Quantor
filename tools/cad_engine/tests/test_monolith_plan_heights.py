"""Высота вертикали — до низа плиты над ней; пропуск листа или толщины высоты не даёт."""

from typing import Any

import monolith_plan_heights as heights
import pymupdf
import pytest
from cad_monolith.plan_evidence import Line

AXES = {"x_pt": {"1": 100, "2": 200, "3": 300}, "y_pt": {"А": 300, "Б": 200, "В": 100}}
K = 100.0


def _box(x: float, y: float, u: float, v: float) -> list[list[list[list[float]]]]:
    return [[[[x, y], [u, y], [u, v], [x, v], [x, y]]]]


def _element(key: str, cls: str, *box: float, **details: object) -> dict[str, Any]:
    return {"id": key, "class": cls, "polygons_pt": _box(*box), "details": details}


def _page(
    number: int,
    tops: list[int],
    *,
    mm: int | None = 200,
    floors: list[int] | None = None,
    slab: tuple[float, float, float, float] | None = (100, 100, 300, 300),
    column: tuple[float, float, float, float] = (150, 150, 155, 155),
    extra: tuple[dict[str, Any], ...] = (),
    **plate: object,
) -> dict[str, Any]:
    elements = [_element("v1", "vertical", *column), *extra]
    plates = {}
    if slab:
        elements.append(_element("s1", "slab", *slab))
        plates["s1"] = {"mm": mm, "top_mm": tops[0] if tops else None, **plate}
    view = {"roi": None, "title": "", "main": "s1", "floors": floors or [], "tops_mm": tops}
    return {
        "page": number,
        "scale": {"mm_per_pt": K},
        "axes": AXES,
        "elements": elements,
        "diagnostics": {"plan_views": {"views": [view | {"plates": plates}]}},
    }


def _view(page: dict[str, Any]) -> dict[str, Any]:
    (view,) = page["diagnostics"]["plan_views"]["views"]
    return dict(view)


def _upright(page: dict[str, Any], key: str = "v1") -> dict[str, Any]:
    (row,) = _view(page)["uprights"][key]
    return dict(row)


def test_height_runs_to_the_bottom_of_the_next_plate() -> None:
    pages = [_page(6, [0]), _page(7, [3600], mm=250), _page(8, [7200])]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"height_mm": 3350, "above": "7"}
    assert _upright(pages[1]) == {"height_mm": 3400, "above": "8"}
    assert _upright(pages[2]) == {"reason": "no_plate_above"}


def test_pack_adds_up_every_storey() -> None:
    pages = [_page(6, [0, 3600, 7200]), _page(7, [10800], mm=300)]
    heights.add_heights(pages)
    # Две высоты 3400 под своими плитами и 3300 под плитой следующего листа.
    assert _upright(pages[0]) == {"height_mm": 2 * 3400 + 3300, "above": "7"}


def test_zone_above_sets_its_own_thickness_and_level() -> None:
    zone = _element("z1", "zone", 140, 140, 160, 160, mm=400, top_mm=3500)
    pages = [_page(6, [0]), _page(7, [3600], extra=(zone,))]
    heights.add_heights(pages)
    assert _upright(pages[0])["height_mm"] == 3500 - 400


@pytest.mark.parametrize("floors", [([], []), ([5], [6])])
def test_island_plate_above_is_not_mistaken_for_the_plate_around_it(
    floors: tuple[list[int], list[int]],
) -> None:
    # Островок стоит в отверстии большой плиты выше неё: над колонной — он, а не обводка вокруг.
    upper = _page(7, [3600], mm=250, floors=floors[1])
    around = upper["elements"][-1]
    around["polygons_pt"][0].append(_box(130, 130, 170, 170)[0][0])
    upper["elements"].append(_element("s2", "slab", 131, 131, 169, 169))
    _view(upper)["plates"]["s2"] = {"mm": 200, "top_mm": 3900}
    pages = [_page(6, [0], floors=floors[0]), upper]
    if floors[1]:
        # Этаж листа 7 — и у его островка: между листами 6 и 7 ничего не пропущено.
        pages.append(_page(8, [7200], floors=[7]))
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"height_mm": 3900 - 200, "above": "7"}


def test_unknown_thickness_above_gives_a_reference_only() -> None:
    pages = [_page(6, [0]), _page(7, [3600], mm=None, candidate_mm=200)]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {
        "reason": "above_thickness_unknown",
        "above": "7",
        "candidate_mm": 3400,
    }


def test_unknown_thickness_of_the_pack_itself_gives_a_reference_only() -> None:
    pages = [_page(6, [0, 3600], mm=None, candidate_mm=200), _page(7, [7200])]
    heights.add_heights(pages)
    row = _upright(pages[0])
    assert (row["reason"], row["candidate_mm"]) == ("above_thickness_unknown", 6800)
    assert "height_mm" not in row


@pytest.mark.parametrize(
    ("floors", "reason"), [(([5], [6]), None), (([5], [7]), "missing_floor"), (([-1], [1]), None)]
)
def test_skipped_floor_blocks_the_height(
    floors: tuple[list[int], list[int]], reason: str | None
) -> None:
    pages = [_page(6, [0], floors=floors[0]), _page(7, [3600], floors=floors[1])]
    heights.add_heights(pages)
    assert _upright(pages[0]).get("reason") == reason


def test_scheme_without_masks_between_the_levels_blocks_the_height() -> None:
    pages = [_page(6, [0]), _page(7, [6000])]
    pages[0]["diagnostics"]["plan_views"]["without_masks"] = ["Схема расположения на отм. +3,000"]
    heights.add_heights(pages)
    row = _upright(pages[0])
    assert (row["reason"], row["candidate_mm"]) == ("sheet_without_masks", 5800)


def test_missing_plate_is_not_jumped_over() -> None:
    pages = [_page(6, [0]), _page(7, [3600], slab=None), _page(8, [7200])]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"reason": "above_plate_missing", "above": "7"}


def test_wall_under_a_partial_plate_is_split_by_its_length() -> None:
    # Стена 200 мм: плита техпространства накрывает её четверть, остальное идёт до следующей.
    wall = (110, 150, 210, 152)
    pages = [
        _page(6, [0], column=wall),
        _page(7, [3000], slab=(100, 100, 135, 300), column=(290, 290, 295, 295)),
        _page(8, [6000], column=(290, 290, 295, 295)),
    ]
    heights.add_heights(pages)
    assert _view(pages[0])["uprights"]["v1"] == [
        {"share": 0.25, "height_mm": 2800, "above": "7"},
        {"share": 0.75, "height_mm": 5800, "above": "8"},
    ]

    # Край плиты по оси стены — неточность обводки вдоль всей длины, а не другой пролёт.
    pages = [
        _page(6, [0], column=wall),
        _page(7, [3000], slab=(100, 100, 300, 151.2)),
        _page(8, [6000]),
    ]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"height_mm": 2800, "above": "7"}


def test_pack_without_its_own_plate_has_no_height() -> None:
    pages = [_page(6, [0, 3600], slab=None), _page(7, [7200])]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"reason": "own_plate_missing"}


def test_two_plans_of_one_sheet_are_separate_views() -> None:
    # Вид элемента на этом шаге назван номером рамки: `view` портал ставит позже.
    page = _page(9, [0])
    lower = _view(page) | {"roi": 1}
    upper = _view(_page(9, [3600], mm=300)) | {"roi": 2, "plates": {"2-s1": {"mm": 300}}}
    shift = {"x_pt": {k: v + 400 for k, v in AXES["x_pt"].items()}, "y_pt": AXES["y_pt"]}
    page["elements"] = [
        _element("1-v1", "vertical", 150, 150, 155, 155, roi=1),
        _element("1-s1", "slab", 100, 100, 300, 300, roi=1),
        _element("2-s1", "slab", 500, 100, 700, 300, roi=2),
    ]
    page["scale"] = page["axes"] = None
    page["diagnostics"] = {
        "view_scales": {"1.7": {"mm_per_pt": K}, "2.7": {"mm_per_pt": K}},
        "region_candidates": [{"roi": 1, "axes": AXES}, {"roi": 2, "axes": shift}],
        "plan_views": {"views": [lower, upper]},
    }
    heights.add_heights([page])
    assert lower["uprights"] == {"1-v1": [{"height_mm": 3300, "above": "9.2"}]}


def test_views_without_common_axes_are_not_compared() -> None:
    other = _page(7, [3600])
    other["axes"] = {"x_pt": {"21": 100, "22": 200}, "y_pt": {"Н": 300, "П": 200}}
    pages = [_page(6, [0]), other]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"reason": "no_plate_above"}


def test_same_place_on_three_sheets_of_one_level_is_counted_once() -> None:
    pages = [
        _page(10, [0], slab=(100, 100, 200, 300), column=(110, 110, 115, 115)),
        _page(11, [0], slab=(200, 100, 300, 300), column=(210, 110, 215, 115)),
        _page(12, [0], slab=(150, 100, 250, 300), column=(210, 110, 215, 115)),
    ]
    heights.add_heights(pages)
    assert "repeats" not in _view(pages[0]) and "repeats" not in _view(pages[1])
    # Третий лист целиком лежит на двух первых: 100 × 200 pt по 100 мм — 200 м².
    repeats = _view(pages[2])["repeats"]
    assert repeats["s1"] == [{"top_mm": 0, "sheet": "10", "area_m2": pytest.approx(200.0)}]
    assert repeats["v1"] == [{"top_mm": 0, "sheet": "11", "area_m2": pytest.approx(0.25)}]
    assert _view(pages[2])["uprights"]["v1"] == []


def test_place_of_another_level_is_counted_on_its_first_sheet() -> None:
    # Лист 7 показывает кусок нижней плиты отдельной плитой s2 и участком z1 своей плиты.
    zone = _element("z1", "zone", 100, 200, 130, 300, mm=200, top_mm=10)
    lower = _element("s2", "slab", 300, 100, 340, 300)
    top = _page(7, [3600], slab=(100, 100, 280, 300), extra=(zone, lower))
    top["diagnostics"]["plan_views"]["views"][0]["plates"]["s2"] = {"mm": 200, "top_mm": 0}
    pages = [_page(6, [0], slab=(100, 100, 340, 300)), top]
    heights.add_heights(pages)
    assert "repeats" not in _view(pages[0])
    # 30 × 100 pt участка и 40 × 200 pt второй плиты; остальная плита листа 7 — на своей отметке.
    assert _view(pages[1])["repeats"] == {
        "s1": [{"top_mm": 3600, "sheet": "6", "area_m2": 30.0}],
        "s2": [{"top_mm": 0, "sheet": "6", "area_m2": 80.0}],
        "z1": [{"top_mm": 3600, "sheet": "6", "area_m2": 30.0}],
    }


def test_place_without_thickness_below_does_not_hide_the_repeat() -> None:
    pages = [_page(6, [0], mm=None), _page(7, [0])]
    heights.add_heights(pages)
    # На листе 6 плиту не посчитать: место считается на листе 7, вертикаль — на первом листе.
    assert _view(pages[1])["repeats"] == {"v1": [{"top_mm": 0, "sheet": "6", "area_m2": 0.25}]}


def test_one_storey_of_a_pack_shown_earlier_is_taken_away_and_the_rest_stays() -> None:
    pages = [_page(6, [0]), _page(7, [0, 3600, 7200]), _page(8, [10800])]
    heights.add_heights(pages)
    # Первый этаж пачки уже показан листом 6: повтор на одной отметке из трёх.
    assert _view(pages[1])["repeats"] == {
        "s1": [{"top_mm": 0, "sheet": "6", "area_m2": 400.0}],
        "v1": [{"top_mm": 0, "sheet": "6", "area_m2": 0.25}],
    }
    # Стена листа 6 кончается под второй плитой пачки, а не под плитой листа 8.
    assert _upright(pages[0]) == {"height_mm": 3400, "above": "7"}
    assert _upright(pages[1]) == {"height_mm": 2 * 3400, "above": "8"}


def test_sheet_inside_an_earlier_pack_is_a_repeat() -> None:
    pages = [_page(6, [0, 3600, 7200]), _page(7, [3600]), _page(8, [10800])]
    heights.add_heights(pages)
    assert "repeats" not in _view(pages[0])
    assert _upright(pages[0]) == {"height_mm": 3 * 3400, "above": "8"}
    assert _view(pages[1])["repeats"] == {
        "s1": [{"top_mm": 3600, "sheet": "6", "area_m2": 400.0}],
        "v1": [{"top_mm": 3600, "sheet": "6", "area_m2": 0.25}],
    }
    assert _view(pages[1])["uprights"] == {"v1": []}


def test_last_storey_of_a_pack_shown_earlier_leaves_the_inner_ones() -> None:
    pages = [_page(6, [3600]), _page(7, [0, 3600]), _page(8, [7200])]
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"height_mm": 3400, "above": "8"}
    assert _upright(pages[1]) == {"height_mm": 3400, "above": "7"}


def test_short_wall_seen_earlier_takes_only_its_own_length() -> None:
    # На листе 6 показано 2 м стены, на листе 7 — все 10 м: остальные 8 м — не повтор.
    pages = [
        _page(6, [0], column=(110, 150, 130, 152)),
        _page(7, [0], column=(110, 150, 210, 152)),
        _page(8, [3600]),
    ]
    heights.add_heights(pages)
    assert _view(pages[1])["repeats"]["v1"] == [
        {"top_mm": 0, "sheet": "6", "area_m2": pytest.approx(0.4)}
    ]
    assert _view(pages[1])["uprights"]["v1"] == [{"share": 0.8, "height_mm": 3400, "above": "8"}]


def test_same_wall_drawn_a_little_aside_is_one_wall() -> None:
    # Сдвиг 50 мм — точность посадки листа, а не вторая стена.
    pages = [
        _page(6, [0], column=(110, 150, 210, 152)),
        _page(7, [0], column=(110, 150.5, 210, 152.5)),
        _page(8, [3600]),
    ]
    heights.add_heights(pages)
    assert _view(pages[1])["uprights"]["v1"] == []


def _named(number: int, title: str, tops: list[int], **kwargs: Any) -> dict[str, Any]:
    page = _page(number, tops, **kwargs)
    page["diagnostics"]["plan_views"]["views"][0]["title"] = title
    return page


def test_zone_repeated_up_to_its_edge_is_repeated_whole() -> None:
    # Край плиты на втором листе обведён на 50 мм дальше: отдельной строки эта кромка не стоит.
    zone = _element("z1", "zone", 280, 150, 300.5, 200, mm=300, top_mm=0)
    pages = [_page(6, [0]), _page(7, [0], slab=(100, 100, 300.5, 300), extra=(zone,))]
    heights.add_heights(pages)
    (row,) = _view(pages[1])["repeats"]["z1"]
    assert row == {"top_mm": 0, "sheet": "6", "area_m2": pytest.approx(20.5 * 50 * 0.01)}


def test_sheets_of_different_buildings_are_not_compared() -> None:
    # У корпусов одинаковые марки осей: ни повтора, ни плиты над стеной чужой корпус не даёт.
    pages = [
        _named(6, "Корпус 1. Схема на отм. 0,000", [0]),
        _named(7, "Корпус 2. Схема на отм. 0,000", [0]),
        _named(8, "Корпус 2. Схема на отм. +3,300", [3300]),
        _named(9, "Корпус 1. Схема на отм. +3,600", [3600]),
    ]
    heights.add_heights(pages)
    assert all("repeats" not in _view(p) and "note" not in _view(p) for p in pages)
    assert _upright(pages[0]) == {"height_mm": 3400, "above": "9"}
    assert _upright(pages[1]) == {"height_mm": 3100, "above": "8"}


@pytest.mark.parametrize(
    ("title", "note"),
    [
        ("Корпуса 1, 2. Схема −1 этажа", "parts_shared"),
        ("Схема −1 этажа", "part_unknown"),
    ],
)
def test_common_underground_sheet_is_compared_with_a_note(title: str, note: str) -> None:
    pages = [
        _named(6, title, [0]),
        _named(7, "Корпус 1. Схема 1 этажа", [3600]),
        _named(8, "Корпус 2. Схема 1 этажа", [3600]),
    ]
    heights.add_heights(pages)
    assert _upright(pages[0])["height_mm"] == 3400
    assert _view(pages[0])["part_note"] == note
    # Разные корпуса и под общим листом друг друга не повторяют.
    assert all("repeats" not in _view(p) and "part_note" not in _view(p) for p in pages[1:])


@pytest.mark.parametrize(
    ("first", "second", "apart"),
    [
        ("Корпус 1. Схема", "Корпус 2. Схема", True),
        ("Пристрой 7. Схема", "Пристройка 7. Схема", False),
        ("Схема конструкций корпуса К2 на отм. 0,000", "Корпус 3", True),
        ("Корпуса 1, 2. Подземная часть", "Корпус 2", False),
        ("Корпуса 1-3. Подземная часть", "Корпус 2", False),
        ("Корпус 1. Секция 1", "Корпус 1. Секция 2", True),
        ("Корпус 1", "Корпус 1. Секция 2", False),
        ("Корпус 7", "Пристрой 7", True),
        ("Схема", "Корпус 2", False),
    ],
)
def test_parts_of_the_building(first: str, second: str, apart: bool) -> None:
    assert heights.apart(heights.part(first), heights.part(second)) is apart


def test_unread_pack_has_no_heights_and_is_not_jumped_over() -> None:
    pack = _page(7, [])
    view = pack["diagnostics"]["plan_views"]["views"][0]
    view |= {"reason": "pack_levels_unread", "title_mm": [3600, 7200, 10800]}
    view["plates"]["s1"]["top_mm"] = None
    pages = [_page(6, [0]), pack, _page(8, [14400])]
    heights.add_heights(pages)
    assert _upright(pages[1]) == {"reason": "pack_levels_unread"}
    row = _upright(pages[0])
    assert (row["reason"], row["above"]) == ("pack_levels_unread", "7")
    assert "height_mm" not in row

    # Подпись нижней плиты пачки прочитана: стена под ней кончается у этой плиты.
    view["plates"]["s1"]["top_mm"] = 3600
    heights.add_heights(pages)
    assert _upright(pages[0]) == {"height_mm": 3400, "above": "7"}


def _plan_page(number: int, level: str) -> dict[str, Any]:
    page = _page(number, [])
    page["sheet"] = {"title": f"Схема расположения плиты на отм. {level}"}
    plate = {"s1": {"mm": 200, "top_mm": round(float(level.replace(",", ".")) * 1000)}}
    page["diagnostics"] = {"plates": plate}
    return page


def test_one_bad_page_does_not_drop_the_rest_of_the_volume() -> None:
    pages = [_plan_page(1, "0,000"), _plan_page(2, "+3,600"), _plan_page(3, "+7,200")]
    masks = [[dict(e) for e in p["elements"]] for p in pages]

    def read(page: pymupdf.Page) -> list[Line]:
        if page.number == 1:
            raise RuntimeError("cannot parse the content stream")
        return [Line(pages[page.number or 0]["sheet"]["title"], (100, 20, 380, 32))]

    with pymupdf.open() as pdf:
        for _ in pages:
            pdf.new_page()
        heights.add_plan_views(pdf, pages, read)
    assert [p["elements"] for p in pages] == masks
    plans = [p["diagnostics"]["plan_views"] for p in pages]
    assert plans[1] == {"views": [], "failed": "RuntimeError"}
    assert [p.get("failed") for p in plans] == [None, "RuntimeError", None]
    # Высота через отказавший лист до дальней плиты не берётся: только справка с причиной.
    assert _upright(pages[0]) == {"reason": "sheet_unread", "above": "2", "candidate_mm": 7000}


def test_failure_leaves_the_masks_alone() -> None:
    # Запись без сведений о листе: счёт отказывает, маски тома остаются.
    page = _page(1, [0])
    masks = [dict(e) for e in page["elements"]]
    with pymupdf.open() as pdf:
        pdf.new_page()
        heights.add_plan_views(pdf, [page], lambda _: [])
    assert page["elements"] == masks
    assert page["diagnostics"]["plan_views"] == {"views": [], "failed": "KeyError"}
