"""Жёсткое совмещение синтетических сеток с точным сравнением марок."""

import json

import pytest
from kr_grid_fit import Grid, GridResult, fit


def grid() -> Grid:
    return {
        "x": {"1": -500, "2": 0, "3": 4000, "4": 6000},
        "y": {"А": 100, "Б": 2100, "В": 7200},
    }


def refused(result: GridResult, code: str) -> None:
    assert not result["ok"] and result["code"] == code
    assert result["angle"] is None and result["shift"] is None
    assert result["residual_mm"] is None
    assert json.loads(json.dumps(result, allow_nan=False)) == result


@pytest.mark.parametrize(
    ("angle", "target"),
    [
        (
            0,
            {
                "x": {"1": 500, "2": 1000, "3": 5000, "4": 7000},
                "y": {"А": -100, "Б": 1900, "В": 7000},
            },
        ),
        (
            90,
            {
                "x": {"А": 900, "Б": -1100, "В": -6200},
                "y": {"1": -700, "2": -200, "3": 3800, "4": 5800},
            },
        ),
        (
            180,
            {
                "x": {"1": 1500, "2": 1000, "3": -3000, "4": -5000},
                "y": {"А": -300, "Б": -2300, "В": -7400},
            },
        ),
        (
            270,
            {
                "x": {"А": 1100, "Б": 3100, "В": 8200},
                "y": {"1": 300, "2": -200, "3": -4200, "4": -6200},
            },
        ),
    ],
)
def test_rotation_then_translation(angle: int, target: Grid) -> None:
    source = grid()
    result = fit(source, target)
    assert result["ok"] and result["code"] == "grid_candidate"
    assert result["angle"] == angle and result["shift"] == [1000, -200]
    assert result["common"] == ([3, 4] if angle in (90, 270) else [4, 3])
    assert result["residual_mm"] == 0
    assert result["evidence"]["x"] == sorted(target["x"])
    assert result["evidence"]["y"] == sorted(target["y"])
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    reordered = {k: dict(reversed(v.items())) for k, v in target.items()}
    assert fit(source, reordered) == result
    assert source == grid()


def test_all_offsets_and_inclusive_maximum() -> None:
    target = grid()
    target["x"]["4"] += 20
    target["y"]["Б"] -= 9
    result = fit(grid(), target)
    assert result["ok"] and result["shift"] == [10, -4.5]
    assert result["residual_mm"] == 10
    target["x"]["4"] += 0.001
    refused(fit(grid(), target), "residual_exceeded")


def test_conflicting_extra_common_mark_even_on_other_axis() -> None:
    target = grid()
    target["y"]["4"] = target["x"].pop("4")
    refused(fit(grid(), target), "axis_conflict")


@pytest.mark.parametrize("replacement", ["A", "а", "А/1", "А "])
def test_exact_marks_only(replacement: str) -> None:
    target = grid()
    target["y"][replacement] = target["y"].pop("А")
    result = fit(grid(), target)
    refused(result, "insufficient_common")
    assert result["common"] == [4, 2]


def test_unshared_marks_are_not_constraints() -> None:
    target = grid()
    target["x"].pop("4")
    target["x"]["04"] = -36000
    result = fit(grid(), target)
    assert result["ok"] and result["common"] == [3, 3]
    assert result["evidence"]["x"] == ["1", "2", "3"]


@pytest.mark.parametrize("factor", [-1, 2])
def test_no_reflection_or_rescaling(factor: int) -> None:
    target = grid()
    target["x"] = {k: factor * v for k, v in target["x"].items()}
    refused(fit(grid(), target), "residual_exceeded")


def test_no_guess_between_two_rotations_within_tolerance() -> None:
    small: Grid = {"x": {"1": 0, "2": 3, "3": 8}, "y": {"А": 0, "Б": 5, "В": 10}}
    result = fit(small, small)
    refused(result, "ambiguous_rotation")
    assert [t["residual_mm"] for t in result["evidence"]["trials"]] == [0, 10]


def test_close_marks_cannot_trade_places() -> None:
    source, target = grid(), grid()
    source["x"]["1"] = -2
    target["x"]["1"] = 2
    refused(fit(source, target), "order_conflict")


def test_collapsed_axis_and_reused_name() -> None:
    bad = grid()
    bad["y"]["Б"] = bad["y"]["А"]
    refused(fit(bad, grid()), "degenerate_grid")
    bad = grid()
    bad["x"]["Б"] = 9000
    refused(fit(grid(), bad), "ambiguous_mark")


@pytest.mark.parametrize("value", [float("inf"), float("nan"), True, 10**500])
def test_invalid_coordinate_not_ignored(value: float) -> None:
    bad = grid()
    bad["y"]["Г"] = value
    refused(fit(grid(), bad), "invalid_grid")
