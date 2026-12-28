"""Сверка монолита АР и КР: когда этаж сошёлся, разошёлся и когда сравнить нельзя."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from app.contracts.cad_monolith_source import CadMonolithSourceFloorRead, CadMonolithSourceRead
from app.services import axes_proof, monolith_compare, plan_raster
from app.services.model_sheets import normalize_label
from app.services.monolith_pairs import ArFloor, KrView
from app.services.monolith_source import resolve
from tests.monolith_source_fixtures import (
    CORE,
    WALLS,
    X_AXES,
    Y_AXES,
    ar_floor,
    ar_sheet,
    kr_page,
    kr_views,
    shifted,
)


def one(floor: ArFloor, views: list[KrView]) -> CadMonolithSourceFloorRead:
    (row,) = resolve([floor], views).floors
    return row


def test_same_plan_matches_and_areas_are_named() -> None:
    row = one(ar_floor(), kr_views(kr_page()))
    assert (row.outcome, row.warnings, row.differences) == ("matched", [], [])
    # Стены 9,6 + 6,24 м², колонна 0,16 м², лифты 2 × 0,8 + 3 × 0,52 м².
    assert row.ar_verticals_m2 == row.kr_verticals_m2 == pytest.approx(19.16, abs=0.02)
    assert row.ar_slab_m2 == row.kr_slab_m2 == pytest.approx(425.0, abs=0.5)
    assert (row.kr_moved_share, row.ar_moved_share, row.kr_level_mm) == (0, 0, 12000)


@pytest.mark.parametrize(
    ("shift", "outcome"),
    [
        (20, "matched"),
        (50, "matched"),
        (70, "diverged"),
        (100, "diverged"),
        (200, "diverged"),
        (-350, "diverged"),
    ],
)
def test_lift_core_moved_aside_with_axes_and_level_agreeing(shift: float, outcome: str) -> None:
    """Оси и отметки сходятся, а узел лифтов стоит рядом: такой этаж обязан разойтись."""
    row = one(ar_floor(), kr_views(kr_page(uprights=WALLS + shifted(CORE, shift))))
    assert row.outcome == outcome
    if outcome == "diverged":
        assert "бетон" in row.reason and "у осей 3." in row.reason
        assert any("у осей 3.3 / 3.Б" in text for text in row.differences)
        assert [text.split(":")[0] for text in row.differences] == ["Только в КР", "Только в АР"]


def test_moved_core_is_seen_on_a_plan_where_it_is_a_small_share() -> None:
    many = tuple((x, y, x + 1000, y + 1000) for x in range(1000, 13000, 2000) for y in (1000, 3000))
    row = one(
        ar_floor(ar_sheet(WALLS + CORE + many)),
        kr_views(kr_page(uprights=WALLS + shifted(CORE, 200) + many)),
    )
    assert row.kr_moved_share is not None and row.kr_moved_share < 0.10
    assert row.outcome == "diverged"


PYLON = (3000.0, 4000.0, 3900.0, 4400.0)
COLUMNS = tuple(
    (x, y, x + 400.0, y + 400.0)
    for x in range(2000, 23000, 3000)
    for y in range(1000, 15500, 2800)
    if not (13000 < x < 18500 and 5000 < y < 9500)
)


@pytest.mark.parametrize("missing_in", ["АР", "КР"])
@pytest.mark.parametrize("part", [CORE, (PYLON,)], ids=["лифтовый узел", "пилон 0,36 м²"])
def test_part_missing_on_one_side_diverges_whatever_its_share(
    missing_in: str, part: tuple[Any, ...]
) -> None:
    """Узел есть только на одном листе и это меньше 10 % бетона этажа: различие всё равно есть."""
    rest = WALLS + COLUMNS + tuple((x, 10000, x + 1800, 11000) for x in range(1000, 13000, 2000))
    ar, kr = (rest, rest + part) if missing_in == "АР" else (rest + part, rest)
    row = one(ar_floor(ar_sheet(ar)), kr_views(kr_page(uprights=kr)))
    share = row.kr_moved_share if missing_in == "АР" else row.ar_moved_share
    assert share is not None and 0 < share < 0.10
    assert row.outcome == "diverged"
    side = "КР" if missing_in == "АР" else "АР"
    assert f"Больше всего - только в {side}" in row.reason and "у осей 3." in row.reason
    assert [text.split(":")[0] for text in row.differences] == [f"Только в {side}"]


@pytest.mark.parametrize("shift", [60, 70, 150])
def test_every_column_moved_a_little_diverges(shift: float) -> None:
    """У колонны полоска мала, но сдвинуты все."""
    row = one(
        ar_floor(ar_sheet(WALLS + COLUMNS)),
        kr_views(kr_page(uprights=WALLS + shifted(COLUMNS, shift))),
    )
    assert row.outcome == "diverged"
    if shift == 60:
        assert "Сдвиг мелкий, но по всему этажу" in row.reason


@pytest.mark.parametrize("move", [100, 5000])
def test_pylon_moved_aside_diverges(move: float) -> None:
    row = one(
        ar_floor(ar_sheet(WALLS + CORE + (PYLON,))),
        kr_views(kr_page(uprights=WALLS + CORE + shifted((PYLON,), move))),
    )
    assert row.outcome == "diverged"


def test_tolerance_is_the_same_for_a_turned_building() -> None:
    """Запас - круг, а не квадрат: стена под 45 градусов на 65 мм в стороне - уже не на месте."""

    def turned(dx: float) -> plan_raster.Mask:
        side = [(dx, -dx), (3000 + dx, 3000 - dx), (2860 + dx, 3140 - dx), (-140 + dx, 140 - dx)]
        return plan_raster.fill([[side]])

    aside = 65 / 2**0.5
    assert turned(aside).beyond(turned(0), monolith_compare.PLACE_MM).area_m2 > 0.02
    assert turned(40 / 2**0.5).beyond(turned(0), monolith_compare.PLACE_MM).area_m2 == 0


def test_walls_of_another_thickness_on_the_same_places_diverge() -> None:
    """Грани ушли на 50 мм в обе стороны: место то же, а сечение этажа в полтора раза больше."""
    walls = tuple((x, 1000.0, x + 200.0, 15000.0) for x in range(2000, 23000, 3000))
    thick = tuple((a - 50, b, c + 50, d) for a, b, c, d in walls)
    row = one(ar_floor(ar_sheet(walls)), kr_views(kr_page(uprights=thick)))
    assert row.outcome == "diverged"
    assert "сечение стен и колонн" in row.reason
    assert row.differences == ["Сечение стен и колонн этажа: в АР 19,6 м², в КР 29,4 м²"]


@pytest.mark.parametrize("outside_of", ["КР", "АР"])
def test_concrete_beyond_the_other_sheet_is_named_and_counts(outside_of: str) -> None:
    """Меньше 10 % бетона за краем другого листа - не другая часть этажа, а различие."""
    beyond = (24600.0, 2000.0, 24900.0, 7000.0)
    wide = (-500.0, -500.0, 25000.0, 16500.0)
    if outside_of == "КР":
        floor = ar_floor(ar_sheet((*WALLS, *CORE, beyond), slab=wide))
        page = kr_page()
    else:
        floor, page = ar_floor(), kr_page(uprights=(*WALLS, *CORE, beyond), plate=wide)
    row = one(floor, kr_views(page))
    assert row.outcome == "diverged"
    assert any(f"За пределами листа {outside_of} - 1,5 м²" in text for text in row.differences)


def test_ar_without_a_wall_of_kr_diverges_and_masonry_there_is_named() -> None:
    wall = (4000, 200, 4200, 15800)
    row = one(
        ar_floor(ar_sheet(masonry=(wall,))), kr_views(kr_page(uprights=(*WALLS, *CORE, wall)))
    )
    assert row.outcome == "diverged"
    assert any("В АР кладка" in text and "3,1 м²" in text for text in row.differences)


@pytest.mark.parametrize(
    ("floor", "page", "text"),
    [
        ({"sheet": ar_sheet(confirmed=None)}, {}, "Оси листа АР ещё не проверены, нужен пересчёт"),
        ({"axes_confirmed": None}, {}, "поставлен в здание не по осям"),
        ({"axes_confirmed": False}, {}, "не подтверждено осями"),
        ({}, {"confirmed": False}, "Оси листа КР ещё не проверены"),
        ({"sheet": ar_sheet(confirmed=False)}, {}, "Подтверждённых общих осей АР и КР не хватает"),
    ],
)
def test_without_proven_axes_floor_never_matches(
    floor: dict[str, Any], page: dict[str, Any], text: str
) -> None:
    row = one(ar_floor(**floor), kr_views(kr_page(**page), status="approved"))
    assert (row.outcome, row.source) == ("unknown", "ar")
    assert text in row.reason and "Предварительно: контуры совпадают" in row.reason
    assert row.kr_verticals_m2 == pytest.approx(19.16, abs=0.02)


def test_confirmed_axis_standing_aside_is_a_difference_with_its_name() -> None:
    moved = (X_AXES | {"3.4": 24200.0}, Y_AXES)
    row = one(ar_floor(), kr_views(kr_page(axes=moved), status="approved"))
    assert (row.outcome, row.source) == ("diverged", "ar")
    assert row.differences[0] == "Ось 3.4 в КР стоит в стороне на 200 мм"


@pytest.mark.parametrize(
    ("floor", "page", "text"),
    [
        ({"level_mm": None}, {}, "не определена отметка"),
        ({"sheet": ar_sheet(())}, {}, "нет монолитных стен и колонн"),
        ({"level_mm": 20000, "number": 8}, {}, "На отметке +20,000 листа КР нет"),
        # Номер совпал, а отметка нет.
        ({"level_mm": 15400}, {}, "Номер этажа тот же, а отметка другая: АР +15,400, КР +12,000"),
        ({}, {"levels": ()}, "не прочитана отметка (КР2.pdf, стр. 70)"),
        ({}, {"plate": None}, "На листе КР нет плиты"),
        ({}, {"uprights": ()}, "не найдены стены и колонны"),
        # Лист КР на половину этажа.
        ({}, {"plate": (-500, -500, 12000, 16500)}, "разные части этажа"),
        # План АР на половину этажа.
        ({"sheet": ar_sheet(WALLS[4:], slab=None)}, {}, "разные части этажа"),
    ],
)
def test_nothing_to_compare_is_named(
    floor: dict[str, Any], page: dict[str, Any], text: str
) -> None:
    row = one(ar_floor(**floor), kr_views(kr_page(**page), status="approved"))
    assert (row.outcome, row.source) == ("unknown", "ar")
    assert text in row.reason


def test_unread_sheets_are_named_where_no_sheet_was_found() -> None:
    broken = kr_page(71)
    broken["scale"]["confirmed"] = False
    row = one(ar_floor(level_mm=50000, number=17), kr_views(kr_page(), broken))
    assert row.reason == "На отметке +50,000 листа КР нет; не прочитано листов КР: 1"


def test_pack_of_floors_is_compared_on_every_level_and_counted_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    real = monolith_compare.compare

    def counted(ar: Any, views: Any, counts: Any) -> monolith_compare.Comparison:
        calls.append(ar.key)
        return real(ar, views, counts)

    monkeypatch.setattr(monolith_compare, "compare", counted)
    floors = [
        ar_floor(key=str(n), number=n, level_mm=12100 + 3100 * (n - 5), typical=n > 5)
        for n in range(5, 9)
    ]
    report = resolve(floors, kr_views(kr_page(levels=(12000, 15100, 18200), floors=(5, 6, 7))))
    assert [row.outcome for row in report.floors] == ["matched"] * 3 + ["unknown"]
    assert calls == ["ar"]


def test_two_sheets_of_one_place_are_not_chosen_between() -> None:
    report = resolve([ar_floor()], kr_views(kr_page(70), kr_page(71), status="approved"))
    assert (report.floors[0].outcome, report.floors[0].source) == ("unknown", "ar")
    assert "несколько листов КР: КР2.pdf, стр. 70; КР2.pdf, стр. 71" in report.floors[0].reason
    assert [sheet.state for sheet in report.sheets] == ["ambiguous", "ambiguous"]


def test_two_halves_of_a_floor_are_joined() -> None:
    left = kr_page(70, WALLS[:1] + WALLS[2:3] + WALLS[4:], plate=(-500, -500, 12000, 16500))
    right = kr_page(71, WALLS[1:2] + WALLS[3:4] + CORE, plate=(12000, -500, 24500, 16500))
    row = one(ar_floor(), kr_views(left, right))
    assert row.outcome == "matched" and len(row.kr_sheets) == 2


@pytest.mark.parametrize(
    ("ar_mm", "kr_mm", "outcome"),
    [
        (200, 200, "matched"),
        (200, 250, "diverged"),
        (None, 250, "matched"),
        (200, None, "matched"),
        (None, None, "matched"),
    ],
)
def test_slab_thickness_counts_only_when_read_on_both_sides(
    ar_mm: int | None, kr_mm: int | None, outcome: str
) -> None:
    row = one(ar_floor(ar_sheet(slab_mm=ar_mm)), kr_views(kr_page(plate_mm=kr_mm)))
    assert row.outcome == outcome
    sides = [side for side, mm in (("АР", ar_mm), ("КР", kr_mm)) if mm is None]
    if sides:
        assert f"толщина плиты не сверена: не прочитана в {' и '.join(sides)}" in row.reason
    else:
        assert ("толщина плиты" in row.reason) is (outcome == "diverged")
        assert "не сверена" not in row.reason


def test_thickness_of_every_half_is_compared() -> None:
    left = kr_page(70, WALLS[:1] + WALLS[2:3] + WALLS[4:], plate=(-500, -500, 12000, 16500))
    right = kr_page(
        71, WALLS[1:2] + WALLS[3:4] + CORE, plate=(12000, -500, 24500, 16500), plate_mm=250
    )
    row = one(ar_floor(), kr_views(left, right))
    assert row.outcome == "diverged"
    assert row.differences == ["Толщина плиты: в АР 200 мм, в КР 250 мм"]


def test_slab_contour_is_shown_but_does_not_divide_the_floor() -> None:
    """Контур плиты АР движок ведёт по стенам, без балконов: разница называется, итог не меняет."""
    row = one(ar_floor(), kr_views(kr_page(plate=(-500, -3000, 24500, 16500))))
    assert row.outcome == "matched"
    assert row.differences == ["Плита КР выходит за плиту АР на 62,5 м² из 487,5"]


@pytest.mark.parametrize(
    ("dated", "warned"), [((2026, 5), True), ((2026, 11), False), (None, False)]
)
def test_older_kr_sheet_is_a_warning(dated: tuple[int, int] | None, warned: bool) -> None:
    row = one(ar_floor(), kr_views(kr_page(), dated=dated))
    assert row.outcome == "matched"
    assert row.warnings == (
        ["Лист КР выпущен раньше листа АР: 05.2026 и 11.2026"] if warned else []
    )


@pytest.mark.parametrize(
    ("status", "source"),
    [("approved", "kr"), ("ready", "ar"), ("needs_review", "ar"), ("failed", "ar")],
)
def test_only_a_sheet_accepted_by_a_person_may_replace(status: str, source: str) -> None:
    for page in (kr_page(), kr_page(uprights=WALLS + shifted(CORE, 200))):
        assert one(ar_floor(), kr_views(page, status=status)).source == source


def test_two_halves_of_which_one_is_accepted_give_a_mixed_floor() -> None:
    left = kr_page(70, WALLS[:1] + WALLS[2:3] + WALLS[4:], plate=(-500, -500, 12000, 16500))
    right = kr_page(71, WALLS[1:2] + WALLS[3:4] + CORE, plate=(12000, -500, 24500, 16500))
    first, second = kr_views(left, right)
    assert (
        one(ar_floor(), [dataclasses.replace(first, status="approved"), second]).source == "mixed"
    )


def test_kr_sheets_without_a_pair_are_listed_with_a_reason() -> None:
    broken = kr_page(72) | {"scale": {"confirmed": False}}
    report: CadMonolithSourceRead = resolve(
        [ar_floor()], kr_views(kr_page(70), kr_page(71, levels=(90000,)), broken)
    )
    used, absent, unread = report.sheets
    assert (used.state, used.reason, used.accepted) == ("used", None, False)
    assert (absent.state, absent.reason) == ("unplaced", "На отметке +90,000 этажа АР нет")
    assert unread.state == "unplaced" and "Масштаб вида не подтверждён" in (unread.reason or "")
    assert (report.matched, report.diverged, report.unknown) == (1, 0, 0)


def test_axes_of_the_same_sheet_from_cad_confirm_marks_of_kr() -> None:
    """Движок масок признака не дал, а «PDF → CAD» того же листа - дал."""
    lines = tuple(
        axes_proof.Line(normalize_label(name), (x / 100 + 500, 0.0), (x / 100 + 500, 1.0))
        for name, x in X_AXES.items()
    ) + tuple(
        axes_proof.Line(normalize_label(name), (0.0, 500 - y / 100), (1.0, 500 - y / 100))
        for name, y in Y_AXES.items()
    )
    page = kr_page(confirmed=False)
    assert one(ar_floor(), kr_views(page, lines={70: lines})).outcome == "matched"
    # Ось на другом месте марку не подтверждает: двух направлений по три оси уже нет.
    aside = tuple(
        line.moved(lambda x, y: (x, y + 1)) if line.label == normalize_label("3.Б") else line
        for line in lines
    )
    row = one(ar_floor(), kr_views(page, lines={70: aside}))
    assert (row.outcome, "не хватает" in row.reason) == ("unknown", True)
