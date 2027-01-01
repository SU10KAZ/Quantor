"""Автоприём края плиты без PDF и зависимостей CAD в процессе API."""

import sys
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch


class _Polygon:
    area = 100.0
    is_valid = True

    def __init__(self, *rings: object) -> None:
        self.rings = rings


class TestEdgeReview(TestCase):
    def setUp(self) -> None:
        engine = Path(__file__).resolve().parents[3] / "tools" / "cad_engine"
        self.enterContext(patch.object(sys, "path", [str(engine), *sys.path]))
        self.shape = _Polygon()
        self.sheet = SimpleNamespace(
            volume="", page=1, place=(), disputed=(("e1", self.shape),), plates=()
        )
        outer = [(0, 0), (12, 0), (12, 12), (0, 12)]
        self.inner = [(2, 2), (10, 2), (10, 10), (2, 10)]
        self.edge = {
            "id": "e1",
            "class": "review",
            "details": {"reason": "slab_unconfirmed"},
            "polygons_pt": [[outer, self.inner]],
        }
        self.page = {
            "scale": {"status": "confirmed", "mm_per_pt": 35},
            "diagnostics": {"window_pt": [0, 0, 100, 100]},
            "elements": [self.edge],
            "totals": {},
            "approved": False,
            "sheet_accepted": False,
        }
        self.result = SimpleNamespace(confirmed=True, failed=[])
        self.support = Mock()
        self.support.check.return_value = self.result
        self.support.as_details.side_effect = lambda result, place: vars(result).copy()
        places = Mock(DISPUTED="slab_unconfirmed", SUPPORTED="supported_edge")
        places.to_page.return_value = self.shape
        cad = Mock()
        cad.line_plans.is_line_plan.return_value = True
        slab = Mock(id="s1", geom=self.shape, details={})
        slab.cls = "slab"
        slab.out.return_value = {
            "id": "s1",
            "class": "slab",
            "area_pt2": self.shape.area,
            "details": slab.details,
        }
        cad.line_plans._plate.return_value = [slab]
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "cad_monolith": cad,
                    "cad_monolith.context": Mock(),
                    "monolith_edge_support": self.support,
                    "monolith_sheet_places": places,
                    "shapely": Mock(),
                    "shapely.geometry": SimpleNamespace(Polygon=_Polygon),
                    "shapely.errors": SimpleNamespace(ShapelyError=ValueError),
                },
            )
        )
        self.review = import_module("monolith_edge_review").review

    def test_confirmed_edge_builds_slab_without_human_approval(self) -> None:
        (row,) = self.review([None], None, {1: self.page}, sheets=[self.sheet])
        assert row["accepted"]
        assert self.page["totals"] == {"slab": {"n": 1, "area_pt2": 100}}
        elements = self.page["elements"]
        assert isinstance(elements, list)
        (slab,) = elements
        assert slab["class"] == "slab"
        assert slab["details"]["perimeter"] == "supported_edge"
        proof = slab["details"]["edge_support"]
        assert proof["auto_parsed"] and proof["source"] == "e1" and proof["confirmed"]
        assert not self.page["sheet_accepted"] and not self.page["approved"]

    def _assert_kept(self, reason: str) -> None:
        (row,) = self.review([None], None, {1: self.page}, sheets=[self.sheet])
        assert not row["accepted"] and row["failed"] == [reason]
        assert self.page["elements"] == [self.edge] and not self.page["totals"]

    def test_missing_evidence_or_conflict_stays_in_review(self) -> None:
        for reason in ("no_ink", "edge_not_proven", "second_line_outside", "ambiguous"):
            with self.subTest(reason=reason):
                self.result.confirmed, self.result.failed = False, [reason]
                self._assert_kept(reason)

    def test_conflict_vetoes_even_a_confirmed_contour(self) -> None:
        self.page["diagnostics"] = {"line_warning": "slab_holes_conflict"}
        self._assert_kept("slab_holes_conflict")

    def test_invalid_geometry_stays_in_review(self) -> None:
        self.shape.is_valid = False
        self._assert_kept("invalid_geometry")

    def test_band_without_inner_ring_stays_in_review(self) -> None:
        self.inner.clear()
        self._assert_kept("not_an_edge")

    def test_confirmed_guess_does_not_create_a_slab(self) -> None:
        self.sheet.disputed = ()
        self.page["elements"] = []
        self.support.propose.return_value = [("плита:2", self.shape, self.result)]
        (row,) = self.review([None], None, {1: self.page}, sheets=[self.sheet])
        assert row["confirmed"] and not row["accepted"]
        assert not self.page["elements"] and not self.page["totals"]

    def test_scale_requires_confirmation_by_default(self) -> None:
        self.page["scale"] = {"mm_per_pt": 35}
        self._assert_kept("scale_unconfirmed")

    def test_strict_mode_only_records_support(self) -> None:
        (row,) = self.review([None], None, {1: self.page}, sheets=[self.sheet], accepted=False)
        assert row["confirmed"] and not row["accepted"]
        assert self.page["elements"] == [self.edge] and not self.page["totals"]
        assert self.edge["details"] == {
            "reason": "slab_unconfirmed",
            "edge_support": {"confirmed": True, "failed": []},
        }
