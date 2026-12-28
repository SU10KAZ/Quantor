"""Синтетический лист КР с самопересечением до разделения рамок."""

import json
import unittest
from copy import deepcopy

from kr_empty_plan import assess_empty
from kr_retry_guard import assess


def _rect(x: int, y: int, u: int, v: int) -> list[list[int]]:
    return [[x, y], [u, y], [u, v], [x, v], [x, y]]


def _mask(name: str, kind: str, roi: int, *rings: list[list[int]]) -> dict:
    return {
        "id": name,
        "class": kind,
        "details": {"roi": roi},
        "polygons_pt": [list(rings)],
    }


def _scale() -> dict:
    return {
        "status": "confirmed",
        "source": "axis_grid",
        "engine_status": "dimension_checks_passed",
        "mm_per_pt": 25.0,
    }


def _pages() -> tuple[dict, dict]:
    diag = {"rotation": 0, "page_size_pt": [240, 120]}
    ambiguous = {"reason": "ambiguous_levels"}
    old = {
        "roi": None,
        "main": None,
        "plates": {},
        "tops_mm": [],
        "uprights": {k: [dict(ambiguous)] for k in ("wall", "p", "c")},
        **ambiguous,
    }
    before = {
        "page": 3,
        "status": "ok",
        "scale": _scale(),
        "elements": [
            _mask("wall", "wall", 1, [[1, 1], [8, 8], [1, 8], [8, 1], [1, 1]]),
            _mask("p", "pillar", 1, _rect(30, 20, 34, 24)),
            _mask("c", "core_candidate", 1, _rect(42, 20, 48, 32)),
            _mask("r", "review", 1, _rect(51, 20, 55, 24)),
        ],
        "diagnostics": {
            **diag,
            "plan_views": {
                "views": [old],
                "without_masks": ["Схема расположения горизонтальных конструкций"],
            },
        },
    }
    hole = _rect(140, 30, 148, 40)
    first = {"roi": 1, "main": None, "plates": {}, "tops_mm": [], **ambiguous}
    second = {
        "roi": 2,
        "main": "s",
        "plates": {
            "s": {"source": "label", "mm": 180, "top_mm": 0},
            "t": {"source": "region", "mm": 220},
        },
        "source": "title",
        "tops_mm": [0],
    }
    after = {
        "page": 3,
        "status": "ok",
        "elements": [
            _mask("v", "column", 1, _rect(20, 10, 24, 14)),
            _mask("s", "slab", 2, _rect(130, 20, 193, 94), hole),
            _mask("h", "slab_hole", 2, hole),
            _mask("b", "beam", 2, _rect(150, 52, 180, 55)),
            _mask("t", "slab", 2, _rect(200, 25, 232, 90)),
        ],
        "diagnostics": {
            **deepcopy(diag),
            "view_scales": {"1": _scale(), "2": _scale()},
            "region_candidates": [
                {"roi": 1, "bounds_norm": [0, 0, 0.5, 1]},
                {"roi": 2, "bounds_norm": [0.5, 0, 1, 1]},
            ],
            "plan_views": {"views": [first, second]},
        },
    }
    return before, after


class TestEmptyPlan(unittest.TestCase):
    def setUp(self) -> None:
        self.before, self.after = _pages()
        self.old = self.before["diagnostics"]["plan_views"]["views"][0]
        self.diag = self.after["diagnostics"]
        self.new = self.diag["plan_views"]["views"][1]

    def _refused(self, code: str | None = None) -> None:
        result = assess_empty(self.before, self.after)
        self.assertIs(result["ok"], False, result)
        self.assertIs(result["evidence"]["accepted"], False)
        if code:
            self.assertEqual(result["code"], code)
        json.dumps(result, allow_nan=False)

    def test_recovery_is_only_a_trial(self) -> None:
        pages = deepcopy((self.before, self.after))
        first = assess(self.before, self.after)
        self.assertEqual(first["code"], "bad_geometry")
        self.assertEqual(first["evidence"]["side"], "before")
        result = assess_empty(self.before, self.after)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["evidence"]["proven_slabs"], ["s", "t"])
        self.assertEqual(result["evidence"]["new_views"], ["1", "2"])
        self.assertIs(result["evidence"]["accepted"], False)
        self.assertEqual((self.before, self.after), pages)
        json.dumps(result, allow_nan=False)

    def test_other_guard_decisions(self) -> None:
        self.before["elements"][0]["polygons_pt"] = [[_rect(1, 1, 8, 8)]]
        self._refused("mask_lost")
        self.after["elements"][0]["polygons_pt"] = []
        self._refused("bad_geometry")
        self.after["page"] += 1
        self._refused("different_page")

    def test_ordinary_success_is_out_of_scope(self) -> None:
        self.before["status"] = "no_plan"
        self.assertTrue(assess(self.before, self.after)["ok"])
        self._refused("not_empty_plan")

    def test_truncated_mask_or_inner_ring(self) -> None:
        self.before["elements"][1]["polygons_pt"][0].append(_rect(31, 21, 32, 22))
        self._refused()
        self.before["elements"][1]["polygons_pt"][0].pop()
        self.before["elements"][0]["polygons_pt"] = []
        self._refused()

    def test_later_elements_must_be_checked(self) -> None:
        for kind in ("foundation", "slab", "slab_hole", "beam", "zone", "unknown"):
            with self.subTest(kind=kind):
                self.before["elements"][-1]["class"] = kind
                self._refused()
        self.before["elements"][-1] = None
        self._refused()

    def test_existing_plan_or_incomplete_proof(self) -> None:
        for changes in (
            {"main": "x"},
            {"roi": 1},
            {"tops_mm": [0]},
            {"plates": {"x": {}}},
            {"reason": "no_title"},
            {"uprights": {}},
            {"repeats": {"p": []}},
        ):
            with self.subTest(changes=changes):
                self.before["diagnostics"]["plan_views"]["views"] = [self.old | changes]
                self._refused()
        self.before["diagnostics"]["plan_views"]["views"] = [self.old, self.old]
        self._refused()
        self.before["diagnostics"]["plan_views"] = {"views": [self.old]}
        self._refused()

    def test_no_known_or_candidate_height(self) -> None:
        for key in ("height_mm", "candidate_mm", "above"):
            with self.subTest(key=key):
                self.old["uprights"]["p"] = [{"reason": "ambiguous_levels", key: 3200}]
                self._refused()

    def test_manual_or_protected_data_on_either_side(self) -> None:
        for page in (self.before, self.after):
            for row, key, value in (
                (page["diagnostics"], "protected_source", {}),
                (page["diagnostics"], "protected_scale_rejection", "conflict"),
                (page["elements"][-1], "edited", True),
                (page["elements"][-1]["details"], "origin", "manual"),
                (page, "protected_masks", ["p"]),
            ):
                with self.subTest(key=key):
                    row[key] = value
                    self._refused()
                    del row[key]

    def test_independent_guard_checks(self) -> None:
        self.diag["view_scales"]["2"]["source"] = "printed"
        self._refused("scale_ambiguous")
        self.diag["view_scales"]["2"] = _scale()
        self.after["elements"][1]["polygons_pt"][0].pop()
        self._refused("opening_conflict")
        self.after["elements"][1]["polygons_pt"] = []
        self._refused("bad_geometry")

    def test_real_views_and_matching_masks_required(self) -> None:
        for changes in (
            {"roi": 1},
            {"main": "v"},
            {"plates": {}},
            {"source": "manual"},
            {"tops_mm": []},
            {"tops_mm": [False]},
            {"tops_mm": [0, 0]},
            {"reason": "ambiguous_levels"},
            {"plates": {"other": {"mm": 180}}},
        ):
            with self.subTest(changes=changes):
                self.diag["plan_views"]["views"][1] = self.new | changes
                self._refused()
        self.diag["plan_views"]["views"] = [self.new]
        self._refused()

    def test_slab_evidence(self) -> None:
        plates = self.new["plates"]
        original = plates["t"]
        for changes in (
            {"source": "manual"},
            {"confirmed": False},
            {"mm": True},
            {"mm": 0},
            {"mm": None},
            {"top_mm": "0"},
            {"reason": "no_evidence"},
            {"candidate_mm": 180},
            {"unresolved": [1]},
        ):
            with self.subTest(changes=changes):
                plates["t"] = original | changes
                self._refused()
