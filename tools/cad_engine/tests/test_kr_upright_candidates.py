"""Проверка черновых вертикалей при неполных масках КР."""

from dataclasses import replace

import pytest
from kr_upright_candidates import Layer, Proposal, UprightIndex
from shapely import box

_SHAPE = box(0, 0, 500, 500)
_BASE = Layer("bottom", "v1", "floor_slab", -200, 0, _SHAPE)
_TOP = Layer("roof", "v2", "floor_slab", 3000, 3200, _SHAPE)


def _check(
    layers: list[Layer],
    floors: tuple[int, int] = (1, 2),
    reason: str = "sheet_without_masks",
    candidate: int | None = 3000,
    above: str = "unmasked",
) -> Proposal | None:
    index = UprightIndex(layers, dict(zip(("v1", "v2"), floors, strict=True)))
    return index.propose(
        "v1", 0, _SHAPE, reason=reason, above=above, candidate_mm=candidate
    )


def test_adjacent_basement_and_two_slabs() -> None:
    a = replace(_TOP, shape=box(0, 0, 250, 500))
    b = replace(_TOP, gid="other", shape=box(250, 0, 498, 500))
    result = _check([a, _BASE, b], (-1, 1))
    assert result and (result.z0, result.z1) == (0, 3000)
    assert result.shape.equals(box(0, 0, 498, 500))
    assert result.evidence["upper_slabs"] == ["other", "roof"]
    assert result.evidence["accepted"] is False


@pytest.mark.parametrize(
    "reason",
    ["missing_floor", "no_plate_above", "above_plate_missing", "ambiguous_levels"],
)
def test_other_reason_is_not_substituted(reason: str) -> None:
    assert _check([_BASE, _TOP], reason=reason) is None


def test_height_and_storey_are_required() -> None:
    assert _check([_BASE, _TOP], candidate=None) is None
    assert _check([_BASE, _TOP], candidate=2999) is None
    assert _check([_BASE, _TOP], (2, 4)) is None
    assert _check([_TOP]) is None
    assert _check([_BASE]) is None


def test_hole_and_large_shift_are_blocked() -> None:
    assert (
        _check([_BASE, replace(_TOP, shape=_SHAPE.difference(box(5, 5, 6, 6)))]) is None
    )
    assert _check([_BASE, replace(_TOP, shape=box(6, 0, 500, 500))]) is None


def test_blocker_and_side_contact() -> None:
    beam = Layer("beam", "v2", "beam", 2900, 3000, box(499, 0, 900, 500))
    assert _check([_BASE, _TOP, beam]) is None
    assert _check([_BASE, _TOP, replace(beam, shape=box(500, 0, 900, 500))])
    assert _check([_BASE, _TOP, replace(beam, z0=-100, z1=500)]) is None


def test_unknown_thickness_requires_upper_view_and_independent_peers() -> None:
    a = Layer("a", "v1", "vertical", 0, 3000, box(600, 0, 900, 500))
    b = replace(a, gid="b", shape=box(1200, 0, 1700, 500))
    reason = "above_thickness_unknown"
    assert _check([_BASE, _TOP, a, b], reason=reason, candidate=None) is None
    assert (
        _check([_BASE, _TOP, a, a], reason=reason, candidate=None, above="v2") is None
    )
    result = _check([_BASE, _TOP, b, a], reason=reason, candidate=None, above="v2")
    assert result and result.evidence["peers"] == ["a", "b"]
