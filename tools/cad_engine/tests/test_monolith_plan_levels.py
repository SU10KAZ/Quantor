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
    slab = {
        "id": "s1",
        "class": "slab",
        "polygons_pt": _box(100, 100, 400, 300),
        "details": {},
    }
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
        ("+4-го этажа", [4]),
        ("с +9-го по +11-й этаж", [9, 10, 11]),
        ("+5-го и +6-го этажей", [5, 6]),
        ("с +17-го по +20-й этаж", [17, 18, 19, 20]),
        ("+3-го этажа на отм. +9.450", [3]),
        # Подземный этаж в паре, разрыв и номер, прочитанный не весь.
        ("−1-го и +1-го этажей", []),
        ("+5-го и +9-го этажей", []),
        ("с -2-го по +1-й этаж", []),
        ("с +9-го по 11-й этаж", []),
        ("с пятого по +7-й этаж", []),
        ("от плиты +4-го до плиты +5-го этажа", []),
        ("+5-го этажа и +7-го этажа", []),
        ("типовых этажей с +9-го", []),
        ("+5-го этажей", []),
        # Дефис перед окончанием напечатан не всегда: пачка не должна стать одной плитой.
        ("4-7го этажа", [4, 5, 6, 7]),
        ("5го этажа", [5]),
        # Число у отметки — не этаж.
        ("технического этажа на отм. +13 050", []),
    ],
)
def test_floors_come_from_one_unbroken_record(text: str, floors: list[int]) -> None:
    assert levels.title_floors(f"{TITLE} {text}") == floors


def test_title_levels_keep_sign_and_the_shortened_record() -> None:
    assert levels.title_levels("этажа на отм. -3,550 и +0.000") == ([-3550, 0], False)
    assert levels.title_levels("на отм. +25,400, ..., +47,000") == (
        [25400, 47000],
        True,
    )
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
        "−1-го и +1-го этажа на отм. +25,400",
        "с -2-го по +1-й этаж на отм. +25,400",
        "+5-го этажа и +7-го этажа на отм. +25,400",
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
    assert (plate["mm"], plate["reason"], plate["candidate_mm"]) == (
        None,
        "no_label",
        200,
    )


@pytest.mark.parametrize(
    ("answer", "candidate"),
    [
        # Подписан только залитый участок плиты: его 500 мм — не справка о плите.
        ({"mm": None, "top_mm": None, "reason": "zone_labels"}, None),
        # Справку движка о незалитой части подпись участка не заменяет.
        (
            {
                "mm": None,
                "top_mm": None,
                "reason": "labels_conflict",
                "candidate_mm": 200,
            },
            200,
        ),
        # То же у плиты, площадь которой не определена из-за невырезанного проёма.
        (
            {
                "mm": None,
                "top_mm": None,
                "reason": "covered_opening",
                "candidate_mm": 200,
            },
            200,
        ),
    ],
)
def test_label_of_a_painted_zone_is_not_a_reference_for_the_plate(
    page: pymupdf.Page, answer: dict[str, Any], candidate: int | None
) -> None:
    head = Line(f"{TITLE} 6 этажа на отм. +25,400", (100, 20, 380, 32))
    inside = _stack(200, 260, ("+25,400",), "t=500")
    (view,) = levels.plan_views(page, [head, *inside], _record(answer))["views"]
    plate = view["plates"]["s1"]
    assert view["tops_mm"] == [25400]
    assert (plate["mm"], plate.get("candidate_mm")) == (None, candidate)


def test_plate_without_its_own_label_does_not_borrow_the_thickness(
    page: pymupdf.Page,
) -> None:
    second = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(410, 100, 440, 300),
        "details": {},
    }
    record = _record(None, second)
    record["diagnostics"]["plates"]["s2"] = {
        "mm": None,
        "top_mm": None,
        "reason": "no_label",
    }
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


def _printed(*rows: tuple[float, str, str]) -> list[Line]:
    """Подпись «тщ. плиты N мм» с отметкой над ней."""
    lines: list[Line] = []
    for x, top, depth in rows:
        lines += [
            Line(top, (x + 20, 190, x + 50, 200)),
            Line(depth, (x, 202, x + 70, 212)),
        ]
    return lines


@pytest.mark.parametrize(
    ("text", "floors"),
    [
        ("План платы и схема вертикальных элементов +4-го этажа - Корпус 1", [4]),
        (
            "План плиты и схема вертикальных элементов с +9-го по +11-й этаж",
            [9, 10, 11],
        ),
        ("План плиты и схема вертикальных элементов +5-го и +6-го этажей", [5, 6]),
    ],
)
def test_printed_thickness_and_signed_floors_give_a_counted_plate(
    page: pymupdf.Page, text: str, floors: list[int]
) -> None:
    tops = {str(f): 13050 + 3600 * i for i, f in enumerate(floors)}
    record = _record()
    record["diagnostics"] = {
        "plan_evidence": {
            "roi": 1,
            "floors": floors,
            "thickness_mm": [220],
            "tops_mm": tops,
            "source": "table" if len(floors) > 1 else "plan",
            "conflict": False,
        }
    }
    lines = [
        Line(text, (100, 20, 480, 44)),
        *_printed((200, "+13.050", "тщ. плиты 220 мм")),
    ]
    # Образец в легенде и строка штампа к плите не относятся.
    lines += [
        Line("тщ. плиты 1600 мм", (420, 350, 490, 360)),
        Line(text, (400, 380, 490, 389)),
    ]
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert (view["title"], view["floors"], view["tops_mm"]) == (
        text,
        floors,
        list(tops.values()),
    )
    plate = view["plates"]["s1"]
    assert (plate["mm"], plate["top_mm"], plate["source"]) == (220, 13050, "label")


def test_place_of_the_same_fill_takes_the_thickness_with_its_own_basis(
    page: pymupdf.Page,
) -> None:
    lines = [Line(TITLE + " 5 этажа на отм. +25,400", (100, 20, 400, 32))]
    lines += _printed((120, "+25.400", "тщ. плиты 200 мм"))
    near = {"id": "s2", "class": "slab", "polygons_pt": _box(410, 100, 450, 200)}
    far = {
        "id": "s3",
        "class": "slab",
        "polygons_pt": _box(410, 210, 450, 300),
        "details": {},
    }
    record = _record(None, near | {"details": {"fill": 1}}, far)
    record["elements"][0]["details"] = {"fill": 1}
    del record["diagnostics"]["plates"]
    (view,) = levels.plan_views(page, lines, record)["views"]
    found = {k: (v["mm"], v["top_mm"], v.get("source")) for k, v in view["plates"].items()}
    assert found["s1"] == (200, 25400, "label")
    assert found["s2"] == (200, 25400, "same_fill")
    # Другая заливка чужой толщины не получает.
    assert found["s3"] == (None, None, None) and view["plates"]["s3"]["reason"] == "no_label"
    # Две подписанные части одной заливки спорят: третьей ничего не достаётся.
    record["elements"][2]["details"] = {"fill": 1}
    lines += [
        Line("+25.400", (412, 220, 445, 230)),
        Line("тщ. плиты 300 мм", (412, 232, 448, 242)),
    ]
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view["plates"]["s2"]["mm"] is None


@pytest.mark.parametrize("reason", ["zone_labels", "covered_opening", "labels_conflict"])
def test_same_fill_does_not_override_a_named_refusal(page: pymupdf.Page, reason: str) -> None:
    # Толщина соседней заливки — для места без подписи. Отказ движка с причиной остаётся отказом.
    refusal = {"mm": None, "top_mm": None, "reason": reason}
    near: dict[str, Any] = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(410, 100, 450, 200),
    }
    near["details"] = {"fill": 1}
    record = _record({"mm": 200, "top_mm": 25400, "source": "label"}, near)
    record["elements"][0]["details"] = {"fill": 1}
    record["diagnostics"]["plates"]["s2"] = refusal
    head = Line(TITLE + " 5 этажа на отм. +25,400", (100, 20, 400, 32))
    (view,) = levels.plan_views(page, [head], record)["views"]
    assert view["plates"]["s2"] == refusal
    assert view["plates"]["s1"]["mm"] == 200


def test_disputed_place_of_the_fill_leaves_the_others_without_thickness(
    page: pymupdf.Page,
) -> None:
    lines = [Line(TITLE + " 5 этажа на отм. +25,400", (100, 20, 400, 32))]
    lines += _printed((120, "+25.400", "тщ. плиты 200 мм"))
    fill = {"class": "slab", "details": {"fill": 1}}
    near = fill | {"id": "s2", "polygons_pt": _box(410, 100, 450, 200)}
    far = fill | {"id": "s3", "polygons_pt": _box(410, 210, 480, 300)}
    record = _record(None, near, far)
    record["elements"][0]["details"] = {"fill": 1}
    del record["diagnostics"]["plates"]
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert [view["plates"][k].get("source") for k in ("s2", "s3")] == ["same_fill"] * 2
    # На третьем месте той же заливки спорят толщины или отметки: второму ничего не достаётся.
    for top, mm in (("+25.400", 300), ("+25.700", 200)):
        lines_of_far = [
            Line("+25.400", (412, 220, 445, 230)),
            Line("тщ. плиты 200 мм", (412, 232, 478, 242)),
            Line(top, (412, 260, 445, 270)),
            Line(f"тщ. плиты {mm} мм", (412, 272, 478, 282)),
        ]
        (view,) = levels.plan_views(page, [*lines, *lines_of_far], record)["views"]
        assert view["plates"]["s1"]["mm"] == 200
        assert view["plates"]["s2"]["mm"] is None
        assert view["plates"]["s2"]["reason"] == "no_label"


def test_different_printed_thicknesses_or_levels_are_not_chosen(
    page: pymupdf.Page,
) -> None:
    record = _record()
    record["diagnostics"] = {}
    head = Line("План плиты и схема вертикальных элементов +21-го этажа", (100, 20, 480, 44))
    two = _printed((120, "+74.380", "тщ. плиты 350 мм"), (260, "+74.280", "тщ. плиты 250 мм"))
    (view,) = levels.plan_views(page, [head, *two], record)["views"]
    plate = view["plates"]["s1"]
    assert (plate["mm"], plate["reason"], view["tops_mm"]) == (
        None,
        "labels_conflict",
        [],
    )

    title = Line("План плиты и вертикальных элементов на отм. +4.950", (100, 20, 480, 44))
    two = _printed((120, "+4.850", "тщ. плиты 200 мм"), (260, "+4.700", "тщ. плиты 200 мм"))
    (view,) = levels.plan_views(page, [title, *two], record)["views"]
    assert (view["plates"]["s1"]["mm"], view["tops_mm"]) == (200, [])
    assert view["reason"] == "ambiguous_levels"
    assert view["tops_disputed"] is True

    # Таблица листа отметки подписи не знает: спор, а не выбор таблицы.
    head = Line(
        "План плиты и схема вертикальных элементов +5-го и +6-го этажей",
        (100, 20, 480, 44),
    )
    proof = {"floors": [5, 6], "tops_mm": {"5": 16650, "6": 20250}, "source": "table"}
    record["diagnostics"] = {"plan_evidence": proof}
    for mark, tops in (("+20.250", [16650, 20250]), ("+17.000", [])):
        lines = [head, *_printed((120, mark, "тщ. плиты 220 мм"))]
        (view,) = levels.plan_views(page, lines, record)["views"]
        assert (view["tops_mm"], view.get("reason")) == (
            tops,
            None if tops else "ambiguous_levels",
        )
        assert view["plates"]["s1"]["mm"] == 220


def test_label_inside_two_overlapping_plates_belongs_to_none(
    page: pymupdf.Page,
) -> None:
    second = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(250, 100, 450, 300),
        "details": {},
    }
    record = _record(None, second)
    record["diagnostics"] = {}
    head = Line("План плиты +4-го этажа", (100, 20, 480, 44))
    labels = _printed((260, "+13.050", "тщ. плиты 220 мм"), (410, "+13.050", "тщ. плиты 250 мм"))
    labels[-2:] = [Line(s.text, (s.bounds[0] - 5, *s.bounds[1:])) for s in labels[-2:]]
    (view,) = levels.plan_views(page, [head, *labels], record)["views"]
    plates = view["plates"]
    assert (plates["s1"]["mm"], plates["s1"]["reason"]) == (None, "no_label")
    assert plates["s2"]["mm"] == 250


def test_line_below_continues_the_heading_unless_it_starts_another_scheme() -> None:
    def rows(*texts: str) -> list[str]:
        lines = [Line(t, (100, 20 + 28 * i, 480, 44 + 28 * i)) for i, t in enumerate(texts)]
        found = [h.text for h in levels.headings(lines)]
        # Порядок строк в файле листа заголовков не меняет.
        assert sorted(h.text for h in levels.headings(lines[::-1])) == sorted(found)
        return found

    two = ("План плиты и", "схема вертикальных элементов +4-го этажа")
    assert rows(*two) == [" ".join(two)]
    old = ("Схема расположения плиты", "План плиты 5 этажа")
    assert rows(*old) == [" ".join(old)]
    apart = ("Схема расположения плиты 5 этажа", "Схема расположения плиты 6 этажа")
    assert rows(*apart) == list(apart)


def test_contents_of_the_volume_do_not_name_schemes_without_masks(
    page: pymupdf.Page,
) -> None:
    record = _record()
    record |= {"elements": [], "scale": None, "axes": None}
    listed = Line("План плиты +4-го этажа", (100, 60, 380, 72))
    for text in ("Содержание тома 4.1", "СОДЕРЖАНИЕ ТОМА (продолжение)"):
        head = Line(text, (100, 20, 380, 40))
        assert levels.plan_views(page, [head, listed], record) == {"views": []}
    # Графа таблицы изменений листа содержанием тома не делает.
    for other in ([], [Line("Содержание", (100, 380, 140, 388))]):
        found = levels.plan_views(page, [listed, *other], record)
        assert found == {"views": [], "without_masks": [listed.text]}


def test_masks_with_two_scales_are_not_called_a_scheme_without_masks(
    page: pymupdf.Page,
) -> None:
    record = _record()
    regions = [
        {"roi": 1, "bounds_norm": [0, 0, 0.5, 1], "axes": record["axes"]},
        {"roi": 2, "bounds_norm": [0.5, 0, 1, 1], "axes": record["axes"]},
    ]
    record["elements"][0]["details"] = {"roi": 1}
    record |= {"scale": None, "axes": None}
    scales = {"1.1": {"mm_per_pt": 100.0}, "1.2": {"mm_per_pt": 101.0}}
    record["diagnostics"] = {"region_candidates": regions, "view_scales": scales}
    lines = [
        Line("План плиты антресольного этажа", (20, 20, 230, 32)),
        Line("Схема расположения трансферных балок", (260, 20, 480, 32)),
    ]
    found = levels.plan_views(page, lines, record)
    assert found == {
        "views": [],
        "without_masks": [lines[1].text],
        "unscaled": {"1": lines[0].text},
    }
    # Масштаб один — вид построен, особой причины нет.
    record["diagnostics"]["view_scales"] = {"1.1": {"mm_per_pt": 100.0}}
    found = levels.plan_views(page, lines, record)
    assert [v["title"] for v in found["views"]] == [lines[0].text] and "unscaled" not in found


def _torn(page: pymupdf.Page, x: float, y: float, parts: Sequence[str], size: float = 16) -> None:
    """Жирный заголовок: каждый кусок напечатан дважды со сдвигом меньше точки."""
    font = pymupdf.Font("cjk")
    writer = pymupdf.TextWriter(page.rect)
    for part in parts:
        for shift in (0.0, 0.4):
            writer.append((x + shift, y), part, font=font, fontsize=size)
        x += font.text_length(part, fontsize=size)
    writer.write_text(page)


def _read(page: pymupdf.Page) -> list[Line]:
    """Строки, порванные как в настоящем чтении: каждый кусок захватывает слово соседа."""
    found = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"]).strip()
            found.append(Line(text, tuple(line["bbox"])))
    return found


_PARTS = ("План ", "несущих ", "конструкций 2-", "го этажа")


def test_heading_torn_by_bold_print_is_read_letter_by_letter(
    page: pymupdf.Page,
) -> None:
    _torn(page, 60, 60, _PARTS)
    lines = _read(page)
    whole = "План несущих конструкций 2-го этажа"
    assert len(lines) > 1 and not any(s.text == whole for s in lines)
    (head,) = levels.headings(levels.whole_lines(page, lines))
    assert head.text == whole
    # Двойная печать не удваивает номер: «11» остаётся одиннадцатью, а «1» — единицей.
    for number in ("1", "11", "22"):
        with pymupdf.open() as pdf:
            other = pdf.new_page(width=500, height=400)
            _torn(other, 60, 60, ("План ", "несущих конструкций ", number, "-го этажа"))
            (head,) = levels.headings(levels.whole_lines(other, _read(other)))
            assert levels.title_floors(head.text) == [int(number)]


def test_torn_heading_does_not_take_a_neighbour_text(page: pymupdf.Page) -> None:
    _torn(page, 60, 60, _PARTS)
    # Через промежуток, другим кеглем и на другой строке — чужие надписи.
    _torn(page, 400, 60, ("Узел 1",))
    _torn(page, 60, 90, ("М 1:100",), size=8)
    (head,) = levels.headings(levels.whole_lines(page, _read(page)))
    assert head.text == "План несущих конструкций 2-го этажа"


def test_whole_lines_of_an_ordinary_sheet_stay_as_they_were(page: pymupdf.Page) -> None:
    lines = [
        Line("План плиты 5 этажа", (60, 40, 300, 60)),
        Line("М 1:100", (310, 40, 380, 60)),
    ]
    assert levels.whole_lines(page, lines) == lines


def _stamp(title: str, x: float = 200, y: float = 340) -> list[Line]:
    """Основная надпись: графы подписей слева, «Стадия — Лист — Листов» справа."""
    return [
        Line("Дата", (x, y - 10, x + 20, y - 2)),
        Line("Стадия", (x + 200, y, x + 225, y + 8)),
        Line("Лист", (x + 235, y, x + 250, y + 8)),
        Line("Листов", (x + 260, y, x + 285, y + 8)),
        Line("Конструктивные решения", (x + 40, y + 8, x + 180, y + 16)),
        Line(title, (x + 30, y + 30, x + 190, y + 38)),
    ]


_NAMED = "План несущих конструкций 7-го этажа"


def test_the_only_plan_without_a_heading_takes_the_name_of_the_sheet(
    page: pymupdf.Page,
) -> None:
    found = levels.plan_views(page, _stamp(_NAMED), _record())
    (view,) = found["views"]
    assert (view["title"], view["title_source"]) == (_NAMED, "stamp")
    assert (view["floors"], view["tops_mm"], view["source"]) == ([7], [25400], "label")
    assert "without_masks" not in found
    # Свой заголовок главнее штампа, и пометки источника у него нет.
    head = Line(f"{TITLE} 6 этажа", (100, 40, 400, 60))
    (view,) = levels.plan_views(page, [head, *_stamp(_NAMED)], _record())["views"]
    assert view["floors"] == [6] and "title_source" not in view


@pytest.mark.parametrize(
    "extra",
    [
        # Заголовок чертежа есть, но не у этого плана или не прочитан как схема.
        [Line("План несущих конструкций 8-го этажа", (100, 320, 190, 335))],
        [Line("План элементов в осях 1-5", (100, 40, 400, 60))],
        # Второй штамп: какой из них назвал план, не видно.
        [
            Line("Дата", (10, 90, 30, 98)),
            Line("Стадия", (210, 100, 235, 108)),
            Line("Лист", (245, 100, 260, 108)),
            Line("Листов", (270, 100, 295, 108)),
        ],
    ],
)
def test_sheet_name_does_not_replace_another_heading(page: pymupdf.Page, extra: list[Line]) -> None:
    (view,) = levels.plan_views(page, [*_stamp(_NAMED), *extra], _record())["views"]
    assert (view["title"], view["reason"]) == (None, "no_title")


def test_sheet_name_is_not_taken_without_the_table_of_the_stamp(
    page: pymupdf.Page,
) -> None:
    lines = _stamp(_NAMED)
    for gone in ("Дата", "Стадия", "Листов"):
        rest = [s for s in lines if s.text != gone]
        (view,) = levels.plan_views(page, rest, _record())["views"]
        assert view["reason"] == "no_title"
    (view,) = levels.plan_views(page, _stamp("Разрез 1-1"), _record())["views"]
    assert view["reason"] == "no_title"


def test_sheet_name_is_not_shared_between_two_plans(page: pymupdf.Page) -> None:
    record = _record()
    record["diagnostics"]["region_candidates"] = [
        {"roi": 1, "bounds_norm": [0, 0, 0.5, 0.8]},
        {"roi": 2, "bounds_norm": [0.5, 0, 1, 0.8]},
    ]
    assert all(
        view["title"] is None for view in levels.plan_views(page, _stamp(_NAMED), record)["views"]
    )


def test_sheet_name_in_dispute_with_the_plan_is_refused(page: pymupdf.Page) -> None:
    # Подписи плит с разницей в этаж: на листе два плана.
    other = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(410, 100, 480, 300),
        "details": {},
    }
    record = _record(None, other)
    record["diagnostics"]["plates"]["s2"] = {"mm": 200, "top_mm": 28700, "labels": 1}
    found = levels.plan_views(page, _stamp(_NAMED), record)
    (view,) = found["views"]
    assert (view["title"], view["tops_mm"], view["reason"]) == (
        None,
        [],
        "stamp_disputed",
    )
    # Отметка в наименовании — другого этажа.
    (view,) = levels.plan_views(page, _stamp("План плиты покрытия на отм. +31.000"), _record())[
        "views"
    ]
    assert view["reason"] == "stamp_disputed"
    # Таблица листа называет другой этаж.
    record = _record()
    record["diagnostics"]["plan_evidence"] = {
        "source": "table",
        "floors": [8],
        "tops_mm": {},
    }
    (view,) = levels.plan_views(page, _stamp(_NAMED), record)["views"]
    assert view["reason"] == "stamp_disputed"


def test_signed_level_of_an_unbuilt_plate_outranks_the_heading(
    page: pymupdf.Page,
) -> None:
    head = Line(f"{TITLE} на отм. +25.500", (100, 40, 400, 60))
    record = _record()
    record["elements"] = [
        {
            "id": f"w{x}",
            "class": "wall",
            "polygons_pt": _box(x, 100, x + 5, 300),
            "details": {},
        }
        for x in (100, 395)
    ]
    record["diagnostics"] = {}
    sign = [
        Line("тщ. плиты 200 мм", (200, 200, 280, 210)),
        Line("+25.400", (220, 186, 260, 196)),
    ]
    (view,) = levels.plan_views(page, [head, *sign], record)["views"]
    assert (view["tops_mm"], view["source"], view["note"]) == (
        [25400],
        "label",
        "title_differs",
    )
    # Подпись за пределами вида к его плите не относится.
    aside = [
        Line(s.text, (s.bounds[0] + 210, *s.bounds[1:2], s.bounds[2] + 210, s.bounds[3]))
        for s in sign
    ]
    (view,) = levels.plan_views(page, [head, *aside], record)["views"]
    assert (view["tops_mm"], view["source"]) == ([25500], "title")
    # Две разные подписи, ни одна не сходится с заголовком, — выбора нет.
    second = [
        Line("тщ. плиты 250 мм", (200, 260, 280, 270)),
        Line("+25.100", (220, 246, 260, 256)),
    ]
    (view,) = levels.plan_views(page, [head, *sign, *second], record)["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "ambiguous_levels")


def _unbuilt() -> dict[str, Any]:
    """Вид без плиты: в масках только стены по краям."""
    record = _record()
    record["elements"] = [
        {
            "id": f"w{x}",
            "class": "wall",
            "polygons_pt": _box(x, 100, x + 5, 300),
            "details": {},
        }
        for x in (100, 395)
    ]
    record["diagnostics"] = {}
    return record


def _sign(level: str) -> list[Line]:
    return [
        Line("тщ. плиты 200 мм", (200, 200, 280, 210)),
        Line(level, (220, 186, 260, 196)),
    ]


@pytest.mark.parametrize(
    ("named", "level", "tops", "reason"),
    [
        ("5-го этажа на отм. +15.000", "+13.600", [13600], None),
        # Приямок и плита соседнего этажа: чьи вертикали на листе, не видно.
        ("5-го этажа на отм. +15.000", "-4.150", [], "ambiguous_levels"),
        ("5-го этажа на отм. +15.000", "+18.300", [], "ambiguous_levels"),
        # Отметки в заголовке нет — подпись сверить не с чем.
        ("5-го этажа", "-4.150", [], "no_level"),
    ],
)
def test_lone_label_of_an_unbuilt_plate_is_checked_against_the_heading(
    page: pymupdf.Page, named: str, level: str, tops: list[int], reason: str | None
) -> None:
    head = Line(f"{TITLE} {named}", (100, 40, 400, 60))
    (view,) = levels.plan_views(page, [head, *_sign(level)], _unbuilt())["views"]
    assert (view["tops_mm"], view.get("reason")) == (tops, reason)
    assert view.get("note") == ("title_differs" if tops else None)
    lines = [*_stamp(f"План несущих конструкций {named}"), *_sign(level)]
    (view,) = levels.plan_views(page, lines, _unbuilt())["views"]
    assert (view["tops_mm"], view.get("reason")) == (tops, reason)


@pytest.mark.parametrize(("width", "tops"), [(200, [-4150]), (60, [])])
def test_label_apart_from_the_heading_speaks_for_the_view_it_covers(
    page: pymupdf.Page, width: int, tops: list[int]
) -> None:
    """Построена одна подписанная плита: приямок в углу вида его отметкой не становится."""
    record = _unbuilt()
    pit = {"id": "s1", "class": "slab", "details": {}}
    record["elements"].append(pit | {"polygons_pt": _box(105, 100, 105 + width, 300)})
    record["diagnostics"] = {"plates": {"s1": {"mm": 200, "top_mm": -4150, "labels": 1}}}
    for named in ("5-го этажа на отм. +15.000", "5-го этажа"):
        head = Line(f"{TITLE} {named}", (100, 40, 400, 60))
        (view,) = levels.plan_views(page, [head], record)["views"]
        assert view["tops_mm"] == tops
        assert view.get("reason") == (None if tops else "ambiguous_levels")


_PACK = "4-7 этажей на отм. +12.000, +15.000, +18.000, +21.000"


def test_label_outside_the_levels_of_a_pack_is_refused(page: pymupdf.Page) -> None:
    lines = _stamp(f"План несущих конструкций {_PACK}")
    head = Line(f"{TITLE} {_PACK}", (100, 40, 400, 60))
    good, bad = ({"mm": 200, "top_mm": top, "labels": 1} for top in (15000, 33000))
    (view,) = levels.plan_views(page, lines, _record(bad))["views"]
    assert (view["title"], view["tops_mm"], view["reason"]) == (
        None,
        [],
        "stamp_disputed",
    )
    (view,) = levels.plan_views(page, [head], _record(bad))["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "ambiguous_levels")
    for ours in (lines, [head]):
        (view,) = levels.plan_views(page, ours, _record(good))["views"]
        assert view["tops_mm"] == [12000, 15000, 18000, 21000] and not view.get("reason")
    # Подписана не главная плита, а соседняя.
    other = {
        "id": "s2",
        "class": "slab",
        "polygons_pt": _box(410, 100, 480, 300),
        "details": {},
    }
    record = _record({"mm": 200, "top_mm": None}, other)
    record["diagnostics"]["plates"]["s2"] = bad
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view["reason"] == "stamp_disputed"


@pytest.mark.parametrize(
    ("first", "second", "box"),
    [
        # Вторая строка наименования далеко или мельче: заголовок её не забрал.
        ("План несущих конструкций", "4-7-го этажей", (230, 386, 390, 394)),
        ("План несущих конструкций", "4-7-го этажей", (230, 380, 390, 384)),
        ("План плиты покрытия", "и 7-го этажа", (230, 386, 390, 394)),
        # Две схемы в одном наименовании: которая из них на листе, не видно.
        ("План несущих конструкций 7-го этажа. План плиты покрытия", "", (0, 0, 0, 0)),
        ("План несущих конструкций", "", (0, 0, 0, 0)),
    ],
)
def test_sheet_name_read_in_part_is_refused(
    page: pymupdf.Page, first: str, second: str, box: tuple[float, float, float, float]
) -> None:
    lines = [*_stamp(first), Line(second, box)]
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["title"], view["tops_mm"], view["reason"]) == (None, [], "no_title")


@pytest.mark.parametrize("named", ["технического этажа", "кровли", "плиты покрытия", "фундамента"])
def test_sheet_name_without_a_floor_names_a_plate_that_has_none(
    page: pymupdf.Page, named: str
) -> None:
    (view,) = levels.plan_views(page, _stamp(f"План несущих конструкций {named}"), _record())[
        "views"
    ]
    assert (view["title_source"], view["tops_mm"]) == ("stamp", [25400])


@pytest.mark.parametrize("gap", [14, 40])
def test_torn_heading_with_an_unread_second_line_is_refused(page: pymupdf.Page, gap: int) -> None:
    _torn(page, 100, 60, ("План ", "несущих ", "конструкций"))
    _torn(page, 100, 82, ("4-7-го",))
    _torn(page, 160 + gap, 82, ("этажей",))
    (view,) = levels.plan_views(page, _read(page), _record())["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "no_title")


def test_heading_that_names_no_plate_is_refused(page: pymupdf.Page) -> None:
    head = Line(TITLE, (100, 40, 400, 60))
    far = Line("4-7-го этажей", (100, 86, 250, 98))
    for lines in ([head], [head, far]):
        (view,) = levels.plan_views(page, lines, _record())["views"]
        assert (view["tops_mm"], view["reason"]) == ([], "no_title")


@pytest.mark.parametrize(
    ("caption", "agrees"),
    [
        ("Перекрытие над 3-м этажом на отм. +9.000", False),
        ("Опалубочный чертёж плиты на отм. +9.000", False),
        ("Фрагмент плана 3-го этажа", False),
        ("Опалубочный чертёж плиты 7-го этажа", True),
        ("Опалубочный чертёж плиты на отм. +25.400", True),
        ("Разрез 1-1", True),
    ],
)
def test_large_caption_of_another_floor_outranks_the_sheet_name(
    page: pymupdf.Page, caption: str, agrees: bool
) -> None:
    lines = [*_stamp(f"{_NAMED} на отм. +25.400"), Line(caption, (100, 60, 400, 76))]
    record = _record({"mm": 200, "top_mm": None})
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view["tops_mm"] == ([25400] if agrees else [])
    assert view.get("reason") == (None if agrees else "no_title")
    # Мелкая выноска о соседнем этаже — не заголовок чертежа.
    lines[-1] = Line("см. плиту 3-го этажа", (100, 60, 200, 66))
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view["tops_mm"] == [25400]


@pytest.mark.parametrize(("named", "tops"), [("", []), (" 7-го этажа", [25400])])
def test_sheet_title_of_the_record_must_name_its_plate(
    page: pymupdf.Page, named: str, tops: list[int]
) -> None:
    """Строк заголовка на листе нет: маска у самого края получает название из записи листа."""
    record = _record()
    record["sheet"]["title"] = f"План несущих конструкций{named}"
    record["elements"][0]["polygons_pt"] = _box(-5, -5, 400, 300)
    (view,) = levels.plan_views(page, [], record)["views"]
    assert (view["tops_mm"], view.get("reason")) == (tops, None if tops else "no_title")


@pytest.mark.parametrize(
    ("caption", "tops"),
    [
        ("Перекрытие над 7-м этажом на отм. +9.000", []),
        ("Перекрытие над 8-м этажом на отм. +25.400", []),
        ("Перекрытие над 7-м этажом на отм. +25.400", [25400]),
        ("Перекрытие над 7-м этажом", [25400]),
    ],
)
def test_large_caption_agrees_by_the_floor_and_by_the_level(
    page: pymupdf.Page, caption: str, tops: list[int]
) -> None:
    lines = [*_stamp(f"{_NAMED} на отм. +25.400"), Line(caption, (100, 60, 400, 76))]
    record = _record({"mm": 200, "top_mm": None})
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert (view["tops_mm"], view.get("reason")) == (tops, None if tops else "no_title")
    # В штампе отметки нет — сверяется то, что названо с обеих сторон.
    lines[:-1] = _stamp(_NAMED)
    (view,) = levels.plan_views(page, lines, record)["views"]
    assert view.get("reason") == ("no_title" if "8-м" in caption else "no_level")


@pytest.mark.parametrize(
    ("named", "note", "whole"),
    [
        ("5-го этажа на отм. +25.400", "отм. 0.000 соответствует абс. отм. 205.300", True),
        ("5-го этажа на отм. +25.400", "Конструкции выше отм. +25.400 не показаны", True),
        ("5-го этажа", "Плиту 6-го этажа см. лист 7", True),
        ("на отм. +25.400", "Плиту 6-го этажа см. лист 7", True),
        ("подвала", "отм. 0.000 соответствует абс. отм. 205.300", True),
        # Пачка этажей осталась в соседней строке: плит несколько, а названа одна.
        ("на отм. +25.400", "4-7-го этажей", False),
        ("на отм. +25.400", "типовых этажей", False),
        ("на отм. +25.400", "с 4 по 7 этаж", False),
        ("паркинга", "4-7-го этажей", False),
        ("паркинга", "типового этажа", False),
        ("", "4-7-го этажей", False),
    ],
)
def test_note_under_a_whole_heading_does_not_cut_it(
    page: pymupdf.Page, named: str, note: str, whole: bool
) -> None:
    head = Line(f"{TITLE} {named}".strip(), (100, 40, 400, 60))
    lines = [head, Line(note, (100, 64, 300, 72))]
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["title"], view["tops_mm"], view.get("reason")) == (
        (head.text, [25400], None) if whole else (None, [], "no_title")
    )


@pytest.mark.parametrize(
    ("notes", "tops"),
    [(["отм. 0.000 = 205.300"], [25400]), (["и 6-го этажа"], [])],
)
def test_torn_heading_is_cut_only_by_a_line_with_a_floor(
    page: pymupdf.Page, notes: list[str], tops: list[int]
) -> None:
    _torn(page, 100, 60, _PARTS)
    _torn(page, 100, 76, notes, size=8)
    (view,) = levels.plan_views(page, _read(page), _record())["views"]
    assert (view["tops_mm"], view.get("reason")) == (tops, None if tops else "no_title")


@pytest.mark.parametrize(
    "named",
    [
        "подвала",
        "паркинга",
        "подземной автостоянки",
        "стоянки",
        "цоколя",
        "стилобата",
        "антресоли",
        "на отм. +25.400",
    ],
)
def test_plate_named_by_its_place_or_level_is_accepted(page: pymupdf.Page, named: str) -> None:
    head = Line(f"{TITLE} {named}", (100, 40, 400, 60))
    for lines in ([head], _stamp(f"План несущих конструкций {named}")):
        (view,) = levels.plan_views(page, lines, _record())["views"]
        assert (view["floors"], view["tops_mm"], view.get("reason")) == ([], [25400], None)


@pytest.mark.parametrize(
    "named", ["на отм. +25.400, +29.000", "на отм. +25.400, ..., +36.200", "в осях 1-5"]
)
def test_sheet_name_with_several_levels_and_no_floor_is_refused(
    page: pymupdf.Page, named: str
) -> None:
    lines = _stamp(f"План несущих конструкций {named}")
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "no_title")


def test_lone_level_of_the_sheet_name_is_checked_against_the_labels(page: pymupdf.Page) -> None:
    lines = _stamp("План несущих конструкций на отм. +31.000")
    (view,) = levels.plan_views(page, lines, _record())["views"]
    assert (view["tops_mm"], view["reason"]) == ([], "stamp_disputed")


def _fill_sheet() -> dict[str, Any]:
    row = _record()
    row["sheet"] = {
        "kind": "foundation",
        "mode": "vector_fill",
        "title": "Фрагмент фундаментной плиты. Верх на отм. −3,200",
    }
    row["elements"][0]["class"] = "foundation"
    row["diagnostics"].clear()
    return row


def test_single_fill_reads_matching_top_and_depth(page: pymupdf.Page) -> None:
    lines = _stack(170, 190, ["−3,200"], "t=450")
    view = levels.plan_views(page, lines, _fill_sheet())["views"][0]
    assert view["tops_mm"] == [-3200]
    assert view["source"] == "label"
    assert view["plates"]["s1"] == {
        "mm": 450,
        "top_mm": -3200,
        "source": "label",
        "labels_mm": [450],
        "label_pt": [170, 190, 200, 200],
    }


@pytest.mark.parametrize(
    "case", ["conflict", "other_level", "hole", "overlap", "unknown", "lower", "existing"]
)
def test_single_fill_refuses_ambiguous_evidence(page: pymupdf.Page, case: str) -> None:
    row = _fill_sheet()
    plate = row["elements"][0]
    lines = _stack(170, 190, ["−3,200"], "t=450")
    if case == "conflict":
        lines += _stack(260, 190, ["−3,200"], "t=300")
    elif case == "other_level":
        lines = _stack(170, 190, ["−3,400"], "t=450")
    elif case == "hole":
        plate["polygons_pt"][0] += _box(160, 150, 210, 220)[0]
    elif case == "overlap":
        row["elements"].append({**plate, "id": "s2"})
    elif case == "unknown":
        lines = _stack(170, 190, [], "t=450")
    elif case == "lower":
        row["sheet"]["title"] = "Фрагмент фундаментной плиты. Низ на отм. −3,200"
    elif case == "existing":
        row["diagnostics"]["plates"] = {"s1": {"mm": None, "reason": "labels_conflict"}}
    view = levels.plan_views(page, lines, row)["views"][0]
    assert not view["tops_mm"]
    assert view["plates"]["s1"]["mm"] is None
