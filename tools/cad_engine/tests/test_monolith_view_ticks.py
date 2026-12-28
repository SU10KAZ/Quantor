"""Засечки вида: жирные читаются только без тонких. PYTHONPATH как у test_monolith_scale."""

import monolith_view_masks as masks
import pymupdf
import pytest
from cad_monolith.params import load_params
from monolith_view_masks import MarkGrid, View, only_review, view_ticks

WIN = (0.0, 0.0, 600.0, 400.0)


def _chain(
    page: pymupdf.Page, y: float, ticks: list[float], label: str, pen: float
) -> None:
    page.draw_line((ticks[0], y), (ticks[-1], y), width=0.25)
    for x in ticks:
        for d in (-2.4, 2.4):
            page.draw_line((x, y), (x + d, y - d), width=pen)
    middle = (ticks[0] + ticks[1]) / 2
    start = middle - pymupdf.get_text_length(label, fontsize=8) / 2
    page.insert_text((start, y - 3), label, fontsize=8)


def test_bold_ticks_are_read_only_when_the_view_has_no_thin_ones() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        _chain(page, 100, [100.0, 300.0], "7000", 0.84)
        bars, check_only = view_ticks(page, WIN)
        assert [(c.start, c.end, c.value) for c in bars] == [(100.0, 300.0, 7000)]
        assert check_only
        # Появился размер с тонкими засечками: жирные больше не читаются.
        _chain(page, 200, [100.0, 300.0], "7100", 0.25)
        bars, check_only = view_ticks(page, WIN)
        assert [c.value for c in bars] == [7100] and not check_only


def test_bold_dimension_with_a_second_tick_at_its_end_is_not_a_control() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        # 9020 до оси или до грани в 0,72 pt от неё: подпись подходит к обоим концам.
        _chain(page, 100, [100.0, 227.08, 227.8], "9020", 0.84)
        _chain(page, 200, [100.0, 300.0], "7000", 0.84)
        assert [c.value for c in view_ticks(page, WIN).bars] == [7000]


def test_view_passes_bold_ticks_and_loose_marks_to_the_scale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def stop(*_: object, **kwargs: object) -> None:
        seen.update(kwargs)
        raise ValueError("stop")

    monkeypatch.setattr(masks, "_plan_scale", stop)
    loose: MarkGrid = {"loose_marks": ["2п"], "loose_pt": [[200.0, 20.0]]}
    view: View = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "building_axes": {},
        "axes": {"x_pt": {"1п": 100.0}, "y_pt": {"Ап": 100.0}, "rotation_deg": 0},
        "line_confirmed_marks": ["1п", "Ап"],
        "mark_grid": loose,
    }
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        _chain(page, 100, [100.0, 300.0], "7000", 0.84)
        with pytest.raises(ValueError, match="stop"):
            masks.process(
                pdf, page, load_params(None), [view], [], "vertical", empty_sheet=False
            )
    assert seen == {"check_only": True, "loose": loose, "plan": None}


def test_review_contours_alone_do_not_make_a_sheet() -> None:
    assert only_review([]) and only_review([{"class": "review"}])
    assert not only_review([{"class": "review"}, {"class": "wall"}])
