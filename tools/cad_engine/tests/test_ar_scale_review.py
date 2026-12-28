"""Повторная проверка масштаба видов АР. Только синтетика; PYTHONPATH как у test_monolith_scale."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import ar_scale_review as ar
import pymupdf

K100 = 25.4 / 72 * 100
LEFT = [0.0, 0.0, 0.5, 1.0]
RIGHT = [0.5, 0.0, 1.0, 1.0]


def _draw(
    page: pymupdf.Page,
    x: float,
    y: float,
    value: int,
    k: float,
    *,
    vertical: bool = False,
    pen: float = 0.84,
) -> None:
    """Размер из точки (x, y): вправо или вверх, засечки 45° на концах, подпись над линией."""
    ux, uy, nx, ny = (0, -1, -1, 0) if vertical else (1, 0, 0, -1)
    length = value / k
    ends = [(x, y), (x + ux * length, y + uy * length)]
    page.draw_line(*ends, width=0.25)
    for a, b in ends:
        for d in (-2.4, 2.4):
            page.draw_line((a, b), (a + (ux + nx) * d, b + (uy + ny) * d), width=pen)
    text = str(value)
    start = (length - pymupdf.get_text_length(text, fontsize=8)) / 2
    point = (x + ux * start + nx * 3, y + uy * start + ny * 3)
    page.insert_text(point, text, fontsize=8, rotate=90 if vertical else 0)


def _view(page: pymupdf.Page, x: float, k: float, *, pen: float = 0.84) -> None:
    """Два горизонтальных пролёта и один вертикальный."""
    unit = round(k / K100)
    _draw(page, x + 60, 100, 4000 * unit, k, pen=pen)
    _draw(page, x + 200, 100, 5000 * unit, k, pen=pen)
    _draw(page, x + 40, 400, 6000 * unit, k, vertical=True, pen=pen)


def _sheet(*bounds: list[float]) -> ar.Sheet:
    return ar.Sheet([ar.View(i, b) for i, b in enumerate(bounds, 1)])


class JudgeTests(unittest.TestCase):
    """Правила решения без PDF: k = 35 мм/pt."""

    X1 = ar.Size((0, 0), (100, 0), 3500)
    X2 = ar.Size((100, 0), (200, 0), 3500)
    Y1 = ar.Size((0, 0), (0, 100), 3500)

    def reason(self, *sizes: ar.Size, **kwargs: list[float]) -> str | None:
        result = ar.judge(sizes, [], **kwargs)
        self.assertEqual(result["confirmed"], result["reason"] is None)
        self.assertEqual("mm_per_pdf_point_fitted" in result, result["confirmed"])
        return result["reason"]

    def test_three_spans_of_two_directions(self) -> None:
        result = ar.judge([self.X1, self.X2, self.Y1], [])
        self.assertTrue(result["confirmed"])
        self.assertAlmostEqual(result["mm_per_pdf_point_fitted"], 35)
        self.assertEqual(sorted(d["spans"] for d in result["directions"]), [1, 2])

    def test_tilted_plan_has_its_own_two_directions(self) -> None:
        tilted = [
            ar.Size((0, 0), (80, 60), 3500),
            ar.Size((80, 60), (160, 120), 3500),
            ar.Size((0, 0), (-60, 80), 3500),
        ]
        self.assertIsNone(self.reason(*tilted))

    def test_missing_evidence_is_named(self) -> None:
        self.assertEqual(self.reason(), "no_span_candidates")
        self.assertEqual(self.reason(self.X1, self.Y1), "insufficient_controls")
        third = ar.Size((200, 0), (300, 0), 3500)
        self.assertEqual(self.reason(self.X1, self.X2, third), "one_direction")

    def test_repeated_span_is_one_proof(self) -> None:
        repeated = ar.Size((0, 50), (100, 50), 3500)
        self.assertEqual(
            self.reason(self.X1, repeated, self.Y1), "insufficient_controls"
        )

    def test_majority_does_not_beat_one_conflict(self) -> None:
        wrong = ar.Size((200, 0), (300, 0), 3600)
        rows = [self.X1, self.X2, self.Y1, wrong]
        result = ar.judge(rows, [])
        self.assertEqual(result["reason"], "scale_conflict")
        self.assertEqual([c["value"] for c in result["conflicts"]], [3600])

    def test_direction_mismatch(self) -> None:
        y = [ar.Size((0, i), (0, i + 100), 7000) for i in (0, 100)]
        self.assertEqual(self.reason(self.X1, self.X2, *y), "direction_mismatch")

    def test_short_dimension_does_not_vote_but_can_refuse(self) -> None:
        short = ar.Size((0, 0), (10.2, 0), 350)  # погрешность концов
        self.assertEqual(self.reason(self.X1, self.Y1, short), "insufficient_controls")
        self.assertIsNone(self.reason(self.X1, self.X2, self.Y1, short))
        wrong = ar.Size((0, 0), (10, 0), 700)
        self.assertEqual(
            self.reason(self.X1, self.X2, self.Y1, wrong), "scale_conflict"
        )

    def test_axes_can_only_refuse(self) -> None:
        self.assertEqual(self.reason(axis_ratios=[35.0]), "no_span_candidates")
        rows = [self.X1, self.X2, self.Y1]
        self.assertIsNone(self.reason(*rows, axis_ratios=[35.0]))
        self.assertEqual(self.reason(*rows, axis_ratios=[36.0]), "axis_conflict")


class PageTests(unittest.TestCase):
    """Векторные размеры настоящей страницы PDF."""

    def setUp(self) -> None:
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=1000, height=500)

    def rows(self, *bounds: list[float]) -> list[dict[str, Any]]:
        return ar.review(self.doc, [1], {1: _sheet(*bounds)})

    def test_each_view_gets_its_own_scale(self) -> None:
        _view(self.page, 0, K100)
        _view(self.page, 500, 2 * K100, pen=0.25)
        left, right = self.rows(LEFT, RIGHT)
        self.assertTrue(left["confirmed"], left)
        self.assertTrue(right["confirmed"], right)
        self.assertAlmostEqual(left["scale_denominator_fitted"], 100, delta=0.2)
        self.assertAlmostEqual(right["scale_denominator_fitted"], 200, delta=0.4)

    def test_neighbour_does_not_supply_the_missing_direction(self) -> None:
        for x in (20, 160, 300):
            _draw(self.page, x, 100, 4000, K100)
        _view(self.page, 500, K100)
        left, right = self.rows(LEFT, RIGHT)
        self.assertEqual(left["reason"], "one_direction")
        self.assertTrue(right["confirmed"], right)

    def test_neighbour_page_does_not_supply_scale(self) -> None:
        _view(self.page, 0, K100)
        self.doc.new_page(width=1000, height=500)
        sheets = {n: _sheet(LEFT) for n in (1, 2)}
        first, second = ar.review(self.doc, [1, 2], sheets)
        self.assertTrue(first["confirmed"], first)
        self.assertEqual(second["reason"], "no_span_candidates")

    def test_printed_scale_only_refuses(self) -> None:
        self.page.insert_text((60, 450), "M 1:200")
        self.assertEqual(self.rows(LEFT)[0]["reason"], "no_span_candidates")
        _view(self.page, 0, K100)
        row = self.rows(LEFT)[0]
        self.assertEqual(row["reason"], "printed_scale_veto")
        self.assertNotIn("mm_per_pdf_point_fitted", row)

    def test_dimensions_shared_by_two_views_prove_nothing(self) -> None:
        _view(self.page, 0, K100)
        for row in self.rows(LEFT, [0.0, 0.0, 0.45, 1.0]):
            self.assertEqual(row["reason"], "shared_dimensions")
            self.assertGreater(row["shared_dimensions"], 0)

    def test_page_without_bounds_gives_only_a_candidate(self) -> None:
        _view(self.page, 0, K100)
        row = self.rows()[0]
        self.assertFalse(row["confirmed"])
        self.assertEqual(row["reason"], "view_bounds_missing")
        self.assertAlmostEqual(row["candidate_mm_per_pt"], K100, delta=0.05)

    def test_bad_input_is_reported(self) -> None:
        self.assertEqual(self.rows([0, 0, 2, 1])[0]["reason"], "invalid_bounds")
        self.assertEqual(ar.review(self.doc, [7], {})[0]["reason"], "page_out_of_range")


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pdf = self.root / "plan.pdf"
        with pymupdf.open() as doc:
            _view(doc.new_page(width=1000, height=500), 0, K100)
            doc.save(self.pdf)

    def run_cli(self, *extra: str) -> str:
        output = io.StringIO()
        common = ["--pdf", str(self.pdf), "--pages", "1"]
        with contextlib.redirect_stdout(output):
            ar.main([*common, "--generators-root", str(self.root), *extra])
        return output.getvalue()

    def test_view_argument_and_new_report_only(self) -> None:
        out = self.root / "report.json"
        args = ["--view", "1", "0", "0", "0.5", "1", "--out", str(out)]
        self.assertIn("подтверждён 1:100", self.run_cli(*args))
        report = out.read_bytes()
        data = json.loads(report)
        self.assertEqual(data["schema"], ar.SCHEMA_NAME)
        self.assertFalse(data["accepted"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(*args)
        self.assertEqual(out.read_bytes(), report)

    def test_regions_file(self) -> None:
        regions = self.root / "regions.json"
        meta = {"plan_regions_norm": [LEFT], "exclude_regions_norm": [RIGHT]}
        regions.write_text(json.dumps({"pages": {"1": meta}}), encoding="utf-8")
        self.assertIn("вид 1: подтверждён", self.run_cli("--regions", str(regions)))

    def test_previous_run_gives_bounds_not_scale(self) -> None:
        folder = self.root / "views" / "p001_v02"
        folder.mkdir(parents=True)
        previous = folder / "scale.json"
        raw = {
            "status": "needs_review",
            "source": "dimension_chains",
            "mm_per_pdf_point_fitted": 2 * K100,
            "source_context_crop_pdf_display_pt": [0, 0, 500, 500],
        }
        previous.write_text(json.dumps(raw), encoding="utf-8")
        before = previous.read_bytes()
        out = self.root / "report.json"
        self.run_cli("--run", str(self.root), "--out", str(out))
        row = json.loads(out.read_bytes())["views"][0]
        self.assertEqual(row["view"], 2)
        self.assertTrue(row["confirmed"], row)
        self.assertAlmostEqual(row["mm_per_pdf_point_fitted"], K100, delta=0.05)
        self.assertAlmostEqual(row["existing_deviation"], 1, delta=0.01)
        self.assertEqual(previous.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
