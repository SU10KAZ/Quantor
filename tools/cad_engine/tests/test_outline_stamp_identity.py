"""Синтетические PDF в памяти, без частных данных."""

import pymupdf as pdf
import pytest
from outline_stamp_identity import agreement, inspect_page

FONT = pdf.Font("cjk")
CODE = "РД-703/91-КР8.АБ.М6"


def write(page: pdf.Page, x: float, y: float, s: str, size: float = 10, mode: int = 0) -> None:
    page.insert_text((x, y), s, fontname="fixture", fontsize=size, render_mode=mode)


def stamp(
    doc: pdf.Document,
    code: str = CODE,
    change: str = "",
    x: int = 50,
    y: int = 100,
    width: int = 300,
) -> pdf.Page:
    page = doc.new_page(width=850, height=700)
    page.insert_font(fontname="fixture", fontbuffer=FONT.buffer)
    for offset in (0, 35, 65, 108, 140):
        page.draw_line((x, y + offset), (x + width, y + offset))
    for dx in [0] if change == "open" else [0, width]:
        page.draw_line((x + dx, y), (x + dx, y + 140))
    for i, label in enumerate(("Стадия", "Лист", "Листов")):
        write(page, x + width - 165 + i * 55, y + 80, label)
    start = x + 30
    split = code.index("КР")
    prefix = code[:split]
    stop = start + FONT.text_length(prefix, fontsize=10)
    write(page, start, y + 21, prefix, mode=3 if change == "hidden" else 0)
    page.draw_line((1, 1), (4, 1))
    write(
        page,
        stop + {"gap": 8, "overlap": -4}.get(change, 0),
        y + 21 + (12 if change == "wrap" else 0),
        code[split:],
        11 if change == "size" else 10,
    )
    if change == "divider":
        page.draw_line((stop, y), (stop, y + 35))
    if change == "erase":
        page.draw_rect((stop, y + 10, stop + 6, y + 25), fill=(1, 1, 1))
    if change == "duplicate":
        write(page, start, y + 21, prefix)
    if change == "different":
        write(page, x, y + 165, "98/13-П-КР7")
    if change == "second":
        write(page, x + 170, y + 31, "73/61-КР9")
    return page


def cover(doc: pdf.Document, code: str) -> pdf.Page:
    page = doc.new_page()
    page.insert_font(fontname="fixture", fontbuffer=FONT.buffer)
    write(page, 90, 90, "Проектная документация")
    write(page, 90, 120, "Раздел 5")
    write(page, 90, 180, code)
    write(page, 80 + FONT.text_length(code, fontsize=10) / 2, 195, "Том 5")
    return page


@pytest.mark.parametrize("code", [CODE, "23/98-П-КР9-7", "53/71-КР3", "АБ-ЮГ/42-П-КР7Б.Ч9"])
def test_full_code(code: str) -> None:
    with pdf.open() as doc:
        title = inspect_page(cover(doc, code), cover=True)
        plan = inspect_page(stamp(doc, code))
        section = inspect_page(stamp(doc, code, x=318, y=416, width=450))
        assert plan.operations == 2
        assert plan.visible == code
        assert title.visible == code
        assert agreement([title], plan, section) == (True, True)
        assert agreement([], plan, section) == (False, False)
        assert agreement([title], plan, None) == (False, False)
        other = inspect_page(stamp(doc, code + "-2"))
        assert other.visible == code + "-2"
        assert agreement([title], plan, other) == (False, False)
        assert agreement([title, other], plan, section) == (False, False)


@pytest.mark.parametrize(
    "mutation",
    [
        "hidden",
        "wrap",
        "gap",
        "overlap",
        "open",
        "divider",
        "erase",
        "duplicate",
        "different",
        "second",
        "size",
    ],
)
def test_refuse(mutation: str) -> None:
    with pdf.open() as doc:
        assert inspect_page(stamp(doc, change=mutation)).visible is None


@pytest.mark.parametrize("code", ["А/4-КР2..М", "4/6-КР2–9", "3/4-КР3.С 5", "5/7-КР2-"])
def test_format(code: str) -> None:
    with pdf.open() as doc:
        assert inspect_page(stamp(doc, code)).geometry is None


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_away(angle: int) -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        page.set_rotation(angle)
        assert inspect_page(page).geometry is None


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_displayed_horizontal(angle: int) -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        page.set_rotation(360 - angle)
        page.remove_rotation()
        page.set_rotation(angle)
        assert inspect_page(page).visible == CODE


def test_clip_preserves_geometry_only() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        ref = page.get_contents()[-1]
        doc.update_stream(ref, b"q 0 0 5 5 re W n\n" + doc.xref_stream(ref) + b"\nQ")
        reading = inspect_page(page)
        assert reading.geometry == CODE
        assert reading.hold == "render_mismatch"
        assert reading.visible is None


def test_separator_space() -> None:
    with pdf.open() as doc:
        page = stamp(doc, CODE.replace("-КР", " -КР"))
        assert inspect_page(page).visible == CODE


def test_image_in_cell() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        patch = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 3, 3), False)
        patch.clear_with(0)
        page.insert_image((200, 109, 210, 115), pixmap=patch)
        assert inspect_page(page).hold == "image"


def test_competing_title() -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE)
        write(page, 90, 250, CODE)
        assert inspect_page(page, cover=True).hold == "title_candidates"


def test_second_frame() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        for y in (300, 328, 365, 400, 450):
            page.draw_line((50, y), (400, y))
        page.draw_line((50, 300), (50, 450))
        page.draw_line((400, 300), (400, 450))
        for x, label in enumerate(("Стадия", "Лист", "Листов")):
            write(page, 200 + x * 50, 380, label)
        assert inspect_page(page).hold == "frame"


def test_each_glyph_separate_reverse_order() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        for ref in page.get_contents()[-3:]:
            doc.update_stream(ref, b"")
        for i in reversed(range(len(CODE))):
            write(page, 80 + FONT.text_length(CODE[:i], fontsize=10), 121, CODE[i])
            page.draw_line((1, 1), (3, 1))
        reading = inspect_page(page)
        assert reading.operations == len(CODE)
        assert reading.visible == CODE
