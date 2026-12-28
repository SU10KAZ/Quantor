"""Синтетические штрихи и маски, все координаты в pt."""

import pytest
from kr_section_steps import projected_intervals, stepped

_ID = [1, 0, 0, 1, 0, 0]
_TURN = [0, 1, -1, 0, 400, 0]
_LABELS = [["А", 4, 61, 10, 67], ["А (12)", 308, 101, 316, 107]]
_ENDS = [[0, 49, 18, 51], [302, 89, 320, 91]]


def _bend(x: int, y: int, z: int) -> list[list[int]]:
    sign = 1 if z > y else -1
    return [
        [x - 18, y - 1, x, y + 1],
        [x - 1, min(y, y + sign * 15), x + 1, max(y, y + sign * 15)],
        [x - 1, min(z, z - sign * 15), x + 1, max(z, z - sign * 15)],
        [x, z - 1, x + 18, z + 1],
    ]


def _cut(bars: list[list[int]]) -> list[list[list[float]]]:
    return stepped({"pts": _LABELS, "bars": _ENDS + bars, "rot": _ID}, "А", True)


def _rect(x: int, y: int, r: int, b: int) -> list[list[int]]:
    return [[x, y], [r, y], [r, b], [x, b]]


def test_pair_with_reference_noise_and_repeated_print() -> None:
    bend = _bend(100, 50, 90)
    noise = [[12, 4, 14, 6], [241, 30, 243, 48], [0, 49, 0, 51]]
    bars = noise + bend + _bend(200, 200, 250) + bend[::-1]
    assert _cut(bars) == [[[9, 50], [100, 50], [100, 90], [311, 90]]]


def test_print_tolerance_keeps_longitudinal_runs_parallel() -> None:
    plan = {
        "pts": _LABELS,
        "bars": [
            *_ENDS,
            [82, 49.2, 99, 51.2],
            [99, 51, 101, 66],
            [99.5, 74, 101.5, 89],
            [101.5, 89, 118, 91],
        ],
    }
    assert stepped(plan, "А", True) == [
        [[9, 50], [100.25, 50], [100.25, 90], [311, 90]]
    ]


def test_numeric_vertical_rotated_plan_and_projection() -> None:
    # Штрихи и подписи уже повёрнуты. Матрица применяется только к маскам.
    plan = {
        "pts": [["17(12)", 333, 4, 339, 10], ["17 (12)", 293, 308, 299, 316]],
        "bars": [[400 - b, x, 400 - y, r] for x, y, r, b in _ENDS + _bend(100, 50, 90)],
        "rot": _TURN,
    }
    paths = stepped(plan, "17", False)
    assert paths == [[[350, 9], [350, 100], [310, 100], [310, 311]]]
    assert not stepped(plan, "17", True)
    assert not stepped(plan, "1", False)
    assert not stepped(plan, "17(13)", False)
    masks = [[_rect(55, 40, 135, 60)], [_rect(80, 80, 200, 100)]]
    assert projected_intervals(masks, paths[0], _TURN, False) == [[55, 100], [100, 200]]


def test_several_steps_and_return_to_first_level() -> None:
    bends = _bend(80, 50, 130) + _bend(150, 130, 50) + _bend(230, 50, 90)
    assert _cut(bends[::-1]) == [
        [
            [9, 50],
            [80, 50],
            [80, 130],
            [150, 130],
            [150, 50],
            [230, 50],
            [230, 90],
            [311, 90],
        ]
    ]
    plan = {
        "bars": [_ENDS[0], [302, 49, 320, 51]],
        "pts": [_LABELS[0], ["А", 308, 61, 316, 67]],
    }
    assert not stepped(plan, "А", True)
    assert stepped(
        {**plan, "bars": [[0, 49, 18, 51], [302, 49, 320, 51], *bends[:8]]}, "А", True
    ) == [
        [
            [9, 50],
            [80, 50],
            [80, 130],
            [150, 130],
            [150, 50],
            [311, 50],
        ]
    ]


def test_both_corners_can_share_one_full_leg() -> None:
    first, _, _, last = _bend(120, 50, 90)
    assert _cut([first, [119, 49, 121, 91], last]) == [
        [[9, 50], [120, 50], [120, 90], [311, 90]]
    ]


def test_short_intermediate_run_has_one_shared_arm() -> None:
    bends = _bend(100, 50, 140) + _bend(118, 140, 90)[1:]
    assert _cut(bends) == [
        [[9, 50], [100, 50], [100, 140], [118, 140], [118, 90], [311, 90]]
    ]


def test_distinct_traces_and_ambiguous_reuse_of_corners() -> None:
    labels = [
        ["Б(8)", 4, 61, 10, 67],
        ["Б(8)", 308, 101, 316, 107],
        ["Б(9)", 64, 61, 70, 67],
        ["Б(9)", 248, 101, 256, 107],
    ]
    bars = _ENDS + _bend(160, 50, 90)
    assert not stepped(
        {"pts": labels, "bars": bars + [[60, 49, 78, 51], [242, 89, 260, 91]]},
        "Б",
        True,
    )
    separate = {
        "pts": [*_LABELS, ["А", 4, 261, 10, 267], ["А", 308, 301, 316, 307]],
        "bars": bars + [[x, y + 200, r, b + 200] for x, y, r, b in bars],
    }
    assert stepped(separate, "А", True) == [
        [[9, 50], [160, 50], [160, 90], [311, 90]],
        [[9, 250], [160, 250], [160, 290], [311, 290]],
    ]


def test_no_inferred_bridge_or_partial_trace() -> None:
    bars = _ENDS + _bend(160, 50, 90)
    assert not _cut([])
    for i in range(len(bars)):
        plan = {"pts": _LABELS, "bars": bars[:i] + bars[i + 1 :]}
        assert not stepped(plan, "А", True)
    assert not stepped({}, "А", True)
    assert not stepped({"pts": _LABELS[:1], "bars": bars}, "А", True)


def test_orientation_alignment_and_competing_bends() -> None:
    bend = _bend(100, 50, 90)
    assert not _cut(bend[:2] + _bend(110, 50, 90)[2:])
    assert not _cut([bend[0], [99, 35, 101, 50], *bend[2:]])
    assert not _cut(bend[:3] + [[82, 89, 100, 91]])
    assert not _cut(bend + _bend(210, 50, 90))
    assert not _cut(bend + _bend(100, 50, 150))
    assert not _cut(_bend(190, 50, 150) + _bend(90, 150, 90))


def test_conflicting_arrows_and_endpoints() -> None:
    bars = _ENDS + _bend(100, 50, 90)
    for pts in (
        [_LABELS[0], ["А", 308, 73, 316, 79]],
        [["А(13)", 4, 61, 10, 67], _LABELS[1]],
        [*_LABELS, ["А", 8, 65, 12, 71]],
        [*_LABELS, ["А", 218, 101, 226, 107]],
    ):
        assert not stepped({"pts": pts, "bars": bars + [[213, 89, 231, 91]]}, "А", True)


def test_projection_skips_bridge_touches_and_holes() -> None:
    (trace,) = _cut(_bend(100, 50, 90))
    masks = [
        [_rect(80, 55, 130, 75)],  # только перемычка
        [_rect(110, 90, 130, 100)],  # касание ребром
        [[[149, 100], [150, 90], [151, 100]]],
        [_rect(10, 30, 90, 70), _rect(20, 40, 30, 60), _rect(50, 50, 70, 60)],
        [_rect(170, 80, 330, 100)],
    ]
    assert projected_intervals(masks, trace[::-1], _ID, True) == [
        [10, 20],
        [30, 50],
        [70, 90],
        [170, 311],
    ]


def test_projection_handles_mixed_boundary_and_interior() -> None:
    outer = [[0, 0], [10, 0], [10, 5], [20, 5], [20, 10], [0, 10]]
    trace = [[-1, 5], [30, 5]]
    assert projected_intervals([[outer]], trace, _ID, True) == [[0, 10]]
    assert not projected_intervals([[outer]], trace, _ID, False)
    with pytest.raises(ValueError, match="контур"):
        projected_intervals([[[[0, 0], [10, 10], [10, 0], [0, 10]]]], trace, _ID, True)
