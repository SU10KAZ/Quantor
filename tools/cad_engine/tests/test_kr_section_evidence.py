"""Толщина плиты и отметки разреза: синтетика на настоящих типах контракта."""

from __future__ import annotations

import json
import unittest

from app.contracts.cad_monolith import MonolithPlanPlate, MonolithSectionFile
from kr_section_evidence import assess_plate

TOP = 3000
Box = tuple[float, float, float, float]


def pair(y: float, x: float = 0.1) -> list[Box]:
    return [(x, y, x + 0.1, y + 0.01), (x + 0.6, y, x + 0.7, y + 0.01)]


def section(labels: dict[int, list[Box]]) -> MonolithSectionFile:
    return MonolithSectionFile(page=9, labels=labels)


def labelled(mm: int = 200) -> MonolithPlanPlate:
    return MonolithPlanPlate(
        mm=mm, source="label", labels_mm=[mm], label_pt=[1, 2, 3, 4]
    )


def guess(reason: str = "no_label", mm: int = 200) -> MonolithPlanPlate:
    return MonolithPlanPlate(candidate_mm=mm, reason=reason)


MATCH = section({TOP: pair(0.2), 2800: pair(0.3), 0: pair(0.8)})


class PlateTests(unittest.TestCase):
    def check(
        self,
        plate: MonolithPlanPlate,
        expected: tuple[str, int | None, str],
        cut: MonolithSectionFile | None = MATCH,
    ) -> None:
        r = assess_plate(plate, TOP, cut)
        self.assertEqual((r["status"], r["thickness_mm"], r["reason"]), expected)

    def test_own_source_is_confirmed_without_section(self) -> None:
        self.check(labelled(), ("confirmed", 200, "source_label"), None)
        region = MonolithPlanPlate(
            mm=250, source="region", labels_mm=[250, 400], zones=[1]
        )
        self.check(region, ("confirmed", 250, "source_region"))

    def test_incomplete_source_stays_candidate_even_with_matching_pair(self) -> None:
        cases = {
            "same_fill": MonolithPlanPlate(mm=200, source="same_fill"),
            "source_missing": MonolithPlanPlate(mm=200),
            "edge_unconfirmed": MonolithPlanPlate(mm=200, confirmed=False),
            "zones_unresolved": MonolithPlanPlate(
                mm=200, source="region", unresolved=[1]
            ),
            "covered_opening": MonolithPlanPlate(
                mm=200, source="label", reason="covered_opening"
            ),
            "no_label": guess(),
            "open_edge": guess("open_edge"),
            "zone_labels": MonolithPlanPlate(
                candidate_mm=200,
                reason="zone_labels",
                labels_mm=[300, 400],
                zones=[1, 2],
            ),
        }
        for reason, plate in cases.items():
            with self.subTest(reason):
                self.check(plate, ("candidate", 200, reason))
                found = assess_plate(plate, TOP, MATCH)["evidence"]["section"]
                self.assertTrue(found["supports"])

    def test_no_number_is_blocked(self) -> None:
        self.check(MonolithPlanPlate(), ("blocked", None, "no_evidence"))
        self.check(MonolithPlanPlate(reason="no_label"), ("blocked", None, "no_label"))
        self.check(
            MonolithPlanPlate(confirmed=False), ("blocked", None, "edge_unconfirmed")
        )
        zones = MonolithPlanPlate(reason="zone_labels", labels_mm=[300], zones=[1])
        self.check(zones, ("blocked", None, "zone_labels"))

    def test_disputed_sources_give_no_number(self) -> None:
        cases = [
            ("labels_conflict", guess("labels_conflict")),
            (
                "labels_conflict",
                MonolithPlanPlate(mm=200, source="label", labels_mm=[200, 250]),
            ),
            (
                "labels_conflict",
                MonolithPlanPlate(reason="open_edge", labels_mm=[200, 250]),
            ),
            (
                "label_mismatch",
                MonolithPlanPlate(mm=200, source="region", labels_mm=[250]),
            ),
            ("label_mismatch", MonolithPlanPlate(candidate_mm=200, labels_mm=[250])),
            (
                "candidate_mismatch",
                MonolithPlanPlate(mm=200, source="label", candidate_mm=250),
            ),
        ]
        for reason, plate in cases:
            with self.subTest(reason, plate=plate):
                self.check(plate, ("conflict", None, reason))
                found = assess_plate(plate, TOP, MATCH)["evidence"]["section"]
                self.assertEqual(
                    (found["supports"], found["expected_bottom_mm"]), (False, None)
                )


class SectionTests(unittest.TestCase):
    def code(
        self, labels: dict[int, list[Box]], plate: MonolithPlanPlate | None = None
    ) -> str:
        r = assess_plate(plate or guess(), TOP, section(labels))
        found = r["evidence"]["section"]
        self.assertEqual(found["supports"], found["code"] == "pair_matches")
        return found["code"]

    def test_missing_section_is_explicit(self) -> None:
        for plate in (labelled(), guess(), MonolithPlanPlate()):
            found = assess_plate(plate, TOP, None)["evidence"]["section"]
            self.assertEqual(
                (found["code"], found["supports"], found["page"]),
                ("section_missing", False, None),
            )
            self.assertEqual((found["top_boxes"], found["bottom_boxes"]), ([], []))

    def test_matching_pair_keeps_page_and_marks(self) -> None:
        r = assess_plate(guess(), TOP, MATCH)
        self.assertEqual(r["status"], "candidate")
        self.assertEqual(
            r["evidence"]["section"],
            {
                "code": "pair_matches",
                "supports": True,
                "page": 9,
                "top_mm": TOP,
                "expected_bottom_mm": 2800,
                "top_boxes": [list(b) for b in pair(0.2)],
                "bottom_boxes": [list(b) for b in pair(0.3)],
            },
        )

    def test_difference_of_marks_is_never_a_thickness(self) -> None:
        cut = section({TOP: pair(0.2), 2750: pair(0.3)})
        blocked = assess_plate(MonolithPlanPlate(), TOP, cut)
        self.assertEqual(
            (blocked["status"], blocked["thickness_mm"]), ("blocked", None)
        )
        found = blocked["evidence"]["section"]
        self.assertEqual(
            (found["code"], found["expected_bottom_mm"], found["bottom_boxes"]),
            ("thickness_unknown", None, []),
        )
        # Чужая отметка рядом не спорит с подписью плиты и не заменяет её.
        own = assess_plate(labelled(), TOP, cut)
        self.assertEqual((own["status"], own["thickness_mm"]), ("confirmed", 200))
        self.assertEqual(own["evidence"]["section"]["code"], "bottom_absent")

    def test_unreliable_pairs_do_not_support(self) -> None:
        self.assertEqual(self.code({}), "top_absent")
        self.assertEqual(self.code({2800: pair(0.3)}), "top_absent")
        self.assertEqual(self.code({TOP: pair(0.2)}), "bottom_absent")
        self.assertEqual(self.code({TOP: pair(0.2), 2801: pair(0.3)}), "bottom_absent")
        for upper, lower in (
            (pair(0.2)[:1], pair(0.3)),
            (pair(0.2), pair(0.3)[1:]),
        ):
            self.assertEqual(self.code({TOP: upper, 2800: lower}), "pair_single")
        # Низ напечатан выше верха; другие столбцы; рамки перекрылись по высоте.
        for lower in (pair(0.1), pair(0.3, x=0.25), pair(0.205)):
            self.assertEqual(
                self.code({TOP: pair(0.2), 2800: lower}), "pair_misaligned"
            )
        between = {TOP: pair(0.2), 2900: pair(0.25)[:1], 2800: pair(0.3)}
        self.assertEqual(self.code(between), "pair_interrupted")

    def test_unproved_top_is_not_compared(self) -> None:
        labels = MATCH.labels
        self.assertEqual(self.code(labels, guess("ambiguous_levels")), "top_unproved")
        other = MonolithPlanPlate(mm=200, source="label", top_mm=TOP + 50)
        self.assertEqual(self.code(labels, other), "top_differs")
        same = MonolithPlanPlate(mm=200, source="label", top_mm=TOP)
        self.assertEqual(self.code(labels, same), "pair_matches")

    def test_zero_and_negative_marks(self) -> None:
        cut = section({0: pair(0.2), -200: pair(0.3)})
        plate = MonolithPlanPlate(mm=200, source="label", top_mm=0)
        found = assess_plate(plate, 0, cut)["evidence"]["section"]
        self.assertEqual(
            (found["code"], found["expected_bottom_mm"]), ("pair_matches", -200)
        )

    def test_result_is_serializable_and_detached(self) -> None:
        plate, cut = labelled(), section(dict(MATCH.labels))
        before = plate.model_dump_json(), cut.model_dump_json()
        r = assess_plate(plate, TOP, cut)
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)
        r["evidence"]["plate"]["labels_mm"].append(1)
        (r["evidence"]["plate"]["label_pt"] or []).clear()
        r["evidence"]["section"]["top_boxes"][0].clear()
        self.assertEqual((plate.model_dump_json(), cut.model_dump_json()), before)


if __name__ == "__main__":
    unittest.main()
