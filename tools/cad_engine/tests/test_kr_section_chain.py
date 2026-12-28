"""Синтетические выноски высот на одном листе разрезов."""

import json

import pytest
from kr_section_chain import Box, chain


def box(z: int, x: float = 0.2, dy: float = 0.0) -> Box:
    y = 0.6 - z / 20000 + dy
    return x, y, x + 0.03, y + 0.006


def column() -> dict[int, list[Box]]:
    return {z: [box(z)] for z in (-3000, 0, 3000, 6000)}


def test_candidate_with_noise_and_unrelated_marks() -> None:
    labels = column()
    labels[3000] = [box(3000, 0.202, 0.0002), box(3000, 0.7)]
    labels[6000] = [box(6000, 0.204, -0.0001)]
    labels[7500] = [box(7500, dy=0.3)]
    labels[8000] = [box(8000, 0.7)]
    result = chain(labels, 0, 3000)
    assert result["ok"] and result["code"] == "chain_candidate"
    proof = result["evidence"]
    assert proof["bottom_box"] == list(box(0))
    assert proof["top_box"] == list(labels[3000][0])
    assert proof["support_mm"] == [-3000, 6000]
    assert 0 < proof["scale_spread"] < 0.04
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    reversed_labels = {z: row[::-1] for z, row in reversed(labels.items())}
    assert result == chain(reversed_labels, 0, 3000)


def test_support_inside_pair_and_bounded_report() -> None:
    labels = column()
    assert chain(labels, -3000, 6000)["ok"]
    labels.update({z: [box(z)] for z in (7000, 8000, 9000)})
    result = chain(labels, -3000, 0)
    assert result["ok"]
    assert result["evidence"]["support_count"] == 5
    assert result["evidence"]["support_mm"] == [3000, 6000]


def test_explicit_and_unique_pair_required_even_with_unequal_support() -> None:
    labels = column()
    assert chain(labels, 0, 2999)["code"] == "missing_pair"
    for z in (0, 3000):
        labels[z].append(box(z, 0.7))
    result = chain(labels, 0, 3000)
    assert not result["ok"] and result["code"] == "ambiguous_pair"
    assert result["evidence"]["pairs"] == 2


def test_overlapping_copies_of_one_label_are_invalid() -> None:
    labels = column()
    labels[0].append(box(0, 0.215))
    assert chain(labels, 0, 3000)["code"] == "invalid_labels"


@pytest.mark.parametrize("upper", [box(-1000), box(50), box(3000, 0.22)])
def test_reversed_overlapping_or_offset_pair(upper: Box) -> None:
    assert chain(column() | {3000: [upper]}, 0, 3000)["code"] == "misaligned_pair"


def test_two_distinct_supports_in_same_column_required() -> None:
    labels = column()
    labels[-3000].append(box(-3000, 0.7))
    for other in (box(6000, 0.7), box(6000, 0.218), box(6000, dy=0.06)):
        labels[6000] = [other]
        result = chain(labels, 0, 3000)
        assert not result["ok"] and result["code"] == "insufficient_support"
        assert result["evidence"]["support_count"] == 1


@pytest.mark.parametrize("dy", [-0.009, 0.004])
def test_local_inversion_or_scale_change_hidden_by_long_span(dy: float) -> None:
    labels = {z: [box(z)] for z in (0, 3000, 9000)}
    labels[8850] = [box(8850, dy=dy)]
    assert chain(labels, 0, 3000)["code"] == "inconsistent_chain"


def test_supports_must_also_align_with_each_other() -> None:
    labels = {z: [box(z)] for z in (0, 3000)}
    labels[6000] = [box(6000, 0.192)]
    labels[9000] = [box(9000, 0.208)]
    assert chain(labels, 0, 3000)["code"] == "inconsistent_chain"


def test_invalid_levels_and_boxes_fail_closed() -> None:
    for bottom in (3000, 6000, False, 10**500):
        assert chain(column(), bottom, 3000)["code"] == "invalid_levels"
    for invalid in (
        (0.1, 0.2, float("nan"), 0.3),
        (0.1, 0.2, 0.3, float("inf")),
        (0.1, 0.2, 0.1, 0.3),
        (-0.1, 0.2, 0.3, 0.4),
    ):
        result = chain(column() | {0: [invalid]}, 0, 3000)
        assert not result["ok"] and result["code"] == "invalid_labels"
        json.dumps(result, allow_nan=False)
