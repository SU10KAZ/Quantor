"""Синтетические колонки отметок, 40 мм высоты на 1 pt листа."""

import json
from typing import Any

import pytest
from kr_section_stacks import stacks

LEVELS = (-3000, 0, 3000, 6000)
Labels = dict[int, list[list[float]]]


def box(z: int, x: float = 100.0, dy: float = 0.0) -> list[float]:
    y = 600.0 - z / 40 + dy
    return [x, y, x + 30, y + 8]


def columns(*xs: float, levels: tuple[int, ...] = LEVELS) -> Labels:
    return {z: [box(z, x) for x in xs] for z in levels}


def test_unique_column_with_small_offsets_and_noise() -> None:
    labels = columns(100)
    labels[6000] = [box(6000, 104, 1)]
    labels[3000].append(box(3000, 400))
    labels[7500] = [box(7500, dy=60)]
    result = stacks(labels, 0, 3000)
    assert result["ok"] and result["code"] == "stack_candidate"
    assert result["accepted"] is False
    (match,) = result["matches"]
    assert match["scale"] == pytest.approx(40)
    assert match["levels"] == list(LEVELS)
    assert match["boxes"] == [box(-3000), box(0), box(3000), box(6000, 104, 1)]
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_middle_column_between_bare_duplicates_is_found() -> None:
    labels = columns(200)
    for z in (0, 3000):
        labels[z] = [box(z, x) for x in (100, 200, 300)]
    result = stacks(labels, 0, 3000)
    assert result["ok"]
    assert [b[0] for b in result["matches"][0]["boxes"]] == [200] * 4


def test_all_alternatives_are_returned_in_stable_order() -> None:
    labels = columns(300, 100, 200)
    result = stacks(labels, 0, 3000)
    assert not result["ok"] and result["code"] == "ambiguous_stacks"
    assert [m["boxes"][0][0] for m in result["matches"]] == [100, 200, 300]
    mirrored = {z: row[::-1] for z, row in reversed(labels.items())}
    assert stacks(mirrored, 0, 3000) == result


def test_sections_one_above_another_are_two_alternatives() -> None:
    labels = {z: [box(z), box(z, dy=400)] for z in LEVELS}
    result = stacks(labels, 0, 3000)
    assert result["code"] == "ambiguous_stacks"
    assert [m["boxes"][1] for m in result["matches"]] == [box(0), box(0, dy=400)]


def test_double_print_is_one_label() -> None:
    labels = columns(100)
    for z in LEVELS:
        labels[z].append(box(z, 100.5, 0.3))
    result = stacks(labels, 0, 3000)
    assert result["ok"] and len(result["matches"]) == 1


@pytest.mark.parametrize("levels", [(0, 3000), (0, 3000, 6000)])
def test_missing_levels_are_not_filled(levels: tuple[int, ...]) -> None:
    result = stacks(columns(100, levels=levels), 0, 3000)
    assert result["code"] == "insufficient_support" and not result["matches"]


def test_swapped_labels_give_no_support() -> None:
    labels = columns(100)
    labels[6000] = [box(9000)]
    labels[9000] = [box(6000)]
    assert stacks(labels, 0, 3000)["code"] == "insufficient_support"


def broken(kind: str, x: float) -> Labels:
    labels = columns(x, levels=(*LEVELS, 12000))
    if kind == "repeat":
        labels[12000].append(box(12000, x, 5))
    else:
        labels[6000] = [box(6000, x, 5)]
    return labels


@pytest.mark.parametrize("kind", ["repeat", "step"])
def test_conflicting_column_is_excluded(kind: str) -> None:
    labels = broken(kind, 100)
    result = stacks(labels, -3000, 0)
    assert result["code"] == "conflicting_stacks"
    assert not result["ok"] and not result["matches"]
    for z in LEVELS:
        labels[z].append(box(z, 300))
    result = stacks(labels, -3000, 0)
    assert result["ok"]
    assert [m["boxes"][0][0] for m in result["matches"]] == [300]


def test_conflict_sharing_labels_keeps_ambiguity() -> None:
    labels = columns(100, levels=(0, 1500, 3000, 6000, 9000))
    assert stacks(labels, 0, 9000)["ok"]
    labels[9000].append(box(9000, dy=6))
    result = stacks(labels, 0, 9000)
    assert not result["ok"] and result["code"] == "ambiguous_stacks"
    assert len(result["matches"]) == 1


def test_missing_and_misaligned_pair() -> None:
    labels = columns(100)
    assert stacks(labels, 0, 2999)["code"] == "missing_pair"
    assert stacks({**labels, 0: []}, 0, 3000)["code"] == "missing_pair"
    labels[3000] = [box(3000, 113)]
    assert stacks(labels, 0, 3000)["code"] == "misaligned_pair"
    labels[3000] = [box(3000, dy=200)]
    assert stacks(labels, 0, 3000)["code"] == "misaligned_pair"


def test_input_is_not_changed() -> None:
    labels = columns(300, 100)
    before = json.dumps(labels)
    stacks(labels, 0, 3000)["matches"][0]["boxes"][0][0] = -1
    assert json.dumps(labels) == before


@pytest.mark.parametrize(
    ("labels", "bottom", "top"),
    [
        (columns(100), 3000, 0),
        (columns(100), 0, 0),
        (columns(100), True, 3000),
        (columns(100), 0.0, 3000),
        ([], 0, 3000),
        ({"0": [box(0)]}, 0, 3000),
        ({0: None}, 0, 3000),
        ({0: [[1, 2, 3]]}, 0, 3000),
        ({0: [[1, 2, 3, "4"]]}, 0, 3000),
        ({0: [[1, 2, 3, float("nan")]]}, 0, 3000),
        ({0: [[1, 2, 3, float("inf")]]}, 0, 3000),
        ({0: [[1, 2, 3, 10**400]]}, 0, 3000),
        ({0: [[3, 2, 1, 4]]}, 0, 3000),
        ({0: [[1, 2, 3, 2]]}, 0, 3000),
        ({0: [box(0)] * 4097}, 0, 3000),
    ],
)
def test_bad_input_raises(labels: Any, bottom: Any, top: Any) -> None:
    with pytest.raises(ValueError):
        stacks(labels, bottom, top)
