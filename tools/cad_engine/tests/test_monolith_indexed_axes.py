"""Индексированные оси принимаем только с независимым подтверждением обоих направлений."""

from dataclasses import replace
from typing import Any

import pytest
from monolith_axis_series import Series
from monolith_indexed_axes import _grid, recover


def _series(family: str, angle: float) -> Series:
    return Series(
        family,
        "₂",
        angle,
        {f"{family}{n}₂": x for n, x in enumerate([20.0, 120.0, 220.0], 1)},
        [(20.0, 120.0, 3500), (120.0, 220.0, 3500)],
    )


def test_straight_indexed_axes_keep_original_marks_and_positions() -> None:
    x, y = _series("А", 0), _series("Б", 90)
    tracks = {False: [20.1, 120.0, 220.0], True: [20.0, 120.2, 220.0]}
    assert _grid([y, x], tracks, 0.25, []) == {
        "x_pt": x.positions,
        "y_pt": y.positions,
        "rotation_deg": 0,
    }


@pytest.mark.parametrize(
    "case",
    ["third", "same", "inclined", "short", "unmatched", "crossed", "mixed", "dimension", "printed"],
)
def test_indexed_axes_refuse_ambiguous_grid(case: str) -> None:
    x, y = _series("А", 0), _series("Б", 90)
    tracks = {False: [20.0, 120.0, 220.0], True: [20.0, 120.0, 220.0]}
    printed: list[int] = []
    rest = []
    if case == "third":
        rest.append(_series("В", 0))
    elif case == "same":
        y = replace(y, angle=0)
    elif case == "inclined":
        y = replace(y, angle=89)
    elif case == "short":
        y = replace(y, controls=y.controls[:1])
    elif case == "unmatched":
        tracks[True].pop()
    elif case == "crossed":
        y = replace(y, positions=x.positions)
    elif case == "mixed":
        y = replace(y, suffix="₁")
    elif case == "dimension":
        y = replace(y, controls=[(20, 120, 3300), (120, 220, 3500)])
    elif case == "printed":
        printed = [200]
    assert _grid([x, y, *rest], tracks, 0.25, printed) is None


@pytest.mark.parametrize("view", [{"axes": {"x_pt": {}}}, {"marker_warnings": ["conflict"]}])
def test_existing_grid_and_conflicts_are_untouched(view: dict[str, Any]) -> None:
    row = {"diagnostics": {"region_candidates": [view]}, "sheet": {"kind": None}}
    assert not recover(None, None, row)  # type: ignore[arg-type]
