"""Синтетические призмы КР в миллиметрах."""

from copy import deepcopy
from unittest import TestCase

from kr_support_trial import Shape, TrialResult, trial
from shapely import MultiPolygon, Polygon, box

PROFILE = box(0, 0, 1000, 200)
LEFT = box(0, 0, 500, 200)
RIGHT = box(500, 0, 1000, 200)
HOLE = box(100, 50, 110, 60)
EDGE = box(1000, 0, 1200, 200)
POINT = box(1000, 200, 1200, 400)


class SupportTrialTest(TestCase):
    def setUp(self) -> None:
        self.rows: list[dict[str, object]] = []
        self.shapes: dict[str, Shape] = {}
        self.add("v", "vertical", -100, 2500)
        self.add("b", "foundation_slab", -400, -100)
        self.add("t", "floor_slab", 3000, 3200)

    def add(
        self, gid: str, kind: str, lo: float, hi: float, shape: Shape = PROFILE
    ) -> None:
        self.rows.append({"gid": gid, "kind": kind, "z0": lo, "z1": hi})
        self.shapes[gid] = shape

    def check_trial(self, target: int = 3000) -> TrialResult:
        return trial(self.rows, self.shapes, "v", target)

    def test_split_support_sorted_and_unchanged(self) -> None:
        self.shapes.update(b=RIGHT, t=LEFT)
        self.add("a", "floor_slab", -300, -100, LEFT)
        self.add("s", "foundation_slab", 3000, 3500, RIGHT)
        self.add("edge", "floor_slab", 3000, 3150, EDGE)
        self.add("point", "foundation_slab", -200, -100, POINT)
        self.add("side", "beam", -50, 3010, EDGE)
        self.add("corner", "vertical", 2600, 3100, POINT)
        before = deepcopy((self.rows, self.shapes))
        result = self.check_trial()
        self.assertEqual(
            result,
            {
                "ok": True,
                "accepted": False,
                "code": "ok",
                "top": ["s", "t"],
                "base": ["a", "b"],
                "blockers": [],
                "lost": [],
                "delta_m3": 0.1,
            },
        )
        self.assertEqual(before, (self.rows, self.shapes))
        self.rows.reverse()
        self.assertEqual(self.check_trial(), result)

    def test_holes_and_overlapping_support_areas(self) -> None:
        self.shapes["b"] = PROFILE.difference(HOLE)
        self.add("extra", "floor_slab", -200, -100, RIGHT)
        self.add("beam", "beam", -200, -100, HOLE)
        self.assertEqual(self.check_trial()["code"], "base_incomplete")
        self.add("plug", "floor_slab", -200, -100, HOLE)
        self.shapes["t"] = PROFILE.difference(HOLE)
        self.add("above", "vertical", 3000, 5000, HOLE)
        result = self.check_trial()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "top_incomplete")
        self.assertEqual(result["top"], ["t"])
        self.assertEqual(result["base"], ["b", "extra", "plug"])

    def test_exact_levels_and_positive_area_required(self) -> None:
        self.shapes["t"] = EDGE
        self.add("high", "floor_slab", 3001, 3300)
        self.add("flush", "beam", 3000, 3100)
        result = self.check_trial()
        self.assertEqual(result["top"], [])
        self.assertEqual(result["code"], "top_incomplete")
        self.rows[1]["z1"] = -101
        self.assertEqual(self.check_trial()["base"], [])

    def test_gap_between_slabs_and_contact_at_inner_ring(self) -> None:
        self.shapes["t"] = LEFT
        self.add("right", "floor_slab", 3000, 3200, box(501, 0, 1000, 200))
        ring = box(-10, -10, 1010, 210).difference(PROFILE)
        self.add("around", "floor_slab", 2000, 2200, ring)
        result = self.check_trial()
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["top"], ["right", "t"])
        self.assertEqual(result["code"], "top_incomplete")

    def test_all_obstacles_including_existing_collision(self) -> None:
        self.add("z", "vertical", -500, -99, LEFT)
        self.add("a", "beam", 2500, 2550, RIGHT)
        self.add("next", "floor_slab", 2700, 2900, HOLE)
        self.add("cross", "beam", 2999, 3100)
        self.add("below", "beam", -500, -100)
        self.add("above", "vertical", 3200, 3500)
        result = self.check_trial()
        self.assertFalse(result["ok"])
        self.assertFalse(result["accepted"])
        self.assertEqual(result["blockers"], ["a", "cross", "next", "z"])
        self.assertEqual(result["top"], ["t"])
        self.assertEqual(result["delta_m3"], 0.1)

    def test_shortening_removes_clash_but_loses_old_contacts(self) -> None:
        self.rows[0]["z1"] = 3200
        self.add("touch", "beam", 3200, 3400, EDGE)
        result = self.check_trial()
        self.assertTrue(result["ok"])
        self.assertEqual(result["delta_m3"], -0.04)
        self.add("upper", "vertical", 3200, 6000, LEFT)
        self.add("beam", "beam", 3200, 3600, RIGHT)
        self.add("slab", "floor_slab", 3200, 3350, HOLE)
        result = self.check_trial()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "lost_contact")
        self.assertEqual(result["lost"], ["beam", "slab", "upper"])
        self.assertEqual(result["blockers"], [])
        self.add("inside", "beam", 10, 20)
        result = self.check_trial()
        self.assertEqual(result["blockers"], ["inside"])
        self.assertEqual(result["lost"], ["beam", "slab", "upper"])

    def test_multipart_profile_and_void(self) -> None:
        island = box(1500, 0, 1600, 100)
        self.shapes["v"] = MultiPolygon([PROFILE.difference(HOLE), island])
        self.add("in_void", "beam", 10, 20, HOLE)
        self.assertFalse(self.check_trial()["ok"])
        self.add("lower", "floor_slab", -200, -100, island)
        self.add("upper", "floor_slab", 3000, 3200, island)
        result = self.check_trial()
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["delta_m3"], (200000 - 100 + 10000) * 500 / 1e9)

    def test_bad_request_and_group(self) -> None:
        for gid, target in [("b", 3000), ("unknown", 3000), ("v", -100), ("v", True)]:
            with self.subTest(gid=gid, target=target), self.assertRaises(ValueError):
                trial(self.rows, self.shapes, gid, target)
        with self.assertRaises(ValueError):
            trial(self.rows + [self.rows[0]], self.shapes, "v", 3000)
        with self.assertRaises(ValueError):
            trial(self.rows, {"v": PROFILE}, "v", 3000)
        for invalid in [Polygon(), Polygon([(0, 0), (1, 1), (0, 1), (1, 0)])]:
            with self.assertRaises(ValueError):
                trial(self.rows, dict(self.shapes, t=invalid), "v", 3000)
        for value in [3000, float("nan"), float("inf"), None, "3200", False]:
            self.rows[2]["z1"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.check_trial()

    def test_group_of_5000(self) -> None:
        for index in range(4997):
            self.add(str(index), "vertical", 0, 3000, EDGE)
        self.assertTrue(self.check_trial()["ok"])

    def test_typed_vertical(self):
        for kind in ("monolith_wall", "monolith_column", "monolith_pylon"):
            self.rows[0]["kind"] = kind
            self.assertTrue(self.check_trial()["ok"])
