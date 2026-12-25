"""Рамки соседних видов: узкая полоса делится, широкое перекрытие остаётся отказом."""

import pytest
from monolith_view_masks import split_overlaps

LEFT = (0.0, 0.0, 520.0, 900.0)
RIGHT = (500.0, 0.0, 1000.0, 900.0)
GRIDS = [[50.0, 50.0, 450.0, 850.0], [560.0, 50.0, 950.0, 850.0]]


def test_narrow_strip_is_split_in_half() -> None:
    assert split_overlaps([LEFT, RIGHT], GRIDS) == [
        (0.0, 0.0, 510.0, 900.0),
        (510.0, 0.0, 1000.0, 900.0),
    ]
    assert split_overlaps([RIGHT, LEFT], GRIDS[::-1])[0] == (510.0, 0.0, 1000.0, 900.0)


def test_views_apart_are_untouched() -> None:
    windows = [LEFT, (520.0, 0.0, 1000.0, 900.0)]
    assert split_overlaps(windows, GRIDS) == windows


@pytest.mark.parametrize(
    ("windows", "grids"),
    [
        ([LEFT, (400.0, 0.0, 1000.0, 900.0)], GRIDS),
        ([LEFT, (100.0, 100.0, 300.0, 300.0)], GRIDS),
        ([LEFT, RIGHT], [[50.0, 50.0, 515.0, 850.0], GRIDS[1]]),
        ([LEFT, RIGHT], [GRIDS[0], []]),
    ],
)
def test_wide_overlap_or_axis_in_the_strip_is_refused(
    windows: list[tuple[float, float, float, float]], grids: list[list[float]]
) -> None:
    with pytest.raises(ValueError, match="overlapping_views"):
        split_overlaps(windows, grids)
