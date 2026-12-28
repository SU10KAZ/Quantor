"""Синтетические призмы КР в миллиметрах."""

from __future__ import annotations

import unittest
from dataclasses import replace
from itertools import pairwise

from kr_gap_spatial import SpatialIndex
from kr_ifc_audit_contacts import Prism
from shapely import MultiPolygon, Polygon, box

SQUARE = box(0, 0, 100, 100)
BASE = Prism(42, "volume", False, 0, 3000, SQUARE, True)


def body(index: int, bottom: int, top: int) -> Prism:
    return replace(BASE, index=index, bottom=bottom, top=top)


class SpatialIndexTests(unittest.TestCase):
    def test_boundary_is_per_frame_and_precedes_no_projection(self) -> None:
        other = replace(body(7, -100, 3100), frame="building")
        isolated = SpatialIndex([other, BASE])
        for side in ("bottom", "top"):
            self.assertEqual(isolated.explain(42, side)["code"], "boundary")

        distant = replace(body(8, -200, 4000), polygon=box(101, 0, 200, 100))
        same_height = body(9, 0, 3000)
        group = SpatialIndex([BASE, distant, other, same_height])
        for side in ("bottom", "top"):
            result = group.explain(42, side)
            self.assertEqual(result["code"], "no_projection")
            self.assertIsNone(result["gap_mm"])
            self.assertEqual(result["neighbors"], [])
            self.assertEqual(result["coverage"], 0)

    def test_contact_then_embedded_then_gap_in_both_directions(self) -> None:
        for side, contact, crossing, farther in (
            ("bottom", body(8, -200, 0), body(3, -50, 100), body(9, -400, -1)),
            ("top", body(8, 3000, 3200), body(3, 2900, 3050), body(9, 3001, 3400)),
        ):
            with self.subTest(side=side):
                items = [BASE, farther, crossing, replace(contact, slab=True)]
                for count, code, gap, neighbor in (
                    (4, "contact", None, 8),
                    (3, "embedded", None, 3),
                    (2, "clearance", 1, 9),
                ):
                    result = SpatialIndex(items[:count]).explain(42, side)
                    self.assertEqual(result["code"], code)
                    self.assertEqual(result["gap_mm"], gap)
                    self.assertEqual(result["neighbors"], [neighbor])
                    self.assertEqual(result["coverage"], 1)

    def test_all_nearest_neighbors_union_and_input_order(self) -> None:
        a = replace(body(90, -500, -250), polygon=box(0, 0, 50, 100))
        b = replace(body(7, -800, -250), polygon=box(25, 0, 75, 100), slab=True)
        items = [a, BASE, body(11, -600, -251), b]
        for order in (items, items[::-1]):
            self.assertEqual(
                SpatialIndex(order).explain(42, "bottom"),
                {
                    "code": "clearance",
                    "gap_mm": 250,
                    "neighbors": [7, 90],
                    "coverage": 0.75,
                },
            )

    def test_holes_touch_and_multipolygon(self) -> None:
        ring = Polygon(box(-50, -50, 150, 150).exterior, [SQUARE.exterior])
        hole = replace(body(5, 3000, 3100), polygon=ring)
        edge = replace(body(6, 2900, 3200), polygon=box(100, 0, 200, 100))
        corner = replace(body(8, 3010, 3200), polygon=box(100, 100, 200, 200))
        items = [BASE, hole, edge, corner]
        result = SpatialIndex(items).explain(42, "top")
        self.assertEqual(result["code"], "no_projection")

        parts = MultiPolygon([box(-5, 0, 10, 100), box(90, 0, 110, 100)])
        items.append(replace(body(21, 3100, 3300), polygon=parts))
        result = SpatialIndex(items).explain(42, "top")
        self.assertEqual(result["gap_mm"], 100)
        self.assertEqual(result["neighbors"], [21])
        self.assertAlmostEqual(result["coverage"], 0.2)

    def test_hole_in_checked_face_is_excluded_from_coverage(self) -> None:
        ring = Polygon(SQUARE.exterior, [box(25, 25, 75, 75).exterior])
        inside = replace(body(5, -200, 0), polygon=box(30, 30, 70, 70))
        strip = replace(body(6, -300, -100), polygon=box(0, 0, 25, 100))
        group = SpatialIndex([replace(BASE, polygon=ring), inside, strip])
        result = group.explain(42, "bottom")
        self.assertEqual(result["neighbors"], [6])
        self.assertAlmostEqual(result["coverage"], 1 / 3)

    def test_unusable_profile_cannot_confirm_or_hide_proven_contact(self) -> None:
        bad = replace(body(5, 3000, 3200), usable=False)
        items = [BASE, bad, body(7, 3300, 3600)]
        group = SpatialIndex(items)
        for index, side in ((42, "top"), (5, "bottom")):
            self.assertEqual(
                group.explain(index, side),
                {"code": "unknown", "gap_mm": None, "neighbors": [], "coverage": 0},
            )
        items.append(replace(body(8, 3000, 3100), polygon=box(0, 0, 1, 100)))
        result = SpatialIndex(items).explain(42, "top")
        self.assertEqual(result["code"], "contact")
        self.assertEqual(result["neighbors"], [8])
        self.assertAlmostEqual(result["coverage"], 0.01)

    def test_only_nearer_uncertainty_blocks_clearance(self) -> None:
        bad = replace(body(5, -300, -200), usable=False)
        far = body(6, -400, -350)
        near = body(7, -150, -100)
        result = SpatialIndex([BASE, bad, far]).explain(42, "bottom")
        self.assertEqual(result["code"], "unknown")
        self.assertIsNone(result["gap_mm"])
        result = SpatialIndex([BASE, bad, far, near]).explain(42, "bottom")
        self.assertEqual(result["gap_mm"], 100)
        self.assertEqual(result["neighbors"], [7])

    def test_repeated_storey_gaps_remain_gaps(self) -> None:
        items = [body(i * 7, z, z + 3000) for i, z in enumerate(range(0, 60000, 6000))]
        group = SpatialIndex(items)
        for low, high in pairwise(items):
            for p, side, q in ((low, "top", high), (high, "bottom", low)):
                result = group.explain(p.index, side)
                self.assertEqual(result["code"], "clearance")
                self.assertEqual(result["gap_mm"], 3000)
                self.assertEqual(result["neighbors"], [q.index])

    def test_invalid_requests(self) -> None:
        with self.assertRaises(ValueError):
            SpatialIndex([BASE, BASE])
        with self.assertRaises(ValueError):
            SpatialIndex([BASE]).explain(42, "left")
        with self.assertRaises(KeyError):
            SpatialIndex([BASE]).explain(0, "top")
