"""Адресация на повёрнутых планах, исключение неоднозначных марок."""

import pytest
from kr_trace_proof import nearest_axes, plan_hints


def grid(rotation=0):
    return {"x_pt": {"А": 1, "Б": 11}, "y_pt": {"1": 10}, "rotation_deg": rotation}


def word(x, y, text, block=0):
    return (x - 1, y - 1, x + 1, y + 1, text, block, 0, 0)


def test_rotated_axes_and_tie():
    assert nearest_axes((10, 6), grid(90)) == {"x": ["А", "Б"], "y": ["1"]}
    with pytest.raises(ValueError):
        nearest_axes((10, 6), grid(45))


def test_split_label_and_legend_are_only_hints():
    words = [
        word(1, 1, "КП"),
        word(9, 1, "40/40"),
        word(1, 100, "КП", 1),
        word(9, 100, "40/40", 1),
        word(40, 100, "Колонна", 2),
        word(80, 100, "наклонная", 2),
    ]
    hints = plan_hints({"а": (5, 6), "б": (5, 100)}, grid(), words, radius_pt=10)
    assert hints["а"]["mark"] == "КП 40/40"
    assert hints["а"]["legend"] == ["наклонная"]
    assert hints["а"]["distance_pt"] == 5
    assert not hints["а"]["accepted"]
    assert "mark" not in hints["б"]


def test_rotated_legend():
    words = [
        word(1, 1, "КП40"),
        word(80, 100, "КП40", 1),
        word(80, 80, "Колонна", 2),
        word(80, 50, "прямоугольная", 2),
    ]
    hints = plan_hints({"а": (1, 2)}, grid(90), words, radius_pt=10)
    assert hints["а"]["legend"] == ["прямоугольная"]


def test_shared_label_and_competing_labels():
    words = [word(5, 5, "КП40")]
    hints = plan_hints({"а": (4, 5), "б": (6, 5)}, grid(), words, radius_pt=10)
    assert all("mark" not in r for r in hints.values())
    words.append(word(3, 5, "КП50", 1))
    hints = plan_hints({"а": (4, 5)}, grid(), words, radius_pt=10)
    assert "mark" not in hints["а"]


def test_limits():
    with pytest.raises(ValueError):
        plan_hints({}, grid(), [], radius_pt=float("nan"))
    hints = plan_hints({"a": (1, 1)}, grid(), [word(3, 5, "КП40")], radius_pt=2)
    assert "mark" not in hints["a"]
