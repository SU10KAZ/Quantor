"""Синтетические опорные оси КР в миллиметрах."""

import json
import math
import unittest
from itertools import permutations

from kr_axis_lock import Grid, Result, fingerprint, solve


def grid() -> Grid:
    return {
        "1": [1, 0, 0],
        "2": [1, 0, 4000],
        "А": [0, 1, -800],
        "Б": [0, 1, 1200],
    }


class AxisLockTests(unittest.TestCase):
    def refused(self, result: Result, code: str) -> None:
        self.assertFalse(result["ok"])
        self.assertIs(result["accepted"], False)
        self.assertEqual(result["code"], code)
        self.assertIsNone(result["shift_mm"])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_shift_from_after_to_before_and_exact_names(self) -> None:
        before: Grid = grid() | {"3": [1, 0, 6000]}
        after: Grid = {
            "1": [-2, 0, 250],
            "2": [1, 0, 3875],
            "А": [0, 1, -750],
            "Б": [0, -1, -1250],
            "03": [1, 0, 9000],
        }
        result = solve(before, after)
        self.assertTrue(result["ok"])
        self.assertIs(result["accepted"], False)
        self.assertEqual(result["common"], 4)
        self.assertEqual(result["shift_mm"], [125, -50])
        self.assertEqual(result["max_residual_mm"], 0)
        self.assertEqual(solve(after, before)["shift_mm"], [-125, 50])
        self.assertEqual(solve(grid(), grid())["shift_mm"], [0, 0])
        after["A"] = after.pop("А")  # Латиница и кириллица.
        self.refused(solve(before, after), "insufficient_common")

    def test_skew_grid_and_oblique_extra_mark(self) -> None:
        before: Grid = {
            "1": [3, 4, 50],
            "2": [3, 4, 5050],
            "А": [-1, 0, -100],
            "Б": [-1, 0, 1000],
            "В": [1, -1, 700],
        }
        after: Grid = {
            "1": [-3, -4, -30],
            "2": [6, 8, 10060],
            "А": [1, 0, 80],
            "Б": [-1, 0, 1020],
            "В": [1, -1, 670],
        }
        result = solve(before, after)
        self.assertTrue(result["ok"])
        shift = result["shift_mm"]
        assert shift is not None
        self.assertAlmostEqual(shift[0], 20)
        self.assertAlmostEqual(shift[1], -10)
        residual = result["max_residual_mm"]
        assert residual is not None
        self.assertAlmostEqual(residual, 0)
        self.assertEqual(result, solve(dict(reversed(before.items())), after))
        after["В"][2] += 10
        self.refused(solve(before, after), "residual_exceeded")

    def test_all_permutations_and_signs_preserve_position_hash(self) -> None:
        before = grid()
        digest = fingerprint(before)
        self.assertEqual(len(digest), 64)
        for order in permutations(before):
            changed = {m: [-v for v in before[m]] for m in order}
            changed["1"] = [2, -0.0, 0]
            self.assertEqual(fingerprint(changed), digest)
            self.assertEqual(solve(before, changed), solve(before, before))
        moved = {m: [x, y, d + x * 0.01] for m, (x, y, d) in before.items()}
        self.assertTrue(solve(before, moved)["ok"])
        self.assertNotEqual(fingerprint(moved), digest)
        before["1"], before["2"] = before["2"], before["1"]
        self.assertNotEqual(fingerprint(before), digest)

    def test_inclusive_residual_and_no_outlier_discard(self) -> None:
        after = grid()
        after["2"][2] += 2
        result = solve(grid(), after)
        self.assertEqual(result["shift_mm"], [-1, 0])
        self.assertEqual(result["max_residual_mm"], 1)
        after["2"][2] += 0.001
        result = solve(grid(), after)
        self.refused(result, "residual_exceeded")
        residual = result["max_residual_mm"]
        assert residual is not None
        self.assertAlmostEqual(residual, 1.0005)
        many: Grid = grid() | {str(i): [1, 0, i * 2000] for i in range(3, 30)}
        self.refused(solve(many, many | {"9": [1, 0, 18005]}), "residual_exceeded")

    def test_missing_or_unreliable_support(self) -> None:
        for size in range(4):
            part = dict(list(grid().items())[:size])
            self.refused(solve(grid(), part), "insufficient_common")
        row: Grid = {str(i): [1, 0, i * 1000] for i in range(6)}
        extras: list[Grid] = [
            {},
            {"А": [0, 1, 0]},
            {"А": [0, 1, 0], "Б": [0, 1, 1]},
            {"А": [1, 0.001, 0], "Б": [1, 0.001, 900]},
        ]
        for extra in extras:
            weak = row | extra
            self.refused(solve(weak, weak), "weak_grid")

    def test_different_tilt_or_perpendicular_mark(self) -> None:
        lines: list[list[float]] = [[0, 1, 9000], [1, 0.00001, 9000]]
        for line in lines:
            self.refused(
                solve(grid() | {"3": [1, 0, 9000]}, grid() | {"3": line}),
                "angle_conflict",
            )

    def test_coincident_and_exchanged_marks(self) -> None:
        duplicate: Grid = grid() | {"3": [-1, 0, -4000]}
        self.refused(solve(duplicate, duplicate), "mark_conflict")
        before: Grid = grid() | {"3": [1, 0, 4000.5]}
        after: Grid = before | {"2": [1, 0, 4000.5], "3": [1, 0, 4000]}
        self.refused(solve(before, after), "mark_conflict")

    def test_invalid_input_even_outside_common_marks(self) -> None:
        lines: list[list[float]] = [
            [],
            [1, 0],
            [1, 0, 0, 0],
            [0, 0, 1],
            [True, 0, 1],
            [math.nan, 1, 0],
            [1, math.inf, 0],
            [1, 0, -math.inf],
            [1, 0, 10**500],
            [1, 0, 1e30],
        ]
        for line in lines:
            bad = grid() | {"3": line}
            self.refused(solve(grid(), bad), "invalid_grid")
            self.refused(solve(bad, grid()), "invalid_grid")
            with self.assertRaises(ValueError):
                fingerprint(bad)
        self.refused(solve(grid(), grid() | {" ": [1, 0, 7]}), "invalid_grid")
