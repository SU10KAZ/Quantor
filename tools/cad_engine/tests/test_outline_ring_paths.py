"""Привязка к штриху требует положительной площади у каждого пикселя."""

import numpy as np
import outline_ink
import outline_leaders
import outline_ring_paths as paths
import pymupdf
import pytest
from cad_monolith.plan_masks import MaskProfile
from numpy.typing import NDArray
from shapely import Polygon, box

BLUE = (0.03, 0.1, 0.9)
WIN = (10.0, 20.0, 60.0, 70.0)


def _review(
    page: pymupdf.Page,
    gap: NDArray[np.uint8] | None = None,
    removed: NDArray[np.uint8] | None = None,
) -> dict[str, object]:
    sources = gap if gap is not None else np.zeros((100, 100), dtype=np.uint8)
    if gap is None:
        sources[10, 4:8] = paths.COLOR_OVER_FILL
    delta = removed if removed is not None else np.zeros_like(sources)
    part = Polygon(box(1, 1, 99, 99).exterior, [box(4, 10, 8, 11).exterior])
    return paths.ring_paths(page, [part], sources, delta, WIN, 2)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cap", [0, 1])
def test_stroke_meets_cells_off_center(rotation: int, cap: int) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=100, height=120)
        page.draw_line((11, 25.02), (15, 25.02), color=BLUE, width=0.1, lineCap=cap)
        page.set_rotation(rotation)
        assert _review(page) == {
            "review_only": True,
            "counts": {"stroke": 1},
            "matches": [
                {"part": 0, "ring": 1, "seqno": 0, "kind": "stroke", "pixels": 4}
            ],
        }


@pytest.mark.parametrize(
    ("end", "y", "kind"),
    [(15.0, 24.75, "unmatched"), (13.0, 25.25, "partial")],
)
def test_tangent_and_short_line(end: float, y: float, kind: str) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_line((11, y), (end, y), color=BLUE, width=0.5, lineCap=1)
        result = _review(page)
        assert result["counts"] == {kind: 1}
        assert not result["matches"]


@pytest.mark.parametrize("reverse", [True, False])
def test_second_path_over_single_cell_vetoes_match(reverse: bool) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_line((11, 25.25), (15, 25.25), color=BLUE, width=0.5)
        page.draw_rect((12, 25, 12.5, 25.5), color=None, fill=BLUE, overlay=reverse)
        result = _review(page)
        assert result["counts"] == {"ambiguous": 1} and not result["matches"]


@pytest.mark.parametrize("source", [0, 1, 2, 3])
def test_native_gap_or_restored_text_vetoes_match(source: int) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_rect((11, 25, 15, 26), fill=BLUE, color=None)
        gap = np.zeros((100, 100), dtype=np.uint8)
        gap[10, 4:8] = paths.COLOR_OVER_FILL
        gap[10, 5] = source
        delta = np.zeros_like(gap)
        if source == paths.COLOR_OVER_FILL:
            delta[10, 5] = 1
        gap.setflags(write=False)
        delta.setflags(write=False)
        result = _review(page, gap, delta)
        assert result["counts"] == {"mixed": 1} and not result["matches"]


@pytest.mark.parametrize(
    ("x", "expected"), [(11, "clipped_fill"), (13, "partial"), (14, "unmatched")]
)
def test_clip_not_bounding_rectangle(x: int, expected: str) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=100, height=100)
        page.draw_rect((10, 23, 18, 30), fill=BLUE, color=None)
        (ref,) = page.get_contents()
        clip = f"q {x} 73 m 17 73 l 17 78 l {x} 77 l {x} 73 l W n\n".encode()
        doc.update_stream(ref, clip + doc.xref_stream(ref) + b"\nQ")
        result = _review(doc.reload_page(page))
        assert result["counts"] == {expected: 1}


@pytest.mark.parametrize(
    ("limit", "reason"),
    [
        ("MAX_PIXELS", "ring_pixel_budget"),
        ("MAX_PATHS", "ring_path_budget"),
        ("MAX_RING_CELLS", "ring_comparison_budget"),
        ("MAX_COMPARISONS", "ring_comparison_budget"),
    ],
)
def test_budget_does_not_publish_partial_results(
    monkeypatch: pytest.MonkeyPatch, limit: str, reason: str
) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_rect((10, 23, 18, 30), fill=BLUE, color=None)
        monkeypatch.setattr(paths, limit, 0)
        assert _review(page) == {"hold": reason}


def test_dashes_do_not_become_a_continuous_stroke() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_line((11, 25), (15, 25), color=BLUE, width=0.5, dashes="[1 1] 0")
        assert _review(page) == {"hold": "unsupported_color_path"}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("case", ["free", "hole", "excluded", "no_label", "slope"])
def test_arrow_crossing_a_cut_never_owns_the_cut(rotation: int, case: str) -> None:
    win = (0.0, 0.0, 200.0, 100.0)
    with pymupdf.open() as doc:
        page = doc.new_page(width=200, height=100)
        pixels = np.full((200, 400), 222, dtype=np.uint8)
        if case == "hole":
            pixels[75:129, 130:160] = 255
        page.insert_image(
            page.rect,
            pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 400, 200, pixels.tobytes(), False),
        )
        for end in [(124, 50), (36, 52), (36, 48)]:
            page.draw_line((30, 50), end, color=BLUE, width=0.4, lineCap=1)
        if case != "no_label":
            text = "2.5%" if case == "slope" else "SLAB"
            page.insert_text((126, 53), text, fontsize=8, color=BLUE)
        page.set_rotation(rotation)
        leaders = outline_leaders.survey(page, win)
        assert len(leaders.candidates) == int(case not in {"no_label", "slope"})
        tiles, rate, _ = outline_ink.registered_tiles(doc, page, win)
        visible = outline_ink._visible_overlay(page, win, rate, tiles)
        excluded = [(130, 75, 160, 129)] if case == "excluded" else []
        profile = MaskProfile()
        codes = outline_ink.classify(tiles, visible, profile, 5, excluded)
        sources = outline_ink._gap_sources(codes, tiles, visible, profile)
        parts = outline_ink.envelopes(codes)
        result = paths.ring_paths(page, parts, sources, np.zeros_like(codes), win, rate)
        assert result["review_only"] and not result["matches"]
        if case in {"hole", "excluded"}:
            assert not codes[75:129, 130:160].any()
            assert all(p.intersection(box(130, 75, 160, 129)).area == 0 for p in parts)
