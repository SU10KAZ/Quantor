"""Synthetic, in-memory PDFs only. Text and paths share unrotated page coordinates."""

import outline_leaders
import pymupdf
import pytest
from outline_leaders import survey

BLUE = (0.05, 0.3, 0.9)
BLACK = (0.0, 0.0, 0.0)


def _arrow(page: pymupdf.Page, y: int = 70, *, dashed: bool = False) -> None:
    page.draw_line((90, y), (25, y), color=BLUE, dashes="[6 3] 0" if dashed else None)
    page.draw_polyline([(33, y - 3), (25, y), (33, y + 3)], color=BLUE)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("color", [BLACK, BLUE])
def test_arrow_shelf_keeps_source_items_and_coordinates(
    rotation: int, color: tuple[float, float, float]
) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=180)
        page.draw_polyline([(150, 60), (90, 60), (50, 100)], color=color)
        page.draw_line((50, 100), (55, 91), color=color)
        page.draw_line((59, 95), (50, 100), color=color)
        page.insert_text((95, 56), "PL-12", fontsize=10)
        page.set_rotation(rotation)
        original = page.read_contents()
        report = survey(page, (20, 20, 170, 125))
        (leader,) = report.candidates
        assert leader.kind == "arrow_shelf"
        assert leader.tip_pt == (50, 100)
        assert leader.label.text == "PL-12"
        assert leader.label.bounds_pt[0] == 95
        assert len(leader.strokes) == 4
        assert leader.shelf and leader.shelf.item == 0 and leader.stem.item == 1
        paths = {p["seqno"]: p for p in page.get_cdrawings()}
        for stroke in leader.strokes:
            path = paths[stroke.seqno]
            assert path["items"][stroke.item] == ("l", stroke.start_pt, stroke.end_pt)
            assert stroke.width_pt == path["width"]
        clipped = survey(page, (20, 20, 120, 125))
        assert not clipped.candidates
        assert [h.reason for h in clipped.holds] == ["clipped_evidence"]
        assert page.read_contents() == original and page.rotation == rotation


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_elbow_and_vertical_text(rotation: int) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_line((60, 110), (100, 84))
        page.draw_line((60, 110), (60, 120))
        page.insert_text((63, 144), "H=20", fontsize=9, rotate=90)
        page.set_rotation(rotation)
        (leader,) = survey(page).candidates
        assert leader.kind == "elbow" and leader.tip_pt == (100, 84)
        assert leader.label.direction == (0, -1) and len(leader.strokes) == 2


@pytest.mark.parametrize("separate", [True, False])
def test_circle_to_label_requires_complete_frame(separate: bool) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.draw_circle((30, 60), 2)
        page.draw_line((30, 60), (80, 60))
        page.insert_text((84, 64), "SLAB", fontsize=10)
        if separate:
            page.draw_line((80, 50), (80, 70))
            page.draw_line((80, 50), (135, 50))
            page.draw_line((135, 70), (80, 70))
            assert not survey(page).candidates
            page.draw_line((135, 50), (135, 70))
        else:
            page.draw_rect((80, 50, 135, 70))
        (leader,) = survey(page).candidates
        assert leader.kind == "circle_box" and len(leader.strokes) == 1
        assert len(leader.support_seqnos) == (5 if separate else 2)
        assert leader.support_bounds_pt[1] == (80, 50, 135, 70)


@pytest.mark.parametrize(
    "case", ["ordinary", "axis", "dashed", "number", "slope", "no_text"]
)
def test_generic_line_axis_and_dimension_do_not_qualify(case: str) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        if case == "ordinary":
            page.draw_line((90, 70), (25, 70), color=BLUE)
        else:
            _arrow(page, dashed=case == "dashed")
        if case == "axis":
            page.draw_circle((95, 70), 8)
        if case != "no_text":
            text = {"number": "1200", "slope": "2.5%", "axis": "B"}.get(case, "SLAB")
            page.insert_text((92, 73), text, color=BLUE, fontsize=9)
        report = survey(page)
        assert not report.candidates
        if case == "axis":
            assert report.holds[0].reason == "axis_bubble"
        elif case == "no_text":
            assert report.holds[0].reason == "missing_text"
        elif case in {"number", "slope"}:
            assert report.holds[0].reason == "numeric_or_slope"


@pytest.mark.parametrize(
    "label", ["1200 mm", "R100", "i=0.02", "1:20", "60x80", "2.5 m", "R 10.5 cm"]
)
def test_dimension_at_arrow_tail_is_not_a_callout(label: str) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        _arrow(page)
        page.insert_text((92, 73), label, fontsize=9)
        report = survey(page)
        assert not report.candidates and report.holds[0].reason == "numeric_or_slope"


@pytest.mark.parametrize(
    "label", ["Ø 320 мм", "⌀16", "Ф12", "120 × 80 см", "уклон 1:100", "700х900х40"]
)
def test_dimension_notation(label: str) -> None:
    assert outline_leaders._dimension_or_slope(label)


def test_two_labels_or_branch_do_not_choose_nearest() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        _arrow(page)
        page.insert_text((45, 66), "A-12", fontsize=9)
        (leader,) = survey(page).candidates
        assert leader.kind == "arrow"
        page.insert_text((45, 80), "B-13", fontsize=9)
        result = survey(page)
        assert not result.candidates
        assert result.holds[0].reason == "ambiguous_text"
        assert len(result.holds[0].labels) == 2
        page.draw_line((90, 70), (110, 75))
        page.draw_line((90, 70), (110, 65))
        result = survey(page)
        assert not result.candidates
        assert result.holds[0].reason == "branched_path"


def test_remote_text_and_interior_branch() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        _arrow(page)
        page.insert_text((110, 73), "SLAB", fontsize=9)
        assert not survey(page).candidates
        page.insert_text((45, 66), "A-12", fontsize=9)
        page.draw_line((50, 70), (65, 110))
        report = survey(page)
        assert not report.candidates and report.holds[0].reason == "branched_path"


def test_shared_label_rejected_even_when_competitor_outside_window() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        _arrow(page)
        page.insert_text((93, 73), "SLAB", fontsize=9)
        page.draw_line((120, 70), (180, 70))
        page.draw_polyline([(172, 67), (180, 70), (172, 73)])
        report = survey(page)
        assert not report.candidates
        assert [h.reason for h in report.holds] == ["ambiguous_target"] * 2
        cropped = survey(page, (10, 10, 130, 100))
        assert not cropped.candidates and len(cropped.holds) == 1


def test_explicit_bounds_and_budget_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page()
        _arrow(page)
        with pytest.raises(ValueError, match="invalid_leader_bounds"):
            survey(page, (5, 5, 5, 20))
        monkeypatch.setattr(outline_leaders, "MAX_CHECKS", 0)
        with pytest.raises(ValueError, match="leader_search_budget"):
            survey(page)
