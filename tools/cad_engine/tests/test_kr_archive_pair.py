"""Синтетические виды при повторном чтении одного тома КР."""

import unittest
from copy import deepcopy
from itertools import permutations

from kr_archive_pair import View, pair

LEFT = [0.04, 0.1, 0.46, 0.9]
RIGHT = [0.54, 0.1, 0.96, 0.9]


def view(
    box: list[float] | None = None,
    x: float = 0,
    y: float = 0,
    title: str = "",
) -> View:
    return View(
        grid={
            "1": [1, 0, x],
            "2": [1, 0, x + 4000],
            "А": [0, 1, y],
            "Б": [0, 1, y + 3000],
        },
        bounds=box,
        title=title,
    )


class ArchivePairTests(unittest.TestCase):
    def test_only_same_sheet_and_shift_to_archive(self) -> None:
        before = {"12": view(x=600, y=-100), "123.1": view(), "2": view()}
        after = {"12.4": view(x=800, y=-150), "1": view(), "12.x": view()}
        self.assertEqual(
            pair(before, after),
            {
                "mapping": {"12.4": "12"},
                "shifts": {"12.4": [-200, 50]},
                "rejected": {"1": "no_sheet", "12.x": "invalid_key"},
                "unmatched_before": ["123.1", "2"],
                "accepted": False,
            },
        )
        self.assertEqual(pair(after, before)["shifts"], {"12": [200, -50]})
        self.assertEqual(pair(before, {})["unmatched_before"], sorted(before))
        self.assertEqual(pair({}, {"7": view()})["rejected"], {"7": "no_sheet"})

    def test_renumbered_frames_despite_zero_shift_to_wrong_view(self) -> None:
        before = {"7.1": view(LEFT), "7.2": view(RIGHT, 500, 900)}
        after = {
            "7.1": view([0.55, 0.09, 0.97, 0.89]),
            "7.2": view([0.03, 0.11, 0.47, 0.91], 500, 900),
        }
        original = deepcopy((before, after))
        for old in permutations(before.items()):
            for new in permutations(after.items()):
                result = pair(dict(old), dict(new))
                self.assertEqual(result["mapping"], {"7.1": "7.2", "7.2": "7.1"})
                self.assertEqual(
                    result["shifts"], {"7.1": [500, 900], "7.2": [-500, -900]}
                )
                self.assertEqual(result["rejected"], {})
                self.assertEqual(result["unmatched_before"], [])
                self.assertIs(result["accepted"], False)
        self.assertEqual((before, after), original)

    def test_no_tie_break_by_title_suffix_shift_or_elimination(self) -> None:
        for box in (None, LEFT):
            before = {"3.1": view(box, title="План"), "3.2": view(None, 800)}
            after = {"3.1": view(box, title="План")}
            self.assertEqual(pair(before, after)["rejected"], {"3.1": "ambiguous"})
            self.assertEqual(pair(after, before)["mapping"], {})
        before = {"3.1": view(RIGHT), "3.2": view()}
        self.assertEqual(pair(before, {"3.3": view(LEFT)})["mapping"], {})

    def test_duplicates_on_either_side_do_not_consume_a_match(self) -> None:
        for box in (None, LEFT):
            one = {"6.1": view(box), "8": view()}
            duplicates = {"6.1": view(box), "6.2": view(box), "8": view()}
            for before, after in ((one, duplicates), (duplicates, one)):
                result = pair(before, after)
                self.assertEqual(result["mapping"], {"8": "8"})
                self.assertEqual(result["shifts"], {"8": [0, 0]})
                self.assertEqual(
                    result["unmatched_before"], sorted(before.keys() - {"8"})
                )
                self.assertEqual(result["rejected"].keys(), after.keys() - {"8"})

    def test_no_cascade_from_an_unambiguous_row(self) -> None:
        # Один вид совместим с обеими сетками, другой только с первой.
        first, second, both = view(), view(), view()
        second["grid"]["3"] = [1, 0, 7000]
        first["grid"]["3"] = [1, 0, 6000]
        before = {"4.1": first, "4.2": second}
        after = {"4.3": first, "4.4": both}
        result = pair(before, after)
        self.assertEqual(result["mapping"], {})
        self.assertEqual(result["rejected"], {"4.3": "not_mutual", "4.4": "ambiguous"})
        self.assertEqual(pair(before, {"4.3": first})["mapping"], {"4.3": "4.1"})

    def test_same_place_cannot_override_axis_failure_or_use_neighbor(self) -> None:
        broken = view(LEFT)
        broken["grid"]["2"][2] += 40
        for other in (None, RIGHT):
            old = {"9.1": broken, "9.2": view(other)}
            new = {"9.2": view(LEFT)}
            result = pair(old, new)
            self.assertEqual(result["rejected"], {"9.2": "residual_exceeded"})
            self.assertEqual(result["shifts"], {})
            self.assertEqual(pair(new, old)["mapping"], {})
        weak = view(LEFT)
        del weak["grid"]["Б"]
        self.assertEqual(
            pair({"9": view(LEFT)}, {"9": weak})["rejected"],
            {"9": "insufficient_common"},
        )

    def test_titles_veto_even_if_positions_are_unique(self) -> None:
        before = {
            "5.1": view(LEFT, title="План  А"),
            "5.2": view(RIGHT, title="План Б"),
        }
        after = {
            "5.1": view(LEFT, title=" план а "),
            "5.2": view(RIGHT, title="План А"),
        }
        result = pair(before, after)
        self.assertEqual(result["mapping"], {"5.1": "5.1"})
        self.assertEqual(result["rejected"], {"5.2": "title_conflict"})
        self.assertEqual(result["unmatched_before"], ["5.2"])

    def test_distant_weak_and_invalid_bounds(self) -> None:
        old = {"4": view(LEFT)}
        for box in (RIGHT, [0.2, 0.1, 0.65, 0.9]):
            self.assertEqual(
                pair(old, {"4": view(box)})["rejected"], {"4": "bounds_conflict"}
            )
        invalid: list[list[float]] = [
            [],
            [0, 0, 1, 0],
            [0, 0, 2, 1],
            [0, 0, float("nan"), 1],
        ]
        for box in invalid:
            self.assertEqual(
                pair({"4": view()}, {"4": view(box)})["rejected"],
                {"4": "invalid_bounds"},
            )

    def test_nested_and_near_duplicate_competitors_remain_ambiguous(self) -> None:
        for box in ([0.1, 0.2, 0.15, 0.25], [0.08, 0.1, 0.48, 0.9]):
            before = {"1.1": view(LEFT), "1.2": view(box)}
            self.assertEqual(
                pair(before, {"1": view(LEFT)})["rejected"], {"1": "ambiguous"}
            )
