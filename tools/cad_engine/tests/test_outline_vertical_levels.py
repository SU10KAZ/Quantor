"""Synthetic plan passports and schedule checks, independent of PDF libraries."""

from dataclasses import replace

import pytest
from outline_vertical_levels import (
    Barrier,
    Box,
    Level,
    Plan,
    Text,
    check,
    mm,
    neighbors,
    technical_marks,
)

TITLE = "План несущих конструкций 3-го этажа С5"
GRID = ("5.1", "5.2", "5.3", "5.А", "5.Б", "5.В")
PLAN = Plan(
    "rev",
    12,
    TITLE,
    TITLE,
    None,
    GRID,
    Box(0, 0, 500, 500),
    (
        Text("+10.250", 100, 80),
        Text("тщ. плиты 250 мм", 100, 95),
        Text("Сечение 2-2", 700, 50),
        Text("+10,250", 720, 120),
        Text("+10.000", 720, 156),
        Text("2", 30, 90),
        Text("2", 140, 90),
    ),
    (Box(60, 70, 140, 100),),
)


def test_direct_tag_and_independent_face_pair() -> None:
    result = check(PLAN)
    assert result.levels == (Level("rev", 12, None, 3, 10250, 10000, "5"),)
    assert len(result.sections) == 1
    assert mm("−0,005") == -5
    with pytest.raises(ValueError):
        mm("М 1:100")


@pytest.mark.parametrize(
    "plan",
    [
        replace(PLAN, stamp=TITLE + " кровля"),
        replace(PLAN, building="6"),
        replace(PLAN, lines=(*PLAN.lines, Text(TITLE.replace("С5", "С6"), 0, 0))),
        replace(PLAN, axes=(*GRID, "6.А")),
        replace(PLAN, axes=GRID[:3]),
        replace(PLAN, lines=PLAN.lines[:-1]),
        replace(PLAN, lines=(*PLAN.lines[:4], Text("+10.001", 720, 156), *PLAN.lines[5:])),
        replace(PLAN, lines=(*PLAN.lines, Text("+10.000", 721, 152))),
        replace(PLAN, lines=(*PLAN.lines, Text("+10.001", 721, 152))),
        replace(PLAN, lines=(*PLAN.lines, Text("тщ. плиты 220 мм", 200, 96))),
        replace(PLAN, cells=()),
    ],
)
def test_no_fallback_to_title_or_arithmetic(plan: Plan) -> None:
    assert not check(plan).levels


def test_no_majority_or_cross_frame_pairing() -> None:
    extra = tuple(
        t
        for x, d in [(200, 250), (300, 230)]
        for t in [Text("+10.250", x, 80), Text(f"тщ. плиты {d} мм", x, 95)]
    )
    cells = (*PLAN.cells, Box(160, 70, 240, 100), Box(260, 70, 340, 100))
    result = check(replace(PLAN, lines=(*PLAN.lines, *extra), cells=cells))
    assert not result.levels
    assert "zoned_or_missing_tag" in result.holds
    assert not check(replace(PLAN, lines=(*PLAN.lines[1:], Text("+10.250", 141, 80)))).levels


def table() -> Plan:
    title = "Схема расположения несущих конструкций 2-4 этажей на отм. +6,000, ... +13,000"
    return Plan(
        "rev",
        10,
        title,
        title,
        "5",
        tuple(v.replace(".", "/") for v in GRID),
        PLAN.bounds,
        (
            Text("4 эт.", 45, 55),
            Text("+13,000", 80, 55),
            Text("3 эт.", 45, 65),
            Text("+9,250", 80, 65),
            Text("2 эт.", 45, 75),
            Text("+6,000", 80, 75),
            Text("t=200", 80, 85),
            Text("Корпус 5", 650, 740),
            Text("А", 0, 200),
            Text("А(23)", 500, 200),
            Text("Б", 100, 0),
            Text("Б(23)", 100, 500),
            Text("Разрезы А-А, Б-Б см. лист 23.", 720, 730),
        ),
        tuple(Box(60, y, 100, y + 10) for y in range(50, 90, 10)),
        title,
        ((2, 6000), (3, 9250), (4, 13000)),
        sheet=12,
        section_sheet=23,
        registered_section=23,
        applies=(2, 22),
        section_building="5",
    )


def test_explicit_nonuniform_table() -> None:
    levels = check(table()).levels
    assert [v.top for v in levels] == [6000, 9250, 13000]
    assert [v.bottom for v in levels] == [5800, 9050, 12800]


def test_table_is_not_sorted_or_interpolated() -> None:
    p = table()
    assert not check(replace(p, register=None)).levels
    assert not check(replace(p, lines=(*p.lines[:2], *p.lines[4:]))).levels
    assert not check(replace(p, section_rows=(*p.section_rows, (3, 9200)))).levels
    inverted = (Text("3 эт.", 45, 55), p.lines[1], Text("4 эт.", 45, 65), *p.lines[3:])
    assert "table_order" in check(replace(p, lines=inverted)).holds


def test_intervening_plan_duplicate_and_foreign_scope() -> None:
    a, b, c = check(table()).levels
    assert neighbors([a, b, c], {("rev", "5", 7200)}) == [(b, c)]
    assert not neighbors([a, c], set())
    assert not neighbors([a, b, b, c], set())
    assert not neighbors([a, b._replace(source="next"), c], set())
    assert not neighbors([a, b._replace(building="6"), c], set())


@pytest.mark.parametrize("kind", ["технического пространства", "тех. этажа"])
def test_technical_title_without_cells(kind: str) -> None:
    marks = technical_marks(f"Схема расположения несущих конструкций {kind} на отм. +16,000")
    levels = [Level("r", 10, "2", 3, 11300, 11050), Level("r", 12, "2", 4, 17900, 17000)]
    assert neighbors(levels, set())
    assert not neighbors(levels, {("r", "2", z) for z in marks})


def test_sheet_identity_scope_and_pointer_loss() -> None:
    p = table()
    assert not check(replace(p, section_sheet=999)).levels
    assert not check(replace(p, registered_section=999)).levels
    assert not check(replace(p, applies=(13, 16))).levels
    assert not check(replace(p, lines=p.lines[:-2])).levels
    bare = (*p.lines, Text("11-11", 700, 50))
    both = (*bare, Text("11", 400, 110), Text("11(12)", 580, 110))
    assert check(replace(p, lines=both)).levels
    triple = check(replace(p, lines=(*both, Text("11(12)", 490, 110))))
    assert triple.detail_holds == ("ambiguous_pointers:11:3",)
    assert triple.general_floors == (2, 3, 4) and not triple.sections
    assert not check(replace(p, lines=both[:-1])).levels
    assert not check(replace(p, lines=bare)).levels
    assert not check(
        replace(p, lines=(*bare, Text("11", 400, 110), Text("11(999)", 580, 110)))
    ).levels


def test_unknown_scope_is_not_a_foreign_scope() -> None:
    a = check(PLAN).levels[0]._replace(revision="A")
    b = a._replace(page=13, floor=4, top=14000, bottom=13750)
    assert neighbors([a, b], set())
    for changed in (b._replace(section="6"), b._replace(revision="B"), b._replace(building="5")):
        assert not neighbors([a, changed], set())
    stop = Barrier(a.source, None, 12000)
    assert not neighbors([a, b], {stop})
    assert not neighbors([a, b], {stop._replace(building="9")})
    for other in (
        stop._replace(source="other"),
        stop._replace(revision="B"),
        stop._replace(section="7"),
    ):
        assert neighbors([a, b], {other})
    assert neighbors(
        [a._replace(building="1"), b._replace(building="1")], {stop._replace(building="2")}
    )


def test_conflicting_building_sources() -> None:
    p = table()
    assert not check(replace(p, section_building="6")).levels
    assert not check(replace(p, lines=(*p.lines, Text("Корпус №6", 1, 1)))).levels
    assert not check(replace(PLAN, lines=(*PLAN.lines, Text("Корпус 5", 1, 1)))).levels
