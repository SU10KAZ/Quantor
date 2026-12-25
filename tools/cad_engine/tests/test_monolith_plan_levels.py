"""Сведения о виде для счёта: этажи, отметки пачки и толщина плиты только по напечатанному."""

from collections.abc import Iterator, Sequence
from typing import Any

import monolith_plan_levels as levels
import pymupdf
import pytest
from cad_monolith.plan_evidence import Line

TITLE = "Схема расположения несущих конструкций"


@pytest.fixture
def page() -> Iterator[pymupdf.Page]:
    with pymupdf.open() as pdf:
        yield pdf.new_page(width=500, height=400)


def _box(x: float, y: float, u: float, v: float) -> list[list[list[list[float]]]]:
    return [[[[x, y], [u, y], [u, v], [x, v], [x, y]]]]


def _record(plate: dict[str, Any] | None = None, *extra: dict[str, Any]) -> dict[str, Any]:
    slab = {"id": "s1", "class": "slab", "polygons_pt": _box(100, 100, 400, 300), "details": {}}
    return {
        "page": 5,
        "sheet": {"title": TITLE},
        "scale": {"mm_per_pt": 100.0},
        "axes": {"x_pt": {"1": 100, "2": 400}, "y_pt": {"А": 300, "Б": 100}},
        "elements": [slab, *extra],
        "diagnostics": {"plates": {"s1": plate or {"mm": 200, "top_mm": 25400, "labels": 1}}},
    }


def _stack(x: float, bottom: float, marks: Sequence[str], depth: str = "t=200") -> list[Line]:
    """Подпись толщины и столбец отметок над ней, нижняя отметка — ближняя."""
    rows = [Line(depth, (x, bottom, x + 30, bottom + 10))]
    for i, mark in enumerate(marks, 1):
        rows.append(Line(mark, (x, bottom - 14 * i, x + 30, bottom - 14 * i + 10)))
    return rows


@pytest.mark.parametrize(
    ("text", "floors"),
    [
        ("6-12 этажей на отм. +25,400", [6, 7, 8, 9, 10, 11, 12]),
        ("13 и 14 этажей", [13, 14]),
        ("−2-го этажа", [-2]),
        ("5 этажа", [5]),
        # Обратный порядок, разрыв и две записи этажей ответом не считаются.
        ("12-6 этажей", []),
        ("6, 9 этажей", []),
        ("5 этажа и 7 этажа", []),
        ("плиты покрытия", []),
    ],
)
def test_floors_come_from_one_unbroken_record(text: str, floors: list[int]) -> None:
    assert levels.title_floors(f"{TITLE} {text}") == floors


def test_title_levels_keep_sign_and_the_shortened_record() -> None:
    assert levels.title_levels("этажа на отм. -3,550 и +0.000") == ([-3550, 0], False)
    assert levels.title_levels("на отм. +25,400, ..., +47,000") == ([25400, 47000], True)
    # Число вне перечня отметок — не отметка.
    assert levels.title_levels("в осях 1,250") == ([], False)


def test_single_floor_takes_the_level_of_its_own_label(page: pymupdf.Page) -> None:
    lines = [Line(f"{TITLE} 6 этажа на отм. +25,400, +25,600", (100, 20, 380, 32))]
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["floors"], view["tops_mm"], view["source"]) == ([6], [25400], "label")
    assert view["plates"]["s1"] == {"mm": 200, "top_mm": 25400}

    # Без подписи две отметки заголовка — выбор, которого движок не делает.
    (view,) = levels.plan_views(page, lines, _record({"mm": None, "top_mm": None}))["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "ambiguous_levels")


def test_pack_needs_every_level(page: pymupdf.Page) -> None:
    head = Line(f"{TITLE} 6-8 этажей на отм. +25,400, ..., +32,600", (100, 20, 420, 32))
    record = _record({"mm": 200, "top_mm": None})
    (view,) = levels.plan_views(page, [head], record)["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "pack_levels_unread")

    column = _stack(200, 240, ("+25,400", "+29,000", "+32,600"))
    (view,) = levels.plan_views(page, [head, *column], record)["views"]
    assert (view["tops_mm"], view["source"]) == ([25400, 29000, 32600], "label_column")
    assert "reason" not in view and "note" not in view

    # Столбец не сходится с краями заголовка: ни того, ни другого движок не выбирает.
    other = _stack(200, 240, ("+25,400", "+29,000", "+36,200"))
    (view,) = levels.plan_views(page, [head, *other], record)["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "pack_levels_unread")

    # Отметок больше, чем этажей в заголовке: считаются отметки, расхождение видно.
    more = _stack(200, 240, ("+25,400", "+27,000", "+29,000", "+32,600"))
    (view,) = levels.plan_views(page, [head, *more], record)["views"]
    assert (len(view["tops_mm"]), view["note"]) == (4, "count_differs")


@pytest.mark.parametrize(
    "floors",
    [
        "3-5, 7-9 этажей на отм. +25,400, +29,000, +32,600, +39,800, +43,400, +47,000",
        "6, 8 этажей на отм. +25,400, +32,600",
        "типового этажа на отм. +25,400, +29,000, +32,600",
        "типового этажа на отм. +25,400",
        "3-го и 4-го этажей на отм. +25,400, +29,000",
        "с 3 по 5 этаж на отм. +25,400",
        "5 этажа и 7 этажа на отм. +25,400",
    ],
)
def test_pack_with_an_unread_record_of_floors_is_not_one_plate(
    page: pymupdf.Page, floors: str
) -> None:
    # Подпись плиты названа отметкой первого этажа: сколько этажей в пачке, она не говорит.
    head = Line(f"{TITLE} {floors}", (100, 20, 480, 32))
    (view,) = levels.plan_views(page, [head], _record())["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "pack_levels_unread")

    # Столбец у подписи называет отметку каждой плиты: запись этажей для счёта не нужна.
    marks = levels.title_levels(head.text)[0]
    if len(marks) > 1:
        column = _stack(200, 240, [f"+{z // 1000},{z % 1000:03}" for z in marks])
        (view,) = levels.plan_views(page, [head, *column], _record())["views"]
        assert (view["tops_mm"], view["source"]) == (marks, "label_column")


@pytest.mark.parametrize(
    ("place", "tops", "note"),
    [
        # Уступы одной плиты: этаж один, его подпись и отметка — доказательство.
        ("1 этажа на отм. +25,400, +25,240, +24,710", [25400], None),
        ("тех. этажа на отм. +25,400, +25,700", [25400], None),
        # Без слова «этаж» вторая отметка может быть и уступом, и второй плитой.
        ("плиты покрытия на отм. +25,400, +28,900", [25400], "title_levels_left"),
        ("плиты покрытия на отм. +25,400", [25400], None),
    ],
)
def test_levels_of_one_plate_do_not_make_a_pack(
    page: pymupdf.Page, place: str, tops: list[int], note: str | None
) -> None:
    lines = [Line(f"{TITLE} {place}", (100, 20, 480, 32))]
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["tops_mm"], view.get("note")) == (tops, note)


def test_pack_with_fewer_levels_than_floors_is_unread(page: pymupdf.Page) -> None:
    head = Line(f"{TITLE} 6-12 этажей на отм. +25,400, ..., +39,800", (100, 20, 420, 32))
    column = _stack(200, 260, ("+25,400", "+29,000", "+32,600", "+36,200", "+39,800"))
    record = _record({"mm": 200, "top_mm": None})
    (view,) = levels.plan_views(page, [head, *column], record)["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "pack_levels_unread")
    assert "note" not in view


def test_label_outside_the_plate_is_only_a_reference(page: pymupdf.Page) -> None:
    head = Line(f"{TITLE} 6-8 этажей на отм. +25,400, ..., +32,600", (100, 20, 420, 32))
    outside = _stack(430, 240, ("+25,400", "+29,000", "+32,600"))
    record = _record({"mm": None, "top_mm": None, "reason": "no_label"})
    (view,) = levels.plan_views(page, [head, *outside], record)["views"]
    assert view["tops_mm"] == [25400, 29000, 32600]
    plate = view["plates"]["s1"]
    assert (plate["mm"], plate["reason"], plate["candidate_mm"]) == (None, "no_label", 200)


def test_plate_without_its_own_label_does_not_borrow_the_thickness(page: pymupdf.Page) -> None:
    second = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(410, 100, 440, 300),
        "details": {},
    }
    record = _record(None, second)
    record["diagnostics"]["plates"]["s2"] = {"mm": None, "top_mm": None, "reason": "no_label"}
    lines = [Line(f"{TITLE} 6 этажа на отм. +25,400", (100, 20, 380, 32))]
    (view,) = levels.plan_views(page, lines, record)["views"]
    plate = view["plates"]["s2"]
    assert (plate["mm"], plate["candidate_mm"]) == (None, 200)


def test_disputed_edge_never_becomes_a_counted_plate(page: pymupdf.Page) -> None:
    ring = _box(100, 100, 400, 300)[0][0]
    inner = _box(104, 104, 396, 296)[0][0]
    record = _record()
    record["elements"] = [
        {
            "id": "u1",
            "class": "review",
            "polygons_pt": [[ring, inner]],
            "details": {"reason": "slab_unconfirmed"},
        }
    ]
    lines = [
        Line(f"{TITLE} 6 этажа на отм. +25,400", (100, 20, 380, 32)),
        *_stack(200, 240, ("+25,400",)),
    ]
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view["plates"]["u1"] == {"mm": 200, "top_mm": 25400, "confirmed": False}


def test_scheme_without_masks_is_named(page: pymupdf.Page) -> None:
    lines = [
        Line(f"{TITLE} 6 этажа на отм. +25,400", (100, 60, 380, 72)),
        Line("Схема расположения плиты покрытия на отм. +28,100", (100, 340, 380, 352)),
        Line("Схема расположения стальных балок", (100, 370, 380, 382)),
    ]
    found = levels.plan_views(page, lines, _record())
    assert [v["title"] for v in found["views"]] == [lines[0].text]
    assert found["without_masks"] == [lines[1].text]
