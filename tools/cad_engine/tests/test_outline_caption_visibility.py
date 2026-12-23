"""Контроли видимости без замены локализатора и без вычисления масштаба."""

from io import BytesIO

import pymupdf as pdf
import pytest
from outline_caption_visibility import veto
from outline_sections import candidate
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from test_outline_sections import PARAMS, sheet

WINDOW = (0.0, 0.0, 270.0, 170.0)
BLACK = (0.0, 0.0, 0.0)


@pytest.mark.parametrize(
    ("color", "width", "opacity"),
    [
        ((1, 1, 1), 0.075, 1),
        ((1, 1, 1), 0.01, 1),
        ((0.5, 0.5, 0.5), 0.01, 1),
        ((0, 1, 1), 0.01, 1),
        ((1, 0, 1), 0.01, 1),
        ((1, 1, 0), 0.01, 1),
        ((0, 0, 1), 0.075, 0.5),
        (BLACK, 0.01, 0.5),
        (BLACK, 0.01, 0),
        (BLACK, 0.3, 1),
    ],
)
def test_stroke_veto(
    color: tuple[float, float, float], width: float, opacity: float
) -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text(
            (60, 90),
            "M 1:100",
            fontsize=14,
            render_mode=2,
            fill=BLACK,
            color=color,
            border_width=width,
            stroke_opacity=opacity,
        )
        assert veto(page, WINDOW, None) is not None
        assert veto(page, WINDOW, "printed_scale_veto") == "printed_scale_veto"


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("mode", [0, 2])
def test_shifted_crop(rotation: int, mode: int) -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text(
            (125, 190),
            "M 1:100",
            fontsize=14,
            render_mode=mode,
            fill=BLACK,
            color=BLACK,
            border_width=0.01,
        )
        page.set_cropbox(pdf.Rect(65, 100, 440, 510))
        page.set_rotation(rotation)
        assert veto(page, WINDOW, None) is None
        page.set_rotation(0)
        page.draw_rect((106, 77, 114, 94), color=None, fill=(1, 1, 1))
        page.set_rotation(rotation)
        assert veto(page, WINDOW, None) == "render_mismatch"


def test_separate_stroke_is_not_a_reference() -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        for mode in (0, 1):
            page.insert_text(
                (60, 90),
                "M 1:100",
                fontsize=14,
                render_mode=mode,
                fill=BLACK,
                color=BLACK,
                border_width=0.01,
            )
        assert veto(page, WINDOW, None) is not None


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("layout", ["", "service"])
def test_01b(rotation: int, layout: str) -> None:
    with pdf.open(stream=sheet(rotation, layout)) as doc:
        page = doc[0]
        plan = candidate(page, PARAMS)
        if layout == "service" and rotation in {90, 270}:
            # На узкой стороне исходная рамка штампа вне страницы.
            assert plan is None
            assert veto(page, None, None) == "no_plan"
            return
        assert plan is not None
        assert veto(page, plan.clip, None) is None
        cover = pdf.Rect(330, 53, 430, 69) * page.derotation_matrix
        page.draw_rect(cover, fill=(1, 1, 1), color=None)
        with pdf.open(stream=doc.tobytes()) as modified:
            page = modified[0]
            old = candidate(page, PARAMS)
            assert old is not None and old.clip == plan.clip
            assert veto(page, old.clip, None) == "render_mismatch"


@pytest.mark.parametrize("case", ["hidden", "hidden_conflict", "hidden_section"])
def test_existing_refusal(case: str) -> None:
    with pdf.open(stream=sheet(0, case)) as doc:
        assert candidate(doc[0], PARAMS) is None
        assert veto(doc[0], None, None) == "no_plan"


def test_competitor_cannot_clear_veto() -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 90), "M 1:100")
        page.insert_text((62, 130), "M 1:50")
        page.draw_rect((58, 110, 150, 140), color=None, fill=(1, 1, 1))
        assert veto(page, WINDOW, None) == "ambiguous_label"
        assert veto(page, WINDOW, "printed_scale_veto") == "printed_scale_veto"


@pytest.mark.parametrize(
    ("case", "allowed"),
    [
        ("early", True),
        ("frame", True),
        ("transparent", True),
        ("white", False),
        ("translucent", False),
        ("partial", False),
        ("line", False),
        ("image", False),
        ("other_text", False),
        ("white_text", False),
        ("zero_alpha", False),
        ("weak", False),
        ("invisible", False),
    ],
)
def test_paint(case: str, allowed: bool) -> None:
    with pdf.open() as doc:
        page = doc.new_page()
        white = (1, 1, 1)
        page.insert_text(
            (60, 90),
            "M 1:100",
            fontsize=14,
            color=white if case == "white_text" else (0, 0, 0),
            fill_opacity={"zero_alpha": 0.0, "weak": 0.5}.get(case, 1.0),
            render_mode=3 if case == "invisible" else 0,
        )
        box = pdf.Rect(54, 72, 120, 94)
        if case in {"early", "transparent", "white", "translucent"}:
            page.draw_rect(
                box,
                color=None,
                fill=white,
                overlay=case != "early",
                fill_opacity={"transparent": 0.0, "translucent": 0.2}.get(case, 1.0),
            )
        if case == "frame":
            page.draw_rect((59, 78, 112, 91), width=0.25)
        if case == "partial":
            page.draw_rect((108, 78, 112, 92), color=None, fill=white)
        if case == "line":
            page.draw_line((50, 84), (115, 84), width=1.5)
        if case == "image":
            image = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 4, 4), 0)
            image.clear_with(255)
            page.insert_image(box, pixmap=image, keep_proportion=False)
        if case == "other_text":
            page.insert_text((102, 90), "8")
        assert (veto(page, WINDOW, None) is None) == allowed


def _writer(clip: bytes, kern: bytes = b"-10") -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(360, 240)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Courier"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(
        b"q " + clip + b" BT /F 16 Tf 76 150 Td [(M 1:) " + kern + b" (100)] TJ ET Q"
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


@pytest.mark.parametrize(
    ("clip", "allowed"),
    [
        (b"", True),
        (b"72 140 76 30 re W n", True),
        (b"72 140 67 30 re W n", False),
        (b"0 0 20 20 re W n", False),
    ],
)
def test_pdf_clip(clip: bytes, allowed: bool) -> None:
    with pdf.open(stream=_writer(clip)) as doc:
        assert (veto(doc[0], WINDOW, None) is None) == allowed


def test_tight_kerning_is_not_proven() -> None:
    with pdf.open(stream=_writer(b"", b"10")) as doc:
        assert veto(doc[0], WINDOW, None) == "overlapping_glyphs"


def test_wrong_position_and_budget() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=2000, height=800)
        page.insert_text((360, 240), "M 1:100", fontsize=120)
        assert veto(page, WINDOW, None) == "missing_label"
        assert veto(page, (0, 0, 2000, 800), None) == "roi_budget_or_edge"
