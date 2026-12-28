from math import inf, nan
from typing import cast

import pytest
from kr_section_axis import fit

MARKS: dict[str, float] = {"В": 50, "А": 10, "Б": 30}
ROW: dict[str, float] = {"А": 100, "Б": 500, "В": 900}


def test_single_candidate_with_partial_overlap() -> None:
    result = fit(
        {**MARKS, "Г": 60},
        {"план/ось Y": {**ROW, "Д": 1400}, "другой": {"А": 0, "Б": 1}},
    )
    assert result == {
        "ok": True,
        "code": "axis_candidate",
        "accepted": False,
        "matches": [
            {
                "grid": "план/ось Y",
                "scale": 20.0,
                "offset": -100.0,
                "residual_pt": 0.0,
                "labels": ["А", "Б", "В"],
            }
        ],
    }


def test_reverse_and_max_residual_at_limit() -> None:
    # Отклонения от прямой 1200 − 20x равны −10, +20 и −10 мм.
    row: dict[str, float] = {"А": 990, "Б": 620, "В": 190}
    result = fit(MARKS, {"r": row})
    assert result["ok"] and not result["accepted"]
    (match,) = result["matches"]
    assert match["scale"] == -20.0
    assert match["offset"] == 1200.0
    assert match["residual_pt"] == 1.0
    row["Б"] += 1
    assert not fit(MARKS, {"r": row})["matches"]


def test_ambiguity_is_stable_even_with_different_support() -> None:
    grids = {"z": ROW, "a": {**ROW, "Г": 1300}}
    marks = {**MARKS, "Г": 70}
    result = fit(marks, grids)
    assert not result["ok"] and not result["accepted"]
    assert result["code"] == "ambiguous"
    assert [m["grid"] for m in result["matches"]] == ["a", "z"]
    assert fit(dict(reversed(marks.items())), dict(reversed(grids.items()))) == result


@pytest.mark.parametrize(
    ("marks", "row"),
    [
        ({}, ROW),
        (MARKS, {"А": 10, "Б": 20, "Г": 30}),
        ({**MARKS, "Г": 70}, {**ROW, "Г": 1600}),
        ({**MARKS, "Г": 10}, ROW),
        (MARKS, {**ROW, "Б": 100}),
        (MARKS, dict.fromkeys(MARKS, 1)),
        ({"a": 0, "b": 0.2, "c": 10}, {"a": 2, "b": 0, "c": 100}),
    ],
)
def test_no_consistent_row(marks: dict[str, float], row: dict[str, float]) -> None:
    assert fit(marks, {"r": row}) == {
        "ok": False,
        "code": "no_match",
        "accepted": False,
        "matches": [],
    }


@pytest.mark.parametrize(
    ("marks", "grids"),
    [
        (None, {}),
        (MARKS, []),
        (MARKS, {"r": []}),
        ({" ": 2}, {}),
        ({"А": 1, " А ": 2}, {}),
        (MARKS, {"": ROW}),
        (MARKS, {"r": ROW, "r ": ROW}),
        (MARKS, {1: ROW}),
        (MARKS, {"r": ROW, "s": {None: 1}}),
        ({"А": True}, {}),
        ({"А": nan}, {}),
        ({"А": 10**400}, {}),
        (MARKS, {"r": ROW, "s": {"Д": inf}}),
        (MARKS, {"r": {"Д": "10"}}),
    ],
)
def test_invalid_input(marks: object, grids: object) -> None:
    with pytest.raises(ValueError):
        fit(cast(dict[str, float], marks), cast(dict[str, dict[str, float]], grids))
