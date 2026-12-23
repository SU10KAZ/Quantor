"""Контрпримеры к 21. Только синтетика в памяти."""

import pymupdf as pdf
import pytest
from outline_stamp_field import Field, inspect_field
from outline_stamp_identity import _CODE, inspect_page
from outline_stamp_visibility import MIXED, recheck
from test_outline_stamp_identity import CODE, FONT, cover, stamp, write
from test_outline_stamp_visibility import mixed


def _positive_before(page: pdf.Page, *, title: bool = False) -> Field:
    reading = inspect_page(page, cover=title)
    assert reading.visible == CODE
    result = inspect_field(page, reading, cover=title)
    assert result.veto("earlier") == "earlier"
    return result


@pytest.mark.parametrize("title", [False, True])
@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_control(title: bool, angle: int) -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE) if title else stamp(doc, x=318, y=416, width=450)
        if angle:
            page.set_rotation(360 - angle)
            page.remove_rotation()
            page.set_rotation(angle)
        assert _positive_before(page, title=title).clear


@pytest.mark.parametrize("code", ["АБ/42-КРА.6", "АБ-ЮГ/42-П-КР7Б.Ч9", "53/71-КР3"])
def test_other_forms(code: str) -> None:
    with pdf.open() as doc:
        for title in (False, True):
            page = cover(doc, code) if title else stamp(doc, code)
            reading = inspect_page(page, cover=title)
            assert reading.visible == code
            assert inspect_field(page, reading, cover=title).clear


@pytest.mark.parametrize(
    "parts", [("АБ/42-КРА.6",), ("АБ/", "42-", "КРА.6"), ("АБ/42-К", "РА.6")]
)
def test_competitor(parts: tuple[str, ...]) -> None:
    assert _CODE.fullmatch("".join(parts))
    with pdf.open() as doc:
        page = stamp(doc)
        for i, s in enumerate(parts):
            write(page, 80, 265 + 20 * i, s)
        assert _positive_before(page) == Field(scope="competitor")


def test_neighboring_fragments_reverse() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        for i, s in reversed(list(enumerate("АБ/42-КРА.6"))):
            write(page, 80 + 9 * i, 265, s)
            page.draw_line((1, 1), (4, 1))
        reading = inspect_page(page)
        assert reading.geometry == CODE
        assert inspect_field(page, reading) == Field(scope="competitor")


def test_continuation() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        write(page, 80, 150, "-2")
        assert _positive_before(page) == Field(scope="continuation")


@pytest.mark.parametrize("competitor", [False, True])
def test_shared_operation(competitor: bool) -> None:
    with pdf.open() as doc:
        page = mixed(doc, extra="AB")
        if competitor:
            write(page, 500 + FONT.text_length("AB", fontsize=10), 500, "/42-КРА.6")
        prior = inspect_page(page)
        assert prior.hold == MIXED
        assert recheck(page, prior).hold is None
        expected = Field(scope="competitor") if competitor else Field()
        assert inspect_field(page, prior) == expected


def test_duplicate_level() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        refs = page.get_contents()
        doc.update_stream(refs[3], doc.xref_stream(refs[2]))
        assert _positive_before(page) == Field(geometry="distinct_rules")


def test_duplicate_section() -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE)
        write(page, 90, 145, "Раздел 6")
        assert _positive_before(page, title=True) == Field(geometry="label_count")


def test_wrong_title_order() -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE)
        doc.update_stream(page.get_contents()[1], b"")
        write(page, 90, 230, "Раздел 5")
        assert _positive_before(page, title=True) == Field(geometry="title_order")


def test_no_render_for_long_rule() -> None:
    with pdf.open() as doc:
        page = stamp(doc, width=740)
        assert _positive_before(page) == Field(visibility="rule_budget_or_edge")


def test_sign_failure_does_not_decide_field() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        ref = page.get_contents()[-1]
        doc.update_stream(ref, doc.xref_stream(ref).replace(b"BT", b"BT 1 0 0 rg"))
        reading = inspect_page(page)
        assert reading.geometry == CODE and reading.hold == "unsupported_fill"
        result = inspect_field(page, reading)
        assert result.clear
        assert result.veto(reading.hold) == reading.hold


@pytest.mark.parametrize(
    ("title", "index"),
    [(False, 7), (False, 8), (False, 9), (True, 0), (True, 1), (True, 3)],
)
def test_invisible_label(title: bool, index: int) -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE) if title else stamp(doc)
        ref = page.get_contents()[index]
        doc.update_stream(ref, doc.xref_stream(ref).replace(b"BT", b"BT 3 Tr"))
        assert _positive_before(page, title=title) == Field(visibility="paint")


@pytest.mark.parametrize("index", [*range(10), None])
def test_clipped(index: int | None) -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        refs = page.get_contents()
        for ref in refs[:7] if index is None else [refs[index]]:
            doc.update_stream(
                ref, b"q 0 0 5 5 re W n\n" + doc.xref_stream(ref) + b"\nQ"
            )
        assert _positive_before(page) == Field(visibility="effects")


@pytest.mark.parametrize(
    ("title", "rect"),
    [
        (False, (90, 164, 115, 166)),
        (False, (185, 170, 217, 183)),
        (True, (90, 110, 110, 121)),
    ],
)
def test_erased(title: bool, rect: tuple[int, int, int, int]) -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE) if title else stamp(doc)
        page.draw_rect(rect, color=None, fill=(1, 1, 1))
        assert _positive_before(page, title=title).visibility in {
            "rule_erased",
            "label_render_mismatch",
        }


def test_translucent() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        doc.update_stream(page.get_contents()[7], b"")
        page.insert_text(
            (185, 180), "Стадия", fontname="fixture", fontsize=10, fill_opacity=0.8
        )
        assert _positive_before(page).visibility


def test_layer() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        doc.add_ocg("layer")
        assert _positive_before(page) == Field(visibility="layers")


def test_prior_independent() -> None:
    with pdf.open() as doc:
        page = stamp(doc, change="gap")
        assert inspect_field(page, inspect_page(page)) == Field(
            geometry="prior_geometry"
        )
        page = stamp(doc)
        ref = page.get_contents()[-1]
        doc.update_stream(ref, b"q 0 0 5 5 re W n\n" + doc.xref_stream(ref) + b"\nQ")
        reading = inspect_page(page)
        assert reading.hold == "render_mismatch"
        assert inspect_field(page, reading).veto(reading.hold) == reading.hold


def test_reverse_code() -> None:
    with pdf.open() as doc:
        page = stamp(doc)
        for ref in page.get_contents()[-3:]:
            doc.update_stream(ref, b"")
        for i in reversed(range(len(CODE))):
            write(page, 80 + FONT.text_length(CODE[:i], fontsize=10), 121, CODE[i])
            page.draw_line((1, 1), (3, 1))
        assert _positive_before(page).clear
