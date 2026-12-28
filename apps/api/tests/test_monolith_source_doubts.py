"""Сверка монолита АР и КР: сомнение, что лист свой, - всегда «не сравнить», а не «сошлось»."""

from __future__ import annotations

from typing import Any

import pytest

from app.contracts.cad_monolith_source import CadMonolithSourceFloorRead
from app.services.model_sheets import normalize_label
from app.services.monolith_compare import ArSheet
from app.services.monolith_kr_views import SheetCaption
from app.services.monolith_pairs import ArFloor, KrView, Pairs
from app.services.monolith_sheet_identity import (
    ROOF,
    TECHNICAL,
    identify,
    section_field,
    sections,
    special_level,
)
from app.services.monolith_source import resolve
from tests.monolith_source_fixtures import (
    CORE,
    PLATE,
    WALLS,
    X_AXES,
    Y_AXES,
    ar_floor,
    ar_sheet,
    kr_page,
    kr_views,
)

PLAIN = (
    {name.split(".")[1]: at for name, at in X_AXES.items()},
    {name.split(".")[1]: at for name, at in Y_AXES.items()},
)


def one(floor: ArFloor, views: list[KrView]) -> CadMonolithSourceFloorRead:
    (row,) = resolve([floor], views).floors
    return row


def unread(number: int = 71, **changes: Any) -> dict[str, Any]:
    """Лист, у которого не подтверждён масштаб: ни отметки, ни места."""
    page = kr_page(number, **changes)
    page["scale"]["confirmed"] = False
    return page


# --- номер этажа


def test_other_number_on_the_level_is_never_a_match() -> None:
    row = one(ar_floor(number=6), kr_views(kr_page(), status="approved"))
    assert (row.outcome, row.source) == ("unknown", "ar")
    assert row.reason == "Отметка та же, а номер этажа другой (АР 6, КР 5; КР2.pdf, стр. 70)"


def test_storeys_shifted_by_one_are_not_compared() -> None:
    """Лист 4 этажа стоит на отметке 5-го, лист 5-го - на отметке 6-го, планировка одна."""
    floors = [ar_floor(key="5"), ar_floor(key="6", number=6, level_mm=15100)]
    pages = kr_page(70, floors=(4,)), kr_page(71, floors=(5,), levels=(15000,))
    report = resolve(floors, kr_views(*pages, status="approved"))
    assert [(row.outcome, row.source) for row in report.floors] == [("unknown", "ar")] * 2


def test_number_only_in_the_title_counts_too() -> None:
    page = kr_page(floors=(), title="План несущих конструкций 4-7го этажа")
    assert one(ar_floor(), kr_views(page)).outcome == "matched"
    assert "номер этажа другой (АР 8" in one(ar_floor(number=8), kr_views(page)).reason


@pytest.mark.parametrize(
    ("floor", "title", "text"),
    [
        (
            {},
            "План ТехПрво на отм +11.900",
            "лист КР другого уровня (АР 5 эт., КР технический этаж",
        ),
        ({"number": None, "special": ROOF}, "План техэтажа", "АР кровля, КР технический этаж"),
        (
            {"number": None, "special": TECHNICAL},
            "План 5-го этажа",
            "АР технический этаж, КР 5 эт.",
        ),
    ],
)
def test_special_level_is_not_a_numbered_floor(
    floor: dict[str, Any], title: str, text: str
) -> None:
    row = one(ar_floor(**floor), kr_views(kr_page(floors=(), title=title)))
    assert row.outcome == "unknown" and text in row.reason


def test_number_of_kr_belonging_to_another_floor_of_the_building() -> None:
    floors = [ar_floor(key="a", number=None), ar_floor(key="b", number=5, level_mm=20000)]
    report = resolve(floors, kr_views(kr_page()))
    assert "относится к другому этажу здания (5;" in report.floors[0].reason
    alone = one(ar_floor(number=None), kr_views(kr_page()))
    assert (alone.outcome, alone.warnings) == ("matched", ["Номер этажа АР не прочитан, в КР - 5"])


@pytest.mark.parametrize(
    ("number", "kr", "text"),
    [
        (5, (5,), None),
        (None, (5,), "номер этажа не сверен: не прочитан в АР"),
        (5, (), "номер этажа не сверен: не прочитан в КР"),
        (None, (), "номер этажа не сверен: не прочитан в АР и КР"),
    ],
)
def test_unread_number_is_said_in_the_reason_itself(
    number: int | None, kr: tuple[int, ...], text: str | None
) -> None:
    """Пара только по отметке: оговорка стоит рядом с итогом, а не в свёрнутых подробностях."""
    row = one(ar_floor(number=number), kr_views(kr_page(floors=kr)))
    assert row.outcome == "matched"
    assert text in row.reason if text else "номер этажа" not in row.reason


def test_the_same_level_without_a_number_needs_no_number() -> None:
    page = kr_page(floors=(), title="План техэтажа")
    row = one(ar_floor(number=None, special=TECHNICAL), kr_views(page))
    assert (row.outcome, "номер этажа" in row.reason) == ("matched", False)


# --- свой лист не прочитан


def test_other_sheet_on_the_level_does_not_replace_the_one_without_a_level() -> None:
    pages = kr_page(88, floors=()), kr_page(90, levels=())
    report = resolve([ar_floor()], kr_views(*pages))
    row = report.floors[0]
    assert (row.outcome, row.kr_verticals_m2) == ("unknown", None)
    assert "не прочитана отметка (КР2.pdf, стр. 90)" in row.reason
    assert "другой лист (КР2.pdf, стр. 88)" in row.reason
    assert [sheet.state for sheet in report.sheets] == ["ambiguous", "unplaced"]


@pytest.mark.parametrize(
    ("own", "caption"),
    [
        # Номер знает движок, заголовок схемы, заголовок листа или паспорт со штампом.
        ({}, None),
        ({"floors": (), "title": "План несущих конструкций 5-го этажа"}, None),
        ({"floors": (), "title": None}, SheetCaption(("План 4-6-го этажа",))),
        ({"floors": (), "title": None}, SheetCaption(ordinals=(5, 5))),
    ],
)
def test_other_sheet_on_the_level_does_not_replace_the_unread_own_one(
    own: dict[str, Any], caption: SheetCaption | None
) -> None:
    """У своего листа нет масштаба, а на отметке этажа лист без номера: это может быть чужой."""
    views = kr_views(
        kr_page(70, floors=()), unread(71, **own), captions={} if caption is None else {71: caption}
    )
    row = one(ar_floor(), views)
    assert row.outcome == "unknown"
    assert "Лист КР этого этажа не прочитан (КР2.pdf, стр. 71)" in row.reason


def test_sheet_taken_by_level_only_yields_to_an_unread_nameless_one() -> None:
    pages = kr_page(70, floors=()), unread(71, floors=(), title="План вертикальных")
    row = one(ar_floor(), kr_views(*pages))
    assert row.outcome == "unknown"
    assert "взят только по отметке" in row.reason and "стр. 71" in row.reason


@pytest.mark.parametrize(
    "stranger",
    [
        unread(71, floors=(), title="План вертикальных"),
        unread(71, floors=(9,)),
        unread(71, floors=(5,)),
    ],
)
def test_unread_strangers_do_not_spoil_a_sheet_with_the_right_number(
    stranger: dict[str, Any],
) -> None:
    assert one(ar_floor(), kr_views(kr_page(70), stranger)).outcome == "matched"


@pytest.mark.parametrize(
    "title",
    ["План 5-го этажа С7", "План кровли", "План 9-го этажа"],
)
def test_unread_sheet_that_cannot_be_ours_is_not_a_doubt(title: str) -> None:
    """Другая секция, уровень без номера, другой этаж."""
    pages = kr_page(70, floors=()), unread(71, floors=(), title=title)
    row = one(ar_floor(sections=frozenset({3})), kr_views(*pages))
    assert row.outcome == "matched"


def test_unread_sheet_with_a_number_may_belong_to_a_floor_without_one() -> None:
    """Номера этажа АР нет: лист КР 9 этажа может быть его, пока 9-го этажа в здании нет."""
    pages = kr_page(70, floors=()), unread(71, floors=(9,))
    floor = ar_floor(number=None)
    row = one(floor, kr_views(*pages))
    assert row.outcome == "unknown" and "номер этажа АР не прочитан" in row.reason
    ninth = ar_floor(key="9", number=9, level_mm=30000)
    assert resolve([floor, ninth], kr_views(*pages)).floors[0].outcome == "matched"


def test_scheme_without_masks_beside_a_read_one_is_seen() -> None:
    page = kr_page(70, floors=())
    page["diagnostics"]["plan_views"]["without_masks"] = ["План 5-го этажа"]
    views = kr_views(page)
    assert [(view.title, view.numbers) for view in views] == [
        ("План несущих конструкций", ()),
        ("План 5-го этажа", (5,)),
    ]
    assert "Лист КР этого этажа не прочитан" in one(ar_floor(), views).reason


def test_unread_volume_is_a_doubt_only_for_a_sheet_without_a_number() -> None:
    row = resolve([ar_floor()], kr_views(kr_page()), unread_volumes=["КР3.pdf"]).floors[0]
    assert row.outcome == "matched"
    row = resolve([ar_floor()], kr_views(kr_page(floors=())), unread_volumes=["КР3.pdf"]).floors[0]
    assert row.outcome == "unknown" and "в непрочитанном томе (КР3.pdf)" in row.reason


# --- секция


def test_sheet_of_another_section_is_not_compared() -> None:
    page = kr_page(title="План несущих конструкций 5-го этажа С7")
    row = one(ar_floor(sections=frozenset({3, 4})), kr_views(page))
    assert (row.outcome, "другой секции (АР 3, 4, КР 7;" in row.reason) == ("unknown", True)


def twins(axes: tuple[dict[str, float], dict[str, float]] = PLAIN, **changes: Any) -> list[ArFloor]:
    second = tuple((a + 40000, b, c + 40000, d) for a, b, c, d in WALLS + CORE)
    moved = ({name: at + 40000 for name, at in axes[0].items()}, axes[1])
    return [
        ar_floor(ar_sheet(axes=axes, key="a"), key="a", **changes),
        ar_floor(
            ar_sheet(
                second,
                axes=moved,
                key="b",
                slab=(PLATE[0] + 40000, PLATE[1], PLATE[2] + 40000, PLATE[3]),
            ),
            key="b",
            group_key="b",
            group_label="Секция Б",
            **changes,
        ),
    ]


@pytest.mark.parametrize("placed", [True, False])
@pytest.mark.parametrize("axes", [PLAIN, (X_AXES, Y_AXES)], ids=["без номера", "с номером"])
def test_sheet_that_fits_two_sections_belongs_to_none(
    axes: tuple[dict[str, float], dict[str, float]], placed: bool
) -> None:
    views = kr_views(kr_page(axes=axes), status="approved")
    report = resolve(twins(axes, placed=placed), views)
    assert [(row.outcome, row.source) for row in report.floors] == [("unknown", "ar")] * 2
    assert "подходит двум зданиям, второе - Секция Б" in report.floors[0].reason
    assert report.sheets[0].state == "ambiguous"


def test_twin_section_with_other_concrete_does_not_prove_the_place() -> None:
    """Бетон говорит, чей лист, но марки «1», «А» общие: оси секцию не доказывают."""
    other = tuple((x, 3000.0, x + 300, 5000.0) for x in range(1000, 23000, 1000))
    floors = twins()
    floors[1] = ar_floor(
        ar_sheet(other, axes=PLAIN, key="b"), key="b", group_key="b", group_label="Секция Б"
    )
    report = resolve(floors, kr_views(kr_page(70, axes=PLAIN), status="approved"))
    first, second = report.floors
    assert (first.outcome, first.kr_sheets) == ("unknown", [report.sheets[0].key])
    assert "Марки осей есть и у других зданий" in first.reason
    assert "Предварительно: контуры совпадают" in first.reason
    assert second.kr_sheets == []


def test_marks_without_a_section_number_are_enough_for_a_single_building() -> None:
    assert one(ar_floor(ar_sheet(axes=PLAIN)), kr_views(kr_page(axes=PLAIN))).outcome == "matched"


def test_the_same_axis_of_a_building_below_does_not_spoil_the_mark() -> None:
    """Паркинг несёт те же оси на том же месте: это одна ось, а не две одинаковые марки."""
    below = ar_floor(
        ar_sheet(axes=PLAIN, key="p"),
        key="p",
        group_key="p",
        group_label="Паркинг",
        number=-1,
        level_mm=-4000,
        placed=True,
    )
    tower = ar_floor(ar_sheet(axes=PLAIN), placed=True)
    report = resolve([below, tower], kr_views(kr_page(axes=PLAIN)))
    assert [row.outcome for row in report.floors] == ["unknown", "matched"]
    # Место башни не доказано - сравнивать её оси с осями паркинга нельзя.
    report = resolve([below, ar_floor(ar_sheet(axes=PLAIN))], kr_views(kr_page(axes=PLAIN)))
    assert "Марки осей есть и у других зданий" in report.floors[1].reason


# --- порядок, память


def test_floors_are_ordered_by_level_then_by_number() -> None:
    def floor(key: str, group: str, number: int | None, level: int | None) -> ArFloor:
        return ar_floor(key=key, group_key=group, number=number, level_mm=level)

    floors = [
        floor("7", "a", 7, 22000),
        floor("6", "a", 6, 19000),
        floor("b2", "b", 2, 6000),
        floor("?", "a", 1, None),
        floor("6б", "a", 5, 19000),
        floor("3", "a", 3, 9000),
    ]
    report = resolve(floors, [])
    assert [row.key for row in report.floors] == ["3", "6б", "6", "7", "?", "b2"]


def test_masks_do_not_outlive_a_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    """Маски 487 этажей разом - сотни мегабайт: после сравнения остаются только числа."""
    kept: list[Pairs] = []
    init = Pairs.__post_init__

    def remember(self: Pairs) -> None:
        init(self)
        kept.append(self)

    monkeypatch.setattr(Pairs, "__post_init__", remember)
    floors = [
        ar_floor(ar_sheet(key=str(n)), key=str(n), number=n, level_mm=3000 * n) for n in range(5, 9)
    ]
    pages = [kr_page(70 + n, floors=(n,), levels=(3000 * n,)) for n in range(5, 9)]
    assert resolve(floors, kr_views(*pages)).matched == 4
    (pairs,) = kept
    text = repr((pairs.fits, pairs.results, pairs.shares, pairs._solid))
    assert len(pairs.results) == 4 and "Mask(" not in text and "polygons" not in text


@pytest.mark.parametrize("far", [1e6, 1e7, float("nan"), float("inf")])
def test_plan_of_impossible_size_is_refused_with_a_reason(far: float) -> None:
    stray = (10000.0, 10000.0, 10200.0, 10000.0 + far)
    row = one(ar_floor(ar_sheet((*WALLS, *CORE, stray))), kr_views(kr_page()))
    assert row.outcome == "unknown" and "Габарит контуров" in row.reason
    if far < 1e8:
        row = one(ar_floor(), kr_views(kr_page(uprights=(*WALLS, *CORE, stray))))
        assert row.outcome == "unknown"
        assert "Лист КР этого этажа не прочитан" in row.reason and "предела сверки" in row.reason


# --- подпись листа


@pytest.mark.parametrize(
    ("title", "numbers"),
    [
        ("План несущих конструкций 3-го этажа С4-С5", {4, 5}),
        ("План 4-го этажа C8-9-10", {8, 9, 10}),
        ("ТехПрво на отм +14.400 C12-C13-C14", {12, 13, 14}),
        ("Секции 1, 5 и 7", {1, 5, 7}),
        ("Корпус 9, секция 3", {3}),
        ("План 5-го этажа К1", set()),
        ("Бетон С25/30, сталь А500С, оси С3.1", set()),
        (None, set()),
    ],
)
def test_sections_of_a_title(title: str | None, numbers: set[int]) -> None:
    assert sections(title) == numbers


def test_section_field_of_the_building() -> None:
    assert section_field("12-14") == {12, 13, 14}
    assert section_field("8,9,10") == {8, 9, 10}
    assert section_field("А") == section_field(None) == frozenset()


@pytest.mark.parametrize(
    ("title", "floors", "hints", "special"),
    [
        ("План 4-7го этажа", (4, 5, 6, 7), (4, 5, 6, 7), None),
        ("Плита над 5 этажом", (), (), None),
        ("План подвала", (-1,), (-1,), None),
        ("План техпространства", (), (), TECHNICAL),
        ("План 29-го этажа. Выход на кровлю", (29,), (29,), None),
        ("План покрытия", (), (), ROOF),
        ("План вертикальных", (), (), None),
    ],
)
def test_floors_of_a_title(
    title: str, floors: tuple[int, ...], hints: tuple[int, ...], special: str | None
) -> None:
    found = identify(title)
    assert (found.floors, found.hints, found.special) == (floors, hints, special)


def test_caption_of_a_page_with_several_views_gives_only_possible_numbers() -> None:
    assert identify(None, ["План 5 этажа"]).floors == (5,)
    several = identify(None, ["План 5 этажа"], sole=False)
    assert (several.floors, several.hints) == ((), (5,))
    assert identify(None, ["План 5 этажа", "План 6 этажа"]).floors == ()
    assert special_level(None) is None


def test_fixture_marks_are_plain() -> None:
    labels = {line.label for line in ar_sheet(axes=PLAIN).lines}
    assert labels == {normalize_label(name) for part in PLAIN for name in part}
    assert isinstance(ar_sheet(), ArSheet)
