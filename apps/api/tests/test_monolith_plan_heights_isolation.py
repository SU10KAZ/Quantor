"""Высоты по синтетическим маскам. Чтение PDF и генератор для этих проверок не нужны."""

from __future__ import annotations

import sys
import unittest
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import NotRequired, TypedDict
from unittest.mock import patch

type Row = dict[str, object]
type Box = tuple[int, int, int, int]
_COLUMN: Box = (150, 150, 155, 155)
_SLAB: Box = (100, 100, 400, 300)


class _View(TypedDict):
    roi: None
    title: str
    main: NotRequired[str]
    source: NotRequired[str]
    floors: list[int]
    tops_mm: list[int]
    plates: dict[str, Row]
    uprights: NotRequired[dict[str, list[Row]]]
    repeats: NotRequired[dict[str, list[Row]]]


class _Plans(TypedDict):
    views: list[_View]
    failed: NotRequired[str]


class _Page(TypedDict):
    page: int
    sheet: dict[str, str]
    scale: dict[str, float]
    axes: dict[str, dict[str, int]]
    elements: list[Row]
    diagnostics: dict[str, _Plans]


def _element(key: str, kind: str, box: Box, **details: object) -> Row:
    x, y, u, v = box
    ring = [[x, y], [u, y], [u, v], [x, v], [x, y]]
    return {"id": key, "class": kind, "polygons_pt": [[ring]], "details": details}


def _page(
    number: int, top: int, mm: int | None = 200, *, column: Box = _COLUMN, slab: bool = True
) -> _Page:
    elements = [_element("v", "vertical", column)]
    view: _View = {"roi": None, "title": "", "floors": [], "tops_mm": [top], "plates": {}}
    if slab:
        elements.append(_element("s", "slab", _SLAB))
        view["plates"]["s"] = {"mm": mm, "top_mm": top}
    return {
        "page": number,
        "sheet": {"title": ""},
        "scale": {"mm_per_pt": 100.0},
        "axes": {
            "x_pt": {"1": 100, "2": 200, "3": 300, "4": 400},
            "y_pt": {"А": 300, "Б": 200, "В": 100},
        },
        "elements": elements,
        "diagnostics": {"plan_views": {"views": [view]}},
    }


def _view(page: _Page) -> _View:
    return page["diagnostics"]["plan_views"]["views"][0]


def _rows(page: _Page) -> list[Row]:
    return _view(page)["uprights"]["v"]


def _read_plan(_page: object, _lines: object, record: _Page) -> _Plans:
    return record["diagnostics"]["plan_views"]


@unittest.skipUnless(find_spec("shapely"), "Для геометрии нужен Shapely")
class TestPlanHeights(unittest.TestCase):
    engine: ModuleType

    @classmethod
    def setUpClass(cls) -> None:
        # Подменены только зависимости чтения. Посадка, границы фрагмента и геометрия настоящие.
        import_module("shapely")
        tools = Path(__file__).resolve().parents[3] / "tools" / "cad_engine"
        modules = {
            "pymupdf": SimpleNamespace(mupdf=SimpleNamespace(FzErrorBase=RuntimeError)),
            "cad_monolith.opening_marks": SimpleNamespace(Stroke=tuple),
            "cad_monolith.plan_evidence": SimpleNamespace(Line=object),
            "monolith_plan_levels": SimpleNamespace(
                PLATES={"slab", "foundation"},
                plan_views=_read_plan,
                title_levels=lambda _: ([], []),
            ),
        }
        with patch.object(sys, "path", [str(tools), *sys.path]), patch.dict(sys.modules, modules):
            sys.modules.pop("monolith_plan_heights", None)
            cls.engine = import_module("monolith_plan_heights")

    def test_one_fault_after_partial_writes_preserves_two_other_plans(self) -> None:
        low, bad, high = _page(1, 0), _page(2, 1800), _page(3, 3600)
        bad["sheet"]["title"] = _view(bad)["title"] = "Корпус 2"
        _view(low)["title"] = _view(high)["title"] = "Корпус 1"
        original = self.engine.add_heights

        def fail_on_second(pages: list[_Page], draw: object) -> None:
            if any(p["page"] == 2 for p in pages):
                _view(pages[0])["plates"]["s"]["mm"] = None
                _view(pages[-1])["tops_mm"].clear()
                raise ValueError("Сбой расчёта")
            original(pages, draw)

        with patch.object(self.engine, "add_heights", fail_on_second):
            self.engine.add_plan_views([1, 2, 3], [low, bad, high], lambda _: [], lambda _: [])
        assert bad["diagnostics"]["plan_views"] == {"views": [], "failed": "ValueError"}
        assert _view(low)["plates"]["s"]["mm"] == 200
        assert _view(high)["tops_mm"] == [3600]
        assert _rows(low) == [{"height_mm": 3400, "above": "3"}]
        assert _rows(high) == [{"reason": "no_plate_above"}]

    def test_invalid_geometry_between_plans_does_not_authorize_a_height(self) -> None:
        # Лист 3 между этажами по прочитанной отметке, хотя в томе он последний.
        low, high, bad = _page(1, 0), _page(2, 7200), _page(3, 3600)
        bad["elements"][0]["polygons_pt"] = [[]]
        self.engine.add_plan_views([1, 2, 3], [low, high, bad], lambda _: [], lambda _: [])
        assert bad["diagnostics"]["plan_views"]["failed"] == "IndexError"
        assert _rows(low) == [{"reason": "sheet_unread", "above": "3", "candidate_mm": 7000}]
        assert _rows(high) == [{"reason": "no_plate_above"}]

    def test_only_the_incompatible_pair_fails_and_the_rest_still_share_a_grid(self) -> None:
        original = self.engine.add_heights

        def fail_on_pair(batch: list[_Page], draw: object) -> None:
            if {2, 3} <= {p["page"] for p in batch}:
                raise RuntimeError("Ошибка сопоставления")
            original(batch, draw)

        with patch.object(self.engine, "add_heights", fail_on_pair):
            pair = [_page(2, 0), _page(3, 0)]
            self.engine.add_plan_views([1, 2, 3], pair, lambda _: [], lambda _: [])
            assert all(p["diagnostics"]["plan_views"].get("failed") == "RuntimeError" for p in pair)
            pages = [_page(i, 0) for i in range(1, 5)]
            self.engine.add_plan_views([1, 2, 3, 4], pages, lambda _: [], lambda _: [])
        plans = [p["diagnostics"]["plan_views"] for p in pages]
        assert [p.get("failed") for p in plans] == [None, "RuntimeError", "RuntimeError", None]
        assert _view(pages[3])["repeats"]["s"] == [{"top_mm": 0, "sheet": "1", "area_m2": 600.0}]

    def test_known_support_wins_in_both_orders(self) -> None:
        for reverse in (True, False):
            for assumed in (False, True):
                low, weak, known = _page(1, 0), _page(2, 3600, None), _page(3, 3600, 250)
                if assumed:
                    _view(weak)["plates"]["s"].update(mm=300, source="same_fill")
                above = [weak, known] if reverse else [known, weak]
                self.engine.add_heights([low, *above])
                assert _rows(low) == [{"height_mm": 3350, "above": "3"}]

    def test_unknown_nearer_slab_cannot_be_bypassed(self) -> None:
        low = _page(1, 0)
        self.engine.add_heights([low, _page(2, 3600, None), _page(3, 7200)])
        assert _rows(low) == [{"reason": "above_thickness_unknown", "above": "2"}]

    def test_overlapping_labels_with_distinct_tops_are_a_conflict(self) -> None:
        for levels in ((3500, 3600), (3600, 3500)):
            low, high = _page(1, 0), _page(2, 3600)
            for top in levels:
                high["elements"].append(_element(str(top), "zone", _COLUMN, mm=300, top_mm=top))
            self.engine.add_heights([low, high])
            assert _rows(low) == [{"reason": "ambiguous_levels"}]

    def test_two_base_levels_are_not_resolved_by_element_order(self) -> None:
        for reverse in (True, False):
            low = _page(1, 0)
            low["elements"].append(_element("second", "slab", _SLAB))
            _view(low)["plates"]["second"] = {"mm": 200, "top_mm": 30}
            low["elements"].sort(key=lambda el: str(el["id"]), reverse=reverse)
            self.engine.add_heights([low, _page(2, 3600)])
            assert _rows(low) == [{"reason": "ambiguous_levels"}]

    def test_another_label_does_not_cancel_an_explicit_level_dispute(self) -> None:
        low, disputed = _page(1, 0), _page(3, 3400)
        view = _view(disputed)
        view["main"], view["source"] = "s", "title"
        view["plates"]["s"]["top_mm"] = None
        self.engine.add_heights([low, _page(2, 3600), _page(4, 3400), disputed])
        assert _rows(low) == [{"reason": "ambiguous_levels", "above": "3", "candidate_mm": 3200}]

    def test_conflict_only_blocks_the_shared_part_of_a_wall(self) -> None:
        for reverse in (True, False):
            low = _page(1, 0, column=(110, 150, 210, 152))
            first, second = _page(2, 3600), _page(3, 3630)
            second["elements"][-1] = _element("s", "slab", (100, 100, 160, 300))
            above = [first, second] if reverse else [second, first]
            self.engine.add_heights([low, *above])
            assert _rows(low) == [
                {"share": 0.5, "reason": "ambiguous_levels"},
                {"share": 0.5, "height_mm": 3400, "above": "2"},
            ]

    def test_pack_uses_the_signed_slab_and_rejects_conflicting_thicknesses(self) -> None:
        for mm in (None, 250):
            pack = _page(1, 0, mm)
            _view(pack)["tops_mm"].append(3600)
            pack["elements"].append(_element("second", "slab", _SLAB))
            _view(pack)["plates"]["second"] = {"mm": 200, "top_mm": 0}
            self.engine.add_heights([pack, _page(2, 7200)])
            if mm is None:
                assert _rows(pack) == [{"height_mm": 6800, "above": "2"}]
            else:
                assert _rows(pack) == [{"reason": "ambiguous_levels"}]

    def test_missing_slab_only_blocks_the_area_shown_by_the_fragment(self) -> None:
        for texts in ([], ["4"]):
            low = _page(1, 0, column=(350, 150, 355, 155))
            fragment = _page(2, 3600, slab=False)
            del fragment["axes"]["x_pt"]["4"]
            drawing = self.engine.Drawing([], texts)
            self.engine.add_heights([low, fragment, _page(3, 7200)], lambda _, d=drawing: d)
            if texts:
                assert _rows(low) == [{"reason": "above_plate_missing", "above": "2"}]
            else:
                assert _rows(low) == [{"height_mm": 7000, "above": "3"}]

    def test_crossing_walls_are_distinct_and_a_true_repeat_is_deducted_once(self) -> None:
        first = _page(1, 0, column=(110, 150, 130, 152))
        owner = _page(2, 0, column=(120, 140, 122, 160))
        copy = _page(3, 0, column=(120, 140, 122, 160))
        self.engine.add_heights([copy, owner, first, _page(4, 3600)])
        assert "v" not in _view(owner)["repeats"]
        assert _rows(owner) == [{"height_mm": 3400, "above": "4"}]
        assert _view(copy)["repeats"]["v"] == [{"top_mm": 0, "sheet": "2", "area_m2": 0.4}]
        assert _rows(copy) == []

    def test_shorter_wall_owns_only_its_part_of_the_longer_wall(self) -> None:
        first = _page(1, 0, column=(110, 150, 130, 152))
        longer = _page(2, 0, column=(110, 150, 210, 152))
        self.engine.add_heights([first, longer, _page(3, 3600)])
        assert _view(longer)["repeats"]["v"] == [{"top_mm": 0, "sheet": "1", "area_m2": 0.4}]
        assert _rows(longer) == [{"share": 0.8, "height_mm": 3400, "above": "3"}]

    def test_aligned_wall_ends_share_the_overlap_once(self) -> None:
        first = _page(1, 0, column=(110, 150, 210, 152))
        second = _page(2, 0, column=(190, 150, 290, 152))
        self.engine.add_heights([first, second, _page(3, 3600)])
        assert _view(second)["repeats"]["v"] == [{"top_mm": 0, "sheet": "1", "area_m2": 0.4}]
        assert _rows(second) == [{"share": 0.8, "height_mm": 3400, "above": "3"}]

    def test_unowned_masks_do_not_suppress_another_sheet(self) -> None:
        first, second = _page(1, 0), _page(2, 0)
        first["elements"][0]["details"] = {"outside_grid": True}
        first["elements"].append(_element("b", "beam", _COLUMN))
        second["elements"].append(_element("b", "beam", _COLUMN, volume_below_slab_m3=1))
        self.engine.add_heights([first, second, _page(3, 3600)])
        assert _rows(first) == [{"reason": "outside_grid"}]
        assert set(_view(second)["repeats"]) == {"s"}
        assert _rows(second) == [{"height_mm": 3400, "above": "3"}]
