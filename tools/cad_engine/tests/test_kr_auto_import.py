"""Контракт пробного импорта из PDF."""

import unittest
from copy import deepcopy

import pymupdf
from kr_auto_import import compatible, index, inspect_retry
from kr_grid_windows import tighten
from kr_plan_gutters import detect, headings


class TestCandidate(unittest.TestCase):
    def setUp(self):
        self.base = {
            "source": {"pages": [1], "pdf_sha256": "test"},
            "generator_version": "v",
            "params": {},
            "pages": [{"page": 1, "elements": [], "status": "no_plan"}],
        }

    def test_equal(self):
        self.assertEqual(inspect_retry(self.base, deepcopy(self.base)), {})

    def test_digest(self):
        bad = deepcopy(self.base)
        bad["source"]["pdf_sha256"] = "other"
        with self.assertRaises(ValueError):
            compatible(self.base, bad)

    def test_params(self):
        with self.assertRaises(ValueError):
            compatible(self.base, {**self.base, "params": {"sha256": "other"}})

    def test_duplicates(self):
        with self.assertRaises(ValueError):
            index({**self.base, "pages": self.base["pages"] * 2})

    def test_missing(self):
        with self.assertRaises(ValueError):
            index({**self.base, "pages": []})

    def test_inset(self):
        box = [0.1, 0.4, 0.98, 0.99]
        a = tighten(box, [], [(0.8, 0.69, 0.07)])
        self.assertEqual(a[:3], box[:3])
        self.assertLess(a[3], 0.69)
        self.assertEqual(box[-1], 0.99)

    def test_right(self):
        a = tighten([0.1, 0.1, 0.97, 0.99], [], [(0.89, 0.1, 0.05)])
        self.assertLess(a[2], 0.89)
        self.assertEqual(a[-1], 0.99)

    def test_text(self):
        with pymupdf.open() as doc:
            p = doc.new_page(width=1100, height=800)
            p.insert_font(fontname="Synthetic", fontbuffer=pymupdf.Font("helv").buffer)
            for x in (100, 630):
                p.insert_text(
                    (x, 65), "Пристрой. Схема расположения", fontname="Synthetic"
                )
                p.draw_rect((x, 100, x + 300, 580))
            p.insert_text((50, 640), "Лист 2. Схема расположения", fontname="Synthetic")
            self.assertEqual(len(headings(p)), 2)
            a, b = detect(p)
            self.assertLessEqual(a[2], b[0])

    def test_no_title(self):
        with pymupdf.open() as doc:
            self.assertFalse(detect(doc.new_page()))

    def test_select_whole_page(self):
        from kr_auto_import import select

        retry = deepcopy(self.base)
        retry["pages"][0]["status"] = "ok"
        old, refused = select(self.base, retry, {1: {"ok": False}})
        self.assertEqual(refused, {1})
        self.assertEqual(old, self.base)
        new, refused = select(self.base, retry, {1: {"ok": True}})
        self.assertFalse(refused)
        self.assertEqual(new, retry)
        new["pages"][0]["status"] = "error"
        self.assertEqual(retry["pages"][0]["status"], "ok")

    def test_foundation_side_legend(self):
        from kr_side_windows import detect as side

        with pymupdf.open() as doc:
            p = doc.new_page(width=1100, height=800)
            p.insert_font(fontname="Synthetic", fontbuffer=pymupdf.Font("helv").buffer)
            p.insert_text(
                (340, 65), "Схема расположения фундаментной плиты", fontname="Synthetic"
            )
            self.assertFalse(side(p))
            p.insert_text((972, 445), "Компоновочная схема", fontname="Synthetic")
            (box,) = side(p)
            self.assertLess(box[2], 0.9)
            self.assertGreater(box[3], 0.95)
