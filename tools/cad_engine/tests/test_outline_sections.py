"""Автономная проверка: настоящие окружности, штрихи и текстовый слой PDF."""

import outline_sections
import pymupdf
import pytest
from cad_monolith import line_plans
from cad_monolith.axis_markers import Bubble
from cad_monolith.params import load_params
from monolith_axis_scale import fit_axis_grid_scale, local_printed
from outline_sections import Caption, candidate, split

TITLE = "План несущих конструкций 5 этажа"
PARAMS = load_params(None)


def sheet(rotation: int, case: str = "", fragments: tuple[str, ...] = ()) -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page(width=900, height=1200)
        page.set_rotation(rotation)
        matrix = page.derotation_matrix
        font = pymupdf.Font("cjk")
        page.insert_font(fontname="testfont", fontbuffer=font.buffer)

        def point(x: float, y: float) -> pymupdf.Point:
            result: pymupdf.Point = pymupdf.Point(x, y) * matrix
            return result

        def text(
            x: float, y: float, value: str, size: int = 12, hidden: bool = False
        ) -> None:
            start = x - font.text_length(value, fontsize=size) / 2
            page.insert_text(
                point(start, y),
                value,
                fontname="testfont",
                fontsize=size,
                rotate=rotation,
                render_mode=3 if hidden else 0,
            )

        def mark(x: float, y: float, name: str) -> None:
            page.draw_circle(point(x, y), 14)
            text(x, y + 3, "7." + name, 9)

        text(380, 40, TITLE, hidden=case == "hidden_title")
        text(380, 65, "М 1 : 100", 10, case == "hidden")
        if case == "hidden_conflict":
            text(490, 65, "М 1:50", hidden=True)
        if case == "zero":
            text(520, 65, "0", 10)
        if case == "slab":
            text(510, 200, "План плит")
        if case == "frame":
            page.draw_rect(pymupdf.Rect(10, 10, 890, 1190))
        if case == "cross_line":
            page.draw_line(point(300, 640), point(300, 790), width=0.3)
        if case in {"cross_box", "cross_fill"}:
            page.draw_rect(
                pymupdf.Rect(250, 600, 400, 780) * matrix,
                color=None if case == "cross_fill" else (0, 0, 0),
                fill=(0, 0, 0) if case == "cross_fill" else None,
            )
        for i, letter in enumerate("АБВГ"):
            pos = 160 + i * 150
            mark(pos, 710, str(i + 1))
            mark(65, pos, letter)
            page.draw_line(point(80, pos), point(675, pos), width=0.3)
            if i == 1 and case == "broken":
                page.draw_line(point(pos, 100), point(pos, 180), width=0.3)
                page.draw_line(point(pos, 550), point(pos, 690), width=0.3)
            else:
                page.draw_line(point(pos, 100), point(pos, 690), width=0.3)
        if case in {"service", "service_cross"}:
            text(800, 160, "Сечение 2-2")
            text(800, 185, "M 1:50", 10)
            page.draw_line(point(800, 192), point(800, 231), width=0.3)
            for y in (198, 210):
                page.draw_line(point(760, y), point(840, y), width=0.5)
            mark(800, 245, "2")
            text(790, 1150, TITLE, 5)
            for y in (960, 1030, 1100, 1180):
                page.draw_line(point(680, y), point(890, y), width=0.5)
            page.draw_line(point(680, 960), point(680, 1180), width=0.5)
            if case == "service_cross":
                page.draw_line(point(600, 500), point(770, 500))
            return bytes(doc.tobytes())
        text(310, 795, "Сечение 2-3" if case == "mismatch" else "Сечение 2-2")
        if case != "missing":
            text(310, 820, "M 1:50", 10, case == "hidden_section")
        if case != "orphan":
            page.draw_line(
                point(310, 858 if case == "stub" else 828), point(310, 866), width=0.3
            )
        if case == "side_axis":
            page.draw_line(point(324, 880), point(480, 880))
        if case != "empty_section":
            for y in (833, 845):
                page.draw_line(point(270, y), point(350, y), width=0.5)
        if case in {"small_grid", "tiny_grid"}:
            for i, letter in enumerate("АБВ" if case == "small_grid" else "АБ"):
                pos = 300 + 35 * i
                y = 930 + 35 * i
                mark(pos, 1060, str(i + 1))
                mark(250, y, letter)
                page.draw_line(point(pos, 900), point(pos, 1046), width=0.3)
                page.draw_line(point(264, y), point(400, y), width=0.3)
        else:
            mark(310, 880, "2")
        if case == "inside":
            mark(310, 350, "2")
        if case == "other":
            mark(540, 860, "3")
        if case == "competing":
            for i, letter in enumerate("АБВГ"):
                mark(250 + i * 40, 890, str(i + 1))
                mark(205, 920 + i * 40, letter)
        if case in {"stamp", "shift", "conflict", "same_size"}:
            size = 12 if case == "same_size" else 8
            text(480, 880, TITLE, size)
            text(
                480,
                881 if case == "shift" else 880.001,
                TITLE + " А" if case == "conflict" else TITLE,
                size,
            )
        for i, fragment in enumerate(fragments):
            text(470, 240 + i * 32, fragment)
        return bytes(doc.tobytes())


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_rotated_pdf(rotation: int) -> None:
    with pymupdf.open(stream=sheet(rotation), filetype="pdf") as doc:
        page = doc[0]
        plan = candidate(page, PARAMS)
        assert plan is not None
        # Движок сам отделяет план от сечения с теми же марками: сетка обязана совпасть.
        # Его окно кончается у марок, масштаб вида туда не входит и из него не читается.
        located = line_plans.locate(page, PARAMS)
        assert located is not None
        assert (located.axes, located.net, located.window) == (plan.axes, plan.net, plan.window)
        assert local_printed(page, located.clip, PARAMS) == []
        assert set(plan.axes.x_labels.values()) == {"7.1", "7.2", "7.3", "7.4"}
        assert set(plan.axes.y_labels.values()) == {"7.А", "7.Б", "7.В", "7.Г"}
        assert tuple(pymupdf.Rect(plan.net) * page.rotation_matrix) == pytest.approx(
            (160, 160, 610, 610)
        )
        assert local_printed(page, plan.clip, PARAMS) == [100]
        assert not fit_axis_grid_scale(
            digits_coords=list(plan.axes.x_by_num.values()),
            letters_coords=list(plan.axes.y_by_let.values()),
            numeric_labels=[],
            rotation_deg=plan.axes.rotation_deg,
            printed_denominators=[100],
        )["confirmed"]


@pytest.mark.parametrize(
    "case",
    [
        "inside",
        "other",
        "broken",
        "competing",
        "small_grid",
        "tiny_grid",
        "orphan",
        "stub",
        "side_axis",
        "empty_section",
        "hidden_title",
        "hidden",
        "hidden_section",
        "hidden_conflict",
        "zero",
        "slab",
        "missing",
        "mismatch",
        "shift",
        "conflict",
        "same_size",
        "stamp",
        "service",
        "service_cross",
    ],
)
def test_marks_and_stamp(case: str) -> None:
    with pymupdf.open(stream=sheet(0, case), filetype="pdf") as doc:
        assert (candidate(doc[0], PARAMS) is not None) == (case in {"stamp", "service"})


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("case", ["frame", "cross_box", "cross_line", "cross_fill"])
def test_cut(rotation: int, case: str) -> None:
    with pymupdf.open(stream=sheet(rotation, case), filetype="pdf") as doc:
        assert (candidate(doc[0], PARAMS) is not None) == (case == "frame")


@pytest.mark.parametrize(
    "limit", ["_TEXT", "_LINES", "_MARKS", "_PATHS", "_ITEMS", "_PAIRS"]
)
def test_budget_is_a_veto(monkeypatch: pytest.MonkeyPatch, limit: str) -> None:
    with pymupdf.open(stream=sheet(0), filetype="pdf") as doc:
        page = doc[0]
        assert candidate(page, PARAMS) is not None
        monkeypatch.setattr(outline_sections, limit, 1)
        assert candidate(page, PARAMS) is None


@pytest.mark.parametrize(
    "fragments",
    [
        ("М 1:200",),
        ("узел m 1:20",),
        ("1:100",),
        ("М", "1:200"),
        ("M 1:", "200"),
        ("М 1", ": 50"),
        ("M", "1", ":", "2", "00"),
        ("1：200",),
        ("М 1:5",),
        ("М 1:10000",),
    ],
)
def test_unowned_ratio(fragments: tuple[str, ...]) -> None:
    with pymupdf.open(stream=sheet(90, fragments=fragments), filetype="pdf") as doc:
        assert candidate(doc[0], PARAMS) is None


def test_only_one_clear_cut() -> None:
    main = [Bubble(40, 100, 10), Bubble(350, 380, 10)]
    extras = [Bubble(480, 240, 10)]
    captions = [
        Caption(TITLE, (120, 20, 280, 40)),
        Caption("М 1:100", (180, 50, 220, 60)),
        Caption("Разрез Б-Б", (440, 110, 520, 130)),
        Caption("M 1:20", (460, 140, 500, 150)),
    ]
    page = (0.0, 0.0, 600.0, 800.0)
    assert split(page, main, extras, captions) == (0, 0, 400, 800)
    assert split(page, main, [], captions) is None
    for title in (
        "Схема перекрытий",
        "Раскладка плит",
        "Floor Plan",
        TITLE + " План плит",
    ):
        other = Caption(title, (20, 70, 180, 90))
        assert split(page, main, extras, [*captions, other]) is None
    prose = Caption("я" * 60_000 + ": слово", (10, 80, 200, 90))
    assert split(page, main, extras, [*captions, prose]) is not None
    assert split(page, main, extras, [*captions, prose, prose]) is None
    tail = Caption("0", (223, 50, 227, 60))
    assert split(page, main, extras, [*captions, tail]) is None
    wrapped = Caption("0", (204, 63, 209, 73))
    assert split(page, main, extras, [*captions, wrapped]) is None
    dimension = Caption("700", (190, 63, 209, 73))
    assert split(page, main, extras, [*captions, dimension]) == (0, 0, 400, 800)
    crossing = Caption("10000", (395, 100, 405, 120))
    assert split(page, main, extras, [*captions, crossing]) is None
    captions.extend(
        [
            Caption("Разрез А-А", (540, 110, 600, 130)),
            Caption("M 1:20", (550, 140, 590, 150)),
        ]
    )
    assert split(page, main, [Bubble(525, 240, 10)], captions) is None
