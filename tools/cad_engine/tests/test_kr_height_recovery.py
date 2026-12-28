"""Синтетические сечения и отметки КР, в мм."""

from __future__ import annotations

import unittest
from dataclasses import replace

from kr_height_recovery import Assessment, HeightIndex
from kr_ifc_audit_contacts import Prism
from shapely import MultiPolygon, Polygon, box

SQUARE = box(0, 0, 100, 100)
SLAB = Prism(42, "volume", True, 2800, 3000, SQUARE, True)
NEXT = replace(SLAB, index=7, bottom=5800, top=6000)


class HeightIndexTests(unittest.TestCase):
    def assess(
        self,
        items: list[Prism],
        targets: set[int],
        polygon: Polygon | MultiPolygon = SQUARE,
        bottom: int = 0,
        candidate: int | None = None,
    ) -> Assessment:
        def check(rows: list[Prism]) -> Assessment:
            return HeightIndex(rows).assess(
                "volume",
                bottom,
                polygon,
                target_indices=targets,
                candidate_mm=candidate,
            )

        result = check(items)
        self.assertEqual(result, check(items[::-1]))
        if result["status"] != "supported":
            self.assertIsNone(result["height_mm"])
        return result

    def test_union_at_one_bottom_and_exact_candidate(self) -> None:
        left = replace(SLAB, polygon=box(0, 0, 50, 100))
        right = replace(SLAB, index=5, top=3100, polygon=box(50, 0, 100, 100))
        self.assertEqual(
            self.assess([left, right], {5, 42}, bottom=-200, candidate=3000),
            {
                "status": "supported",
                "height_mm": 3000,
                "reason": "full_coverage",
                "neighbors": [5, 42],
                "coverage": 1.0,
            },
        )
        overlap = replace(right, polygon=box(25, 0, 75, 100))
        result = self.assess([left, overlap], {5, 42})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["coverage"], 0.75)

    def test_nearest_actual_projection_for_each_storey(self) -> None:
        outside = MultiPolygon([box(-2, 0, -1, 100), box(101, 0, 102, 100)])
        near = replace(SLAB, index=1, bottom=100, top=300, polygon=outside)
        edge = replace(near, index=2, polygon=box(100, 0, 110, 100))
        corner = replace(near, index=3, slab=False, polygon=box(100, 100, 110, 110))
        other = replace(near, index=4, frame="building", polygon=SQUARE)
        items = [NEXT, near, SLAB, edge, corner, other]
        for bottom, neighbor in ((0, 42), (3000, 7)):
            result = self.assess(items, {1, 7, 42}, bottom=bottom)
            self.assertEqual(result["height_mm"], 2800)
            self.assertEqual(result["neighbors"], [neighbor])
        for candidate in (0, 2799, 2801, 5800):
            result = self.assess(items, {7, 42}, candidate=candidate)
            self.assertEqual(result["status"], "conflict")
            self.assertEqual(result["reason"], "candidate_mismatch")
            self.assertEqual(result["neighbors"], [42])

    def test_partial_nearer_slab_cannot_be_skipped_or_combined_across_z(self) -> None:
        left = replace(SLAB, polygon=box(0, 0, 50, 100))
        right = replace(SLAB, index=9, bottom=2801, polygon=box(50, 0, 100, 100))
        result = self.assess([NEXT, left, right], {7, 9, 42}, candidate=5800)
        self.assertEqual(result["reason"], "partial_coverage")
        self.assertEqual(result["neighbors"], [42])
        self.assertEqual(result["coverage"], 0.5)

    def test_holes_in_both_profiles_and_disconnected_parts(self) -> None:
        hole = box(25, 25, 75, 75)
        ring = Polygon(SQUARE.exterior, [hole.exterior])
        plate = replace(SLAB, polygon=ring)
        self.assertEqual(self.assess([plate], {42}, hole)["reason"], "no_projection")
        self.assertEqual(self.assess([plate], {42})["coverage"], 0.75)
        inside = replace(SLAB, index=6, slab=False, bottom=0, polygon=hole)
        parts = MultiPolygon([box(0, 0, 25, 100), box(75, 0, 100, 100)])
        for shape in (ring, parts):
            result = self.assess([inside, plate], {42}, shape)
            self.assertEqual(result["status"], "supported")
            self.assertEqual(result["neighbors"], [42])
        tiny = box(20, 20, 20.0000001, 20.0000001)
        plate = replace(SLAB, polygon=Polygon(SQUARE.exterior, [tiny.exterior]))
        self.assertEqual(self.assess([plate], {42})["status"], "blocked")

    def test_obstacles_and_duplicate_vertical(self) -> None:
        strip = box(99, 0, 101, 100)
        for slab, low, high, reason in (
            (False, 0, 2800, "existing_vertical"),
            (False, -200, 1, "existing_vertical"),
            (False, 2799, 3000, "existing_vertical"),
            (True, -200, 1, "inside_slab"),
            (True, 0, 1, "inside_slab"),
            (True, 1000, 1200, "foreign_slab"),
            (True, 2800, 3000, "foreign_slab"),
        ):
            shape = SQUARE if (low, high) == (0, 2800) else strip
            obstacle = Prism(2, "volume", slab, low, high, shape, True)
            with self.subTest(obstacle=obstacle):
                result = self.assess([SLAB, obstacle], {42})
                self.assertEqual(result["status"], "conflict")
                self.assertEqual(result["reason"], reason)
                self.assertIn(2, result["neighbors"])

    def test_unreliable_envelope_blocks_only_up_to_nearest_contact(self) -> None:
        ring = Polygon(box(-10, -10, 110, 110).exterior, [SQUARE.exterior])
        bad = replace(SLAB, index=3, polygon=ring, usable=False)
        for z in (500, 2800):
            result = self.assess([SLAB, replace(bad, bottom=z)], {42})
            self.assertEqual(result["reason"], "unknown_profile")
            self.assertIn(3, result["neighbors"])
        self.assertEqual(self.assess([bad], {3})["status"], "blocked")
        upper = replace(NEXT, usable=False)
        self.assertEqual(self.assess([SLAB, upper], {7, 42})["height_mm"], 2800)

    def test_empty_invalid_and_foreign_targets(self) -> None:
        self.assertEqual(self.assess([], set())["reason"], "no_targets")
        other = replace(SLAB, index=8, frame="building")
        wall = replace(SLAB, index=6, slab=False)
        for targets in (set(), {1}, {8}, {6}, {42, 8}):
            result = self.assess([SLAB, wall, other], targets)
            self.assertEqual(result["status"], "blocked")
        bow = Polygon([(0, 0), (100, 100), (100, 0), (0, 100)])
        for shape in (Polygon(), bow):
            self.assertEqual(self.assess([SLAB], {42}, shape)["status"], "blocked")
            bad = replace(SLAB, polygon=shape)
            self.assertEqual(self.assess([bad], {42})["status"], "blocked")
        with self.assertRaises(ValueError):
            HeightIndex([SLAB, SLAB])
