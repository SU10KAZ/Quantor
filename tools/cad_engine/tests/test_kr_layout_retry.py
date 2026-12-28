"""Проверка резервных границ, отказов и сверки на синтетических примерах."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from kr_auto_import import retain_levelled_views
from kr_empty_plan import assess_empty
from kr_import_check import recovered
from kr_layout_retry import detect, expand
from test_kr_empty_plan import _pages


class LayoutTest(TestCase):
    def test_expand(self):
        boxes = [[0.01, 0.001, 0.21, 0.45], [0.01, 0.46, 0.3, 0.999]]
        a, b = expand(boxes)
        self.assertEqual(a[0], 0)
        self.assertGreater(b[3], boxes[1][3])
        self.assertLessEqual(b[3], 1)
        self.assertLessEqual(a[3], b[1])
        self.assertGreater(a[2], boxes[0][2])

    def test_full_sheet(self):
        with (
            patch(
                "kr_layout_retry.headings",
                return_value=[(0.46, 0.06, "План в осях А-Б")],
            ),
            patch("kr_layout_retry.evidence", return_value=([], [(0.96, 0.5, 0.05)])),
        ):
            self.assertEqual(detect(None), [[0.0, 0.0, 1.0, 1.0]])

    def test_no_inset(self):
        with (
            patch(
                "kr_layout_retry.headings",
                return_value=[(0.46, 0.06, "План в осях А-Б")],
            ),
            patch("kr_layout_retry.evidence", return_value=([], [])),
        ):
            self.assertFalse(detect(None))

    def test_stacked(self):
        titles = [(0.2, 0.07, "Вид 1"), (0.2, 0.54, "Вид 2")]
        boxes = [[0.05, 0.05, 0.35, 0.47], [0.05, 0.52, 0.35, 0.94]]
        with (
            patch("kr_layout_retry.headings", return_value=titles),
            patch("kr_layout_retry.evidence", return_value=([], [])),
            patch("kr_layout_retry.windows", return_value=boxes),
        ):
            self.assertEqual(detect(None), expand(boxes))
            boxes[0][-1] = 0.62
            self.assertFalse(detect(None))


class RepeatTest(TestCase):
    def setUp(self):
        self.old, self.new = _pages()
        self.old["diagnostics"]["faces_level1"] = {"total": 5, "accepted": 0}
        self.old["diagnostics"]["faces_level2"] = {"total": 15, "accepted": 4}
        for plate in self.new["diagnostics"]["plan_views"]["views"][1][
            "plates"
        ].values():
            plate.update(
                source="region",
                labels_mm=[plate["mm"]],
                top_mm=0,
                label_pt=[2, 2, 10, 10],
            )
        self.other = deepcopy(self.new)
        self.other["diagnostics"]["region_candidates"][1]["bounds_norm"] = [
            0.5,
            0.01,
            1,
            1,
        ]

    def decision(self):
        return assess_empty(self.old, self.new, repeat=self.other)

    def test_duplicate_window(self):
        self.assertFalse(assess_empty(self.old, self.new, repeat=self.new)["ok"])

    def test_same_slabs(self):
        d = self.decision()
        self.assertTrue(d["ok"], d)
        self.assertFalse(d["evidence"]["accepted"])
        retain_levelled_views({"pages": [self.new]}, {self.new["page"]: d})
        self.assertEqual(len(self.new["diagnostics"]["plan_views"]["views"]), 1)
        self.assertEqual(len(d["evidence"]["unlevelled_views"]), 1)

    def test_edited(self):
        self.old["diagnostics"]["faces_level2"]["accepted"] = True
        self.assertFalse(self.decision()["ok"])

    def test_different_height(self):
        self.other["diagnostics"]["plan_views"]["views"][1]["plates"]["s"]["mm"] = 280
        self.assertFalse(self.decision()["ok"])

    def test_different_outline(self):
        self.other["elements"][1]["polygons_pt"][0][0][1][0] -= 1
        self.assertFalse(self.decision()["ok"])

    def test_reject_absent(self):
        with self.assertRaises(ValueError):
            recovered([], {3: self.decision()})

    def test_reject_extra(self):
        with self.assertRaises(ValueError):
            recovered(
                [{"view": "3.2", "tag": "3.2:other:1", "kind": "floor_slab"}],
                {3: self.decision()},
            )

    def test_slab_heights(self):
        from kr_import_check import verify_heights

        row = {"gid": "id", "view": "3.2", "z0": -180, "z1": 0}
        item = {"gid": "id", "element": "s"}
        doc = {"pages": [self.new]}
        verify_heights([row], doc, [item])
        row["z0"] = -181
        with self.assertRaises(ValueError):
            verify_heights([row], doc, [item])
