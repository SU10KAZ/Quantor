"""Лист с наклонными осями в сетке тома: поворот учтён один раз, угол без основания — отказ.

PYTHONPATH как у test_monolith_scale.
"""

import math
from typing import Any

import monolith_edge_neighbours as neighbours
import monolith_plan_heights as heights
import pytest
from monolith_sheet_places import (
    axes_seat,
    common_marks,
    linked_grid,
    load_volume,
    seat,
    volume_grid,
)

type Point = tuple[float, float]

K = 100.0
# Место осей здания, мм: вторые оси повёрнуты к основным на 7°.
ROWS: dict[str, dict[str, float]] = {
    "x_pt": {"1": 0.0, "2": 10_000.0, "3": 20_000.0},
    "y_pt": {"А": 0.0, "Б": 10_000.0, "В": 20_000.0},
}
SECOND: dict[str, dict[str, float]] = {
    "x_pt": {"4": 30_000.0, "5": 40_000.0},
    "y_pt": {"Г": 0.0, "Д": 10_000.0},
}
SECOND_DEG = 7.0


def _turn(point: Point, deg: float) -> Point:
    """Пункты листа → оси с наклоном deg, как пишет движок."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return point[0] * c + point[1] * s, point[1] * c - point[0] * s


class _Paper:
    """Лист: здание повёрнуто на `tilt` вокруг начала листа и сдвинуто на `at` пунктов."""

    def __init__(self, tilt: float = 0.0, at: Point = (300.0, 900.0)) -> None:
        self.tilt, self.at = tilt, at

    def point(self, x: float, y: float) -> Point:
        """Место здания в мм → пункты листа, ось y листа вниз."""
        u, v = _turn((x / K, -y / K), -self.tilt)
        return self.at[0] + u, self.at[1] + v

    def axes(self, rows: dict[str, dict[str, float]] = ROWS, own: float = 0.0) -> dict[str, Any]:
        """Сетка листа в осях, повёрнутых на полный наклон своего семейства."""
        deg = self.tilt + own

        def place(x: float, y: float) -> Point:
            return _turn(self.point(*_turn((x, y), own)), deg)

        found: dict[str, Any] = {
            "x_pt": {name: place(x, 0)[0] for name, x in rows["x_pt"].items()},
            "y_pt": {name: place(0, y)[1] for name, y in rows["y_pt"].items()},
            "rotation_deg": 0,
        }
        return found | ({"tilt_deg": deg} if deg else {})

    def box(self, x: float, y: float, u: float, v: float) -> list[list[list[list[float]]]]:
        return [[[list(self.point(*p)) for p in ((x, y), (u, y), (u, v), (x, v), (x, y))]]]


def _page(
    number: int, top: int, paper: _Paper, *boxes: tuple[Any, ...], **axes: object
) -> dict[str, Any]:
    """Лист с плитами и вертикалями по местам здания: класс и четыре координаты, мм."""
    elements: list[dict[str, Any]] = [
        {
            "id": f"e{i}",
            "class": cls,
            "polygons_pt": paper.box(*place),
            "details": {},
        }
        for i, (cls, *place) in enumerate(boxes)
    ]
    plates = {e["id"]: {"mm": 300, "top_mm": top} for e in elements if e["class"] == "slab"}
    view = {"roi": None, "title": "", "floors": [], "tops_mm": [top], "plates": plates}
    region = {"roi": 1, "second_axes": [paper.axes(SECOND, SECOND_DEG)]}
    return {
        "page": number,
        "scale": {"mm_per_pt": K},
        "axes": paper.axes() | axes,
        "elements": elements,
        "diagnostics": {"plan_views": {"views": [view]}, "region_candidates": [region]},
    }


def _row(page: dict[str, Any], key: str = "e0") -> dict[str, Any]:
    ((row,),) = [v["uprights"][key] for v in page["diagnostics"]["plan_views"]["views"]]
    return dict(row)


STRAIGHT = _Paper()
TILTED = [_Paper(5.0, (900.0, 300.0)), _Paper(-12.0, (100.0, 1500.0))]


@pytest.mark.parametrize("paper", [STRAIGHT, *TILTED])
def test_axis_crossing_of_the_page_lands_on_the_node_of_the_grid(paper: _Paper) -> None:
    grid = volume_grid([(STRAIGHT.axes(), K)])
    home = seat(STRAIGHT.axes(), grid, K)
    place = seat(paper.axes(), grid, K)
    assert home is not None and place is not None
    for x, y in ((0, 0), (20_000, 0), (10_000, 20_000)):
        spots = [
            (m[0] * u + m[1] * v + m[4], m[2] * u + m[3] * v + m[5])
            for m, (u, v) in ((home, STRAIGHT.point(x, y)), (place, paper.point(x, y)))
        ]
        assert spots[0] == pytest.approx(spots[1], abs=0.01)


@pytest.mark.parametrize("tilt", [0.0, 5.0, -12.0])
def test_quarter_turn_and_tilt_are_read_together(tilt: float) -> None:
    """У записи с `rotation_deg = 90` ряды переставлены: x_pt идёт вдоль второй оси листа."""
    paper = _Paper(tilt + 90)
    axes = {
        "x_pt": {n: _turn(paper.point(x, 0), tilt)[1] for n, x in ROWS["x_pt"].items()},
        "y_pt": {n: _turn(paper.point(0, y), tilt)[0] for n, y in ROWS["y_pt"].items()},
        "rotation_deg": 90,
        "tilt_deg": tilt,
    }
    grid = volume_grid([(STRAIGHT.axes(), K)])
    home, place = seat(STRAIGHT.axes(), grid, K), seat(axes, grid, K)
    assert home is not None and place is not None
    for x, y in ((0, 0), (20_000, 0), (10_000, 20_000)):
        spots = [
            (m[0] * u + m[1] * v + m[4], m[2] * u + m[3] * v + m[5])
            for m, (u, v) in ((home, STRAIGHT.point(x, y)), (place, paper.point(x, y)))
        ]
        assert spots[0] == pytest.approx(spots[1], abs=0.01)


def test_marks_are_seated_in_their_own_axes() -> None:
    """Сетка тома растёт по маркам: поворот листа к координатам марок не применяется."""
    paper = TILTED[0]
    more = {"x_pt": {**ROWS["x_pt"], "9": 35_000.0}, "y_pt": ROWS["y_pt"]}
    straight = {"x_pt": ROWS["x_pt"], "y_pt": {**ROWS["y_pt"], "Ж": 35_000.0}}
    views = [(paper.axes(more), K), (STRAIGHT.axes(straight), K)]
    for grid in (volume_grid(views), linked_grid(volume_grid(views[:1]), views[1:])):
        assert grid["9"][2] - grid["1"][2] == pytest.approx(35_000, abs=0.01)
        assert grid["Ж"][2] - grid["А"][2] == pytest.approx(35_000, abs=0.01)
        for axes, k in views:
            place = axes_seat(axes, grid, k)
            assert place is not None and common_marks(axes, grid, place)[2] < 0.01


@pytest.mark.parametrize("paper", TILTED)
def test_neighbour_volume_is_turned_once(paper: _Paper) -> None:
    grid = volume_grid([(STRAIGHT.axes(), K)])
    placed = neighbours._place(paper.axes(), grid, K)
    assert placed is not None
    assert placed[1] == seat(paper.axes(), grid, K)
    assert placed[0] == axes_seat(paper.axes(), grid, K) != placed[1]


def test_straight_page_keeps_the_same_numbers() -> None:
    grid = volume_grid([(STRAIGHT.axes(), K)])
    axes = STRAIGHT.axes()
    assert seat(axes, grid, K) == axes_seat(axes, grid, K) == seat({**axes, "tilt_deg": 0}, grid, K)


@pytest.mark.parametrize("paper", TILTED)
def test_plates_of_tilted_and_straight_sheets_coincide(paper: _Paper) -> None:
    plate = ("slab", 0, 0, 20_000, 12_000)
    first, second = load_volume("A", [_page(1, 0, STRAIGHT, plate), _page(2, 0, paper, plate)])
    (a,), (b,) = first.plates, second.plates
    assert a.symmetric_difference(b).area < 1e-6 * a.area


# Три вида одного узла на разных местах своих листов: колонна, её этаж выше и плита над ней.
COLUMN = (19_000, 9_000, 19_500, 9_500)
EDGE = (0, 0, 20_000, 20_000)


def _storeys(*papers: _Paper) -> list[dict[str, Any]]:
    first, second, third = papers
    return [
        _page(1, 0, first, ("wall", *COLUMN)),
        _page(2, 4500, second, ("wall", *COLUMN), ("slab", *EDGE)),
        _page(3, 10_800, third, ("slab", 0, 0, 40_000, 40_000)),
    ]


def test_column_meets_its_own_plate_and_is_counted_once() -> None:
    pages = _storeys(
        _Paper(5.0, (1200.0, 200.0)), _Paper(5.0, (300.0, 900.0)), _Paper(5.0, (1200.0, 200.0))
    )
    heights.add_heights(pages)
    # Без поворота место плиты уезжает, и колонна проходит сквозь неё до верхнего листа.
    assert _row(pages[0]) == {"height_mm": 4200, "above": "2"}
    assert _row(pages[1]) == {"height_mm": 6000, "above": "3"}


def test_repeat_is_found_on_a_tilted_sheet() -> None:
    column = ("wall", *COLUMN)
    pages = [_page(1, 0, STRAIGHT, column), _page(2, 0, TILTED[0], column)]
    heights.add_heights(pages)
    (view,) = pages[1]["diagnostics"]["plan_views"]["views"]
    assert [r["sheet"] for r in view["repeats"]["e0"]] == ["1"]
    assert view["uprights"]["e0"] == []


@pytest.mark.parametrize("tilt", [None, math.nan, math.inf, 60.0, "5", True])
def test_tilt_without_an_angle_has_no_place(tilt: object) -> None:
    pages = _storeys(STRAIGHT, TILTED[0], STRAIGHT)
    pages[1]["axes"]["tilt_deg"] = tilt
    grid = volume_grid([(STRAIGHT.axes(), K)])
    assert seat(pages[1]["axes"], grid, K) is None
    assert volume_grid([(pages[1]["axes"], K)]) == {}
    heights.add_heights(pages)
    assert _row(pages[1]) == {"reason": "tilt_unproved"}
    # Его плита могла быть ближе: перескочить через лист нельзя.
    row = _row(pages[0])
    assert (row["reason"], row["above"], row["candidate_mm"]) == ("tilt_unproved", "2", 10_500)


def _misread(paper: _Paper, by: float) -> dict[str, Any]:
    """Сетка, угол которой прочитан с ошибкой: свои ряды стоят ровно, вторая сетка — нет."""
    wrong = _Paper(paper.tilt + by, paper.at)
    return wrong.axes()


def test_angle_refuted_by_the_second_grid_has_no_place() -> None:
    papers = [_Paper(5.0, (300.0, 900.0)), _Paper(5.0, (1200.0, 200.0)), _Paper(5.0)]
    pages = _storeys(*papers)
    pages[1]["axes"] = _misread(papers[1], 1.0)
    heights.add_heights(pages)
    assert _row(pages[1]) == {"reason": "tilt_unproved"}
    assert _row(pages[0])["reason"] == "tilt_unproved"


def test_dispute_of_two_angles_leaves_both_without_a_place() -> None:
    papers = [_Paper(5.0, (300.0, 900.0)), _Paper(5.0, (1200.0, 200.0)), _Paper(5.0)]
    pages = _storeys(*papers)[:2]
    pages[1]["axes"] = _misread(papers[1], 1.0)
    heights.add_heights(pages)
    assert [_row(p) for p in pages] == [{"reason": "tilt_unproved"}] * 2


def _view(page: dict[str, Any]) -> dict[str, Any]:
    (view,) = page["diagnostics"]["plan_views"]["views"]
    return dict(view)


HELD = {"mm": None, "candidate_mm": 300, "top_mm": 0}


def test_plate_of_a_sheet_without_a_place_is_a_reference_only() -> None:
    """Повтора у листа без места не найти: одна плита на двух листах посчиталась бы дважды."""
    edge = ("slab", *EDGE)
    pages = [_page(1, 0, STRAIGHT, edge), _page(2, 0, TILTED[0], edge)]
    pages[1]["axes"]["tilt_deg"] = None
    heights.add_heights(pages)
    first, second = map(_view, pages)
    assert first["plates"]["e0"] == {"mm": 300, "top_mm": 0} and "reason" not in first
    assert second["plates"]["e0"] == HELD | {"reason": "tilt_unproved"}
    # Отметка вида прочитана, но балки и капители по ней не считают: причина — у вида.
    assert (second["tops_mm"], second["reason"]) == ([0], "tilt_unproved")


def test_plate_of_a_sheet_with_a_refuted_angle_is_a_reference_only() -> None:
    papers = [_Paper(5.0, (300.0, 900.0)), _Paper(5.0, (1200.0, 200.0)), _Paper(5.0)]
    pages = _storeys(*papers)
    pages[1]["axes"] = _misread(papers[1], 1.0)
    heights.add_heights(pages)
    assert _view(pages[1])["plates"]["e1"] == HELD | {"top_mm": 4500, "reason": "tilt_unproved"}
    assert _view(pages[2])["plates"]["e0"]["mm"] == 300


def test_own_reason_of_the_plate_and_of_the_view_is_kept() -> None:
    pages = [_page(1, 0, STRAIGHT, ("slab", *EDGE)), _page(2, 0, TILTED[0], ("slab", *EDGE))]
    pages[1]["axes"]["tilt_deg"] = None
    view = pages[1]["diagnostics"]["plan_views"]["views"][0]
    unread = {"mm": None, "top_mm": None, "reason": "no_label"}
    view |= {"tops_mm": [], "reason": "pack_levels_unread", "plates": {"e0": dict(unread)}}
    heights.add_heights(pages)
    assert (view["plates"], view["reason"]) == ({"e0": unread}, "pack_levels_unread")
