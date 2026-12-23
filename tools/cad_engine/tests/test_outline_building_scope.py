"""Синтетические проверки идентичности вида, осей, цепочек, конкуренции."""

from dataclasses import replace

import pytest
from outline_building_scope import (
    Plan,
    Section,
    check,
    compare,
    explicit_building,
    owners,
    sheet_identity,
)
from outline_building_scope_graphics import (
    Segment,
    Stroke,
    axis_witness,
    dashed,
    dimension_chain,
    key_plan,
    split_ticks,
)
from outline_building_scope_sheet import (
    Text,
    headers,
    stamp_box,
    title_pages,
    unique_pair,
    unique_view,
)

X = (("1", 0.0), ("2", 100.0), ("3", 200.0), ("4", 300.0))
Y = (("А", 200.0), ("Б", 100.0), ("В", 0.0))
LEFT = Section("L", "1", "2", "А", "В")
RIGHT = Section("R", "3", "4", "А", "В")
SLAB = Plan(
    "d" * 64,
    1,
    "volume",
    "horizontal",
    3000,
    X,
    Y,
    (3000, 3000, 3000),
    (3000, 3000),
    (LEFT, RIGHT),
    30.0,
    (),
)
WALL = replace(
    SLAB,
    page=2,
    kind="vertical",
    x=tuple((s, v + 10) for s, v in X),
    y=tuple((s, v + 20) for s, v in Y),
)
BOX = (25.0, 30.0, 50.0, 45.0)


def test_translation_and_no_extension() -> None:
    views = (SLAB, WALL)
    assert not compare(*views)
    assert owners(views, WALL, BOX) == ("L",)
    assert owners(views, WALL, (211, 44, 254, 64)) == ("R",)
    assert not owners(views, WALL, (140, 30, 160, 40))
    assert not owners(views, WALL, (40, 30, 112, 40))
    assert not owners(views, WALL, (40, 19.999, 55, 40))
    assert not owners(views, WALL, (40, 24, 40, 44))
    assert not owners((SLAB, SLAB, WALL), WALL, BOX)
    assert not owners((SLAB, WALL, replace(WALL, page=5, holds=("excluded",))), WALL, BOX)
    assert not owners((WALL,), WALL, BOX)


@pytest.mark.parametrize(
    "bad",
    [
        replace(WALL, stamp="other"),
        replace(WALL, pdf_sha256="e" * 64),
        replace(WALL, elevation_mm=3001),
        replace(WALL, mm_per_pt=30.12),
        replace(WALL, mm_per_pt=float("nan")),
        replace(WALL, holds=("ambiguous_scale",)),
        replace(WALL, holds=("excluded",)),
        replace(WALL, holds=("overlapping_views",)),
        replace(WALL, x=tuple(reversed(WALL.x))),
        replace(WALL, x=(("X", 10.0), *WALL.x[1:])),
        replace(WALL, x=(("2", 10.0), *WALL.x[1:])),
        replace(WALL, x=(("1", 10.0), ("2", 110.4), ("3", 210.8), ("4", 310.8))),
        replace(WALL, x_dimensions=(3000, 3000, 3001)),
        replace(WALL, x_dimensions=(3000, 3000)),
        replace(WALL, sections=()),
        replace(WALL, sections=(RIGHT,)),
        replace(WALL, sections=(RIGHT, LEFT)),
        replace(WALL, sections=(replace(LEFT, right="5"), RIGHT)),
        replace(WALL, sections=(replace(LEFT, right="4"), RIGHT)),
        replace(WALL, sections=(replace(LEFT, label="R"), RIGHT)),
    ],
)
def test_same_pitch_is_not_identity(bad: Plan) -> None:
    assert compare(SLAB, bad)
    assert not owners((SLAB, bad), bad, BOX)


def test_stamp_and_level() -> None:
    code = "77/44-П-КР7"
    cover = f'"Жилой дом с садом" по адресу: тест, стр. 8 {code}'
    title = "Схема вертикальных конструкций на отм. +3,100"
    stamp = cover + " " + title
    witness = sheet_identity(cover, stamp, title.replace(",", "."), "vertical")
    assert witness and witness[1] == 3100
    assert not sheet_identity(cover + "1", stamp, title, "vertical")
    assert not sheet_identity(cover, stamp + " Корпус 2", title, "vertical")
    assert not sheet_identity(cover, stamp, "Фрагмент " + title, "vertical")
    assert not sheet_identity(cover, stamp, title + " +3.300", "vertical")
    assert not sheet_identity(cover, stamp, title, "horizontal")
    assert not sheet_identity(cover, stamp.replace("стр. 8", "стр. 9"), title, "vertical")


def test_explicit() -> None:
    assert explicit_building("Том. Корпус 8", "Корпус №8") == "8"
    for bad in [
        "Корпус 9",
        "Корпус 8/9",
        "Корпус 8 и 9",
        "Корпус 8 Корпус 9",
        "8С",
        "Корпуса 8",
    ]:
        assert explicit_building("Корпус 8", bad) is None


def test_actual_dashes_only() -> None:
    lines = [(i * 10.0, i * 10.0 + 8) for i in range(10)]
    assert dashed(lines, 0, 96)
    assert not dashed(lines, 0, 99)
    assert not dashed(lines[1:], 0, 96)
    assert not dashed(lines[:4] + lines[5:], 0, 96)


@pytest.mark.parametrize("vertical", [True, False])
def test_measured_chain(vertical: bool) -> None:
    def p(x: float, y: float) -> tuple[float, float]:
        return (y, x) if vertical else (x, y)

    lines: list[Segment] = [(p(0, 0), p(200, 0))]
    for i in (0, 100, 200):
        lines.extend([(p(i, 0), p(i + 2, 2)), (p(i - 2, -2), p(i, 0))])
    coords = (0.0, 100.0, 200.0)
    labels = [(p(50, 5), 3000), (p(150, 5), 3000)]
    assert len(split_ticks(lines)) == 3
    assert dimension_chain(coords, vertical, lines, labels, ()) == (3000, 3000)
    assert not dimension_chain(coords, vertical, lines[:-1], labels, ())
    assert not dimension_chain(coords, vertical, lines[1:], labels, ())
    assert not dimension_chain(coords, vertical, lines, labels + labels, ())
    assert not dimension_chain(coords, vertical, lines, labels, ((-1, -1, 10, 10),))


def test_key_plan_requires_leaders_and_all_controls() -> None:
    rings = [
        ("1", 10.0, 50.0, 2.0),
        ("2", 20.0, 50.0, 2.0),
        ("3", 30.0, 50.0, 2.0),
        ("4", 40.0, 50.0, 2.0),
        ("А", 2.0, 40.0, 2.0),
        ("В", 2.0, 10.0, 2.0),
    ]
    regions = [("L", (10.0, 10.0, 20.0, 40.0)), ("R", (30.0, 10.0, 40.0, 40.0))]
    lines: list[Segment] = [((u, 48.0), (u, 40.0)) for u in (10.0, 20.0, 30.0, 40.0)]
    lines.extend([((4.0, 40.0), (10.0, 40.0)), ((4.0, 10.0), (10.0, 10.0))])
    assert not key_plan(X, Y, rings, regions, lines, ())
    rings.extend([("А", 22.0, 40.0, 2.0), ("В", 22.0, 10.0, 2.0)])
    lines.extend([((24.0, 40.0), (30.0, 40.0)), ((24.0, 10.0), (30.0, 10.0))])
    assert key_plan(X, Y, rings, regions, lines, ()) == (LEFT, RIGHT)
    assert not key_plan(X, Y, rings, regions, lines[:-1], ())
    assert not key_plan(X, Y, rings, regions, [((10.0, 48.0), (10.0, 41.0)), *lines[1:]], ())
    assert not key_plan(X, Y, rings[:-1], regions, lines, ())
    assert not key_plan(X, Y, rings + rings, regions, lines, ())
    assert not key_plan(X, Y, rings, regions[:1], lines, ())
    assert not key_plan(X, Y, rings, regions, lines, ((9, 42, 12, 44),))
    assert not check(SLAB)


@pytest.mark.parametrize(
    "other",
    ["8.2", "8", "8.1-2", "8.1/2", "8.1.3", "8.1А", "8.1 и 9", "8.1 Секция 3", "8.1 3С", ""],
)
def test_full_number(other: str) -> None:
    assert explicit_building("Корпус 8.1", "Корпус " + other) is None


def test_repeated_building_or_empty_field() -> None:
    assert explicit_building("Корпус 8.1", "Корпус №8.1") == "8.1"
    assert explicit_building("Корпус 8.1 Корпус 8.2", "Корпус 8.1") is None
    assert explicit_building("Корпус 8", "Корпус №\n8") is None
    assert explicit_building("Корпус 8", "Корпус 8 .1") is None
    assert explicit_building("Корпус 8", "Корпус 8\nКорпус") is None


def test_full_volume_identity() -> None:
    title = "Схема вертикальных конструкций на отм. +3.000"
    cover = '"Жилой дом с садом" по адресу: тест, стр. 8 77/44-П-КР7'
    stamp = cover + " " + title
    assert sheet_identity(cover, stamp, title, "vertical")
    for bad in (cover + "-2", cover + " Корпус 2 Корпус 3", cover + " Секция 1", cover + " Корпус"):
        assert not sheet_identity(bad, stamp, title, "vertical")
        assert not sheet_identity(cover, bad + " " + title, title, "vertical")


def test_axis_alternatives_and_opposite_ends() -> None:
    frame = (0.0, 0.0, 200.0, 200.0)
    runs: list[Stroke] = [((50.0, 20.0 + j * 15), (50.0, 30.0 + j * 15), 0.3) for j in range(10)]
    clone: list[Stroke] = [((100.0, a[1]), (100.0, b[1]), w) for a, b, w in runs]
    top = ("1", 50.0, 15.0, 5.0)
    bottom = ("1", 50.0, 170.0, 5.0)
    shifted = ("1", 100.0, 15.0, 5.0)
    args = ("1", 50.0, 0, (35.0, 145.0))
    assert axis_witness(*args, [top], runs, frame, ()) == 50
    assert axis_witness(*args, [top, bottom], runs, frame, ()) == 50
    assert axis_witness(*args, [top, shifted], runs + clone, frame, ()) is None
    assert axis_witness(*args, [top, top], runs, frame, ()) is None
    assert axis_witness(*args, [top, bottom], runs[1:], frame, ()) is None
    assert axis_witness(*args, [top], runs, frame, ((49, 50, 51, 60),)) is None
    assert axis_witness(*args, [top, shifted], runs + clone, frame, ((95, 10, 105, 20),)) is None


def test_stamp_found_by_fields_and_rules() -> None:
    text: list[Text] = [
        ((40, 35, 50, 39), "Стадия"),
        ((60, 36, 64, 39), "Лист"),
        ((75, 35, 80, 40), "Листов"),
    ]
    segments: list[Segment] = [
        ((10, 10), (10, 60)),
        *(((10.0, y), (95.0, y)) for y in (10.0, 20.0, 30.0, 50.0)),
    ]
    assert stamp_box(text, segments) == (10, 10, 95, 60)
    assert not stamp_box(text[1:], segments)
    assert not stamp_box(text, segments[1:])
    assert not stamp_box(text, [*segments, ((11, 10), (11, 60))])
    assert title_pages({9: "ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ Раздел 2 Том 5", 2: "Раздел 2"}) == (9,)


def test_titles_anywhere_and_competition() -> None:
    title = "Схема расположения вертикальных конструкций +3.000"
    stamp = (20.0, 10.0, 190.0, 80.0)
    text: list[Text] = [((10, 750, 120, 770), title), ((30, 30, 120, 50), title)]
    frames = [(0.0, 700.0, 400.0, 950.0)]
    assert unique_view(text, stamp, frames, (), title) == 0
    assert unique_view(text, None, frames, (), title) is None
    for y in (820.0, 600.0):
        rival: Text = ((10, y, 150, y + 10), "План горизонтальных конструкций +4.000")
        assert unique_view([*text, rival], stamp, frames, (), title) is None
    claims = {
        1: headers([((0, 100, 10, 120), "План перекрытия +3.000")], None),
        2: headers(text, stamp),
    }
    assert unique_pair((WALL, SLAB), claims, 3000) == (1, 2)
    assert not unique_pair((WALL, SLAB, replace(WALL, page=3)), claims, 3000)
    assert not unique_pair((SLAB, WALL), {**claims, 3: claims[1]}, 3000)
    assert not unique_pair((SLAB, WALL), {**claims, 1: claims[1] * 2}, 3000)
    mixed: Text = (text[0][0], title + " +5.000")
    assert not unique_pair((SLAB, WALL), {**claims, 2: [mixed]}, 3000)
    second: Text = (text[0][0], title + " План другого этажа")
    assert unique_view([second], stamp, frames, (), second[1]) is None


def test_contents_requires_both_evidence_and_page_reference() -> None:
    caption: Text = ((0, 0, 10, 10), "Содержание тома")
    entry: Text = ((0, 90, 100, 100), "Схема расположения вертикальных конструкций +3.000……...14")
    title: Text = ((0, 210, 120, 240), "План этажа +3.000")
    assert headers([caption, entry, title], None) == [title]
    assert headers([entry], None) == [entry]


@pytest.mark.parametrize(
    "tail",
    [
        "\n.1",
        "\r\n и 9",
        "\n\nи\n9",
        "\u00a0.\u00a01",
        "\u202f‑2",
        "\n− 4",
        "\n-2",
        "\n№9",
        "\u2028/2",
        "\n9",
        "\nи9",
        "\n\u200b.1",
        "\nА",
    ],
)
def test_broken_number(tail: str) -> None:
    base = "Корпус 8"
    assert explicit_building(base, base + tail) is None
    assert explicit_building(base + tail, base) is None
    assert explicit_building(base + tail, base + tail) is None


def test_separate_fields() -> None:
    assert explicit_building("Корпус\u00a0№\u202f8", "Корпус 8\nПроектная документация") == "8"
    assert not explicit_building("Корпус\n8", "Корпус 8")
    assert not explicit_building("Корпус 8\n.1", "Корпус 8.1")
    base = "12/3-П-КР4\nКорпус 8"
    assert explicit_building(base, base) == "8"
    assert not explicit_building("Проект-42-КР2.А\nКорпус 8", "Проект-42-\nКорпус 8\nКР2.Б")
    for bad in ("12/3-П-КР4\n‑2", "12/3-П-КР5", "12/3-П-КР4\n23-П-\nКР5"):
        assert not explicit_building(base, bad + "\nКорпус 8")


@pytest.mark.parametrize("offset,scale", [(0.0, 1.0), (400.0, 2.5)])
def test_title_chain(offset: float, scale: float) -> None:
    def row(x: int, y: int, width: int, t: str) -> Text:
        return ((offset + x * scale, y * scale, offset + (x + width) * scale, (y + 10) * scale), t)

    title = row(10, 10, 160, "План перекрытия")
    middle = row(30, 22, 100, "на отметке")
    level = row(50, 34, 60, "+10.390")
    frame = (offset, 0.0, offset + 200 * scale, 50 * scale)
    stamp = (offset, 60 * scale, offset + 200 * scale, 100 * scale)
    lines = [level, title, middle]
    assert unique_view(lines, stamp, [frame], (), "План перекрытия на отметке +10.390") == 0
    assert (
        unique_view(lines, stamp, [frame], (level[0],), "План перекрытия на отметке +10.390")
        is None
    )
    a = replace(SLAB, elevation_mm=10390)
    b = replace(WALL, elevation_mm=10390)
    claims = {1: headers(lines, stamp), 2: [row(10, 10, 150, "План стен +10,390")]}
    assert unique_pair((a, b), claims, 10390) == (1, 2)
    other = row(40, 22, 50, "+5.000")
    assert unique_pair((a, b), {**claims, 3: headers([title, other], stamp)}, 10390) == (1, 2)
    for rival in (
        [title, row(50, 22, 50, "+10.390")],
        lines,
        [title, other, row(100, 22, 60, "+10,390")],
        [title, other, level],
        [title, row(210, 22, 50, "+10.390")],
        [title, row(10, 70, 50, "+10.390")],
        [title, row(120, 10, 120, "План стен"), row(100, 22, 100, "+5.000")],
    ):
        assert not unique_pair((a, b), {**claims, 3: headers(rival, stamp)}, 10390)
    assert headers([title, row(10, 70, 50, "+10.390")], stamp) == [title]


@pytest.mark.parametrize("index", [0, 1, 2])
def test_local_evidence_only(index: int) -> None:
    from outline_building_scope_graphics import LocalAxes

    coords = [20.0, 40.0, 70.0, 100.0, 140.0, 170.0]
    x = tuple((str(i), v) for i, v in enumerate(coords))
    y = (("Ю", 80.0), ("С", 20.0))
    regions = [(str(j), (coords[2 * j], 20.0, coords[2 * j + 1], 80.0)) for j in range(3)]
    rings = [(s, u, 100.0, 2.0) for s, u in x]
    runs: list[Segment] = [((u, 98.0), (u, 80.0)) for _, u in x]
    u = coords[2 * index]
    rings.extend((s, u - 10, v, 2.0) for s, v in y)
    runs.extend(((u - 8, v), (u, v)) for _, v in y)
    evidence: list[LocalAxes] = []
    assert not key_plan(x, y, rings, regions, runs, (), diagnostic=evidence)
    assert evidence == [(str(index), str(2 * index), str(2 * index + 1), "Ю", "С")]
    for marks in (rings[1:], rings + rings[-1:], [*rings, ("?", 10.0, 10.0, 1.0)]):
        assert not key_plan(x, y, marks, regions, runs, (), diagnostic=evidence)
        assert not evidence
    assert not key_plan(x, y, rings, regions, runs, ((140, 30, 142, 40),), diagnostic=evidence)
    assert not evidence
