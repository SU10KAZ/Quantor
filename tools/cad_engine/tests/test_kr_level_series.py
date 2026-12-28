"""Синтетические ряды отметок АР и КР с одним общим смещением."""

import json

import pytest
from kr_level_series import series

STEPPED = [0, 4200, 7200, 10200]


def pages(*values: int) -> dict[str, int]:
    return {f"p{i}": z for i, z in enumerate(values, 1)}


def assert_refused(result: dict, code: str, marks: dict[str, int]) -> None:
    assert result["code"] == code
    assert result["offset_mm"] is None and result["pairs"] == []
    assert result["rejected"] == sorted(marks)
    assert result["accepted"] is False and result["linked"] is False


def test_candidate_with_outlier_and_negative_levels() -> None:
    levels = [-3350, -50, 4150, 7450, 10750]
    marks = pages(-3300, 0, 4200, 7500, 10800, 1234)
    result = series(marks, levels)
    assert result == {
        "code": "series_candidate",
        "offset_mm": 50,
        "pairs": [
            {"page": "p1", "ar_mm": -3300, "kr_mm": -3350},
            {"page": "p2", "ar_mm": 0, "kr_mm": -50},
            {"page": "p3", "ar_mm": 4200, "kr_mm": 4150},
            {"page": "p4", "ar_mm": 7500, "kr_mm": 7450},
            {"page": "p5", "ar_mm": 10800, "kr_mm": 10750},
        ],
        "rejected": ["p6"],
        "accepted": False,
        "linked": False,
    }
    assert json.loads(json.dumps(result)) == result
    assert result == series(dict(reversed(marks.items())), levels[::-1])


def test_all_negative_with_negative_offset() -> None:
    levels = [-9000, -5400, -1800, -100]
    result = series(pages(*(z - 40 for z in levels)), levels)
    assert result["code"] == "series_candidate" and result["offset_mm"] == -40
    assert [p["kr_mm"] for p in result["pairs"]] == levels


def test_regular_series_is_ambiguous() -> None:
    levels = list(range(0, 15000, 3000))
    marks = pages(*(z + 70 for z in levels))
    result = series(marks, levels)
    assert_refused(result, "ambiguous_offset", marks)
    assert result["runner_up"] == {
        "best_score": 5,
        "best_offset_mm": 70,
        "second_score": 4,
        "second_offset_mm": -2930,
    }
    assert result == series(dict(reversed(marks.items())), levels[::-1])


def test_part_of_regular_series_ties() -> None:
    marks = pages(3000, 6000, 9000)
    result = series(marks, list(range(0, 15000, 3000)))
    assert_refused(result, "ambiguous_offset", marks)
    assert result["runner_up"]["best_score"] == result["runner_up"]["second_score"] == 3


def test_step_change_resolves_shift_until_level_is_lost() -> None:
    levels = [*STEPPED, 13200]
    marks = pages(*(z + 100 for z in levels))
    result = series(marks, levels)
    assert result["offset_mm"] == 100 and len(result["pairs"]) == 5
    levels.remove(4200)
    result = series(marks, levels)
    assert_refused(result, "ambiguous_offset", marks)
    assert result["runner_up"]["best_score"] == 4
    assert result["runner_up"]["second_score"] == 3


def test_strict_majority_of_distinct_marks() -> None:
    levels = [0, 3000, 7000]
    marks = pages(*levels, 100000, 200017)
    assert series(marks, levels)["code"] == "series_candidate"
    marks["p6"] = 300051
    result = series(marks, levels)
    assert_refused(result, "no_majority", marks)
    assert result["runner_up"]["best_offset_mm"] == 0
    # Повтор выброса — та же одна отметка, большинство он не отнимает.
    marks = pages(*levels, *[100000] * 5)
    assert series(marks, levels)["code"] == "series_candidate"


def test_duplicates_add_no_weight() -> None:
    marks = pages(0, 0, 0, 3000)
    result = series(marks, [0, 3000, 7000])
    assert_refused(result, "insufficient_support", marks)
    assert result["runner_up"]["best_score"] == 2
    assert result["runner_up"]["second_score"] == 1


def test_duplicate_pages_are_not_paired() -> None:
    result = series(pages(*STEPPED, 7200), STEPPED)
    assert result["code"] == "series_candidate" and result["offset_mm"] == 0
    assert [p["page"] for p in result["pairs"]] == ["p1", "p2", "p4"]
    assert result["rejected"] == ["p3", "p5"]


def test_near_match_is_not_a_match() -> None:
    marks = pages(0, 4201, 7203, 10206)
    assert_refused(series(marks, STEPPED), "insufficient_support", marks)


@pytest.mark.parametrize(("marks", "levels"), [({}, STEPPED), (pages(0), []), ({}, [])])
def test_empty_input(marks: dict[str, int], levels: list[int]) -> None:
    assert_refused(series(marks, levels), "insufficient_support", marks)


@pytest.mark.parametrize(
    "marks",
    [
        None,
        [0, 4200],
        {"p1": True},
        {"p1": 0.0},
        {"p1": "0"},
        {"p1": None},
        {"p1": 2**53},
        {1: 0},
        {" ": 0},
    ],
)
def test_invalid_marks(marks: object) -> None:
    result = series(marks, STEPPED)
    assert result["code"] == "invalid_marks"
    assert result["offset_mm"] is None and result["pairs"] == []
    assert result["runner_up"]["best_offset_mm"] is None


@pytest.mark.parametrize(
    "levels",
    [None, (0, 4200), [0, False], [0, 4200.0], [0, "4200"], [[0]], [0, 0], [-(2**53)]],
)
def test_invalid_levels(levels: object) -> None:
    marks = pages(*STEPPED)
    assert_refused(series(marks, levels), "invalid_levels", marks)
