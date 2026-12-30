"""Посадка вида по маркам осей: отказ при двух равных местах и его диагностика.

Сетки синтетические, мм. Повтор марки на опоре — вторая сетка здания с теми же подписями.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence

import pytest

from app.contracts.cad_monolith import MonolithPlanView
from app.services.cad_mask_site import _MAX_RESIDUAL_MM
from app.services.cad_sheet_axes import (
    AmbiguousError,
    Line,
    Lines,
    SheetView,
    SkipError,
    fit,
    settle,
)

X = (1.0, 0.0)
Y = (0.0, 1.0)
SAME_PLACE_MM = 2 * _MAX_RESIDUAL_MM

GRID_X = {"1": 0.0, "2": 3000.0, "3": 7200.0}
GRID_Y = {"А": 0.0, "Б": 5000.0}

DETAIL_KEYS = {
    "top",
    "common_total",
    "candidate_count",
    "angles_deg",
    "residuals_mm",
    "max_corner_distance_mm",
    "dropped_labels",
}


def _view(x: Mapping[str, float], y: Mapping[str, float], key: str = "вид") -> SheetView:
    marks = {label: Line(X, d, label) for label, d in x.items()}
    marks |= {label: Line(Y, d, label) for label, d in y.items()}
    xs, ys = list(x.values()) or [0.0], list(y.values()) or [0.0]
    corners = tuple((a, b) for a in (min(xs), max(xs)) for b in (min(ys), max(ys)))
    return SheetView(key, MonolithPlanView(), [], {}, 1.0, marks, corners, 0.0)


def _target(x: Mapping[str, Sequence[float]], y: Mapping[str, Sequence[float]]) -> Lines:
    found: Lines = {label: [Line(X, d) for d in places] for label, places in x.items()}
    found |= {label: [Line(Y, d) for d in places] for label, places in y.items()}
    return found


def _copied(offset: float) -> Lines:
    """Опора, на которой марки X стоят дважды: на своём месте и со сдвигом."""
    return _target(
        {label: (d, d + offset) for label, d in GRID_X.items()},
        {label: (d,) for label, d in GRID_Y.items()},
    )


def _ambiguity(view: SheetView, target: Lines) -> dict[str, object]:
    with pytest.raises(AmbiguousError) as caught:
        fit(view, target)
    details = caught.value.details
    assert details is not None
    assert set(details) == DETAIL_KEYS
    assert json.loads(json.dumps(details)) == details
    assert str(caught.value) == (
        f"Место неоднозначно: {details['top']} марок осей сходятся в двух местах"
    )
    angles, residuals = details["angles_deg"], details["residuals_mm"]
    assert isinstance(angles, list)
    assert isinstance(residuals, list)
    assert len(angles) == len(residuals) == details["candidate_count"]
    assert angles == sorted(angles)
    distance = details["max_corner_distance_mm"]
    assert isinstance(distance, float)
    assert distance > SAME_PLACE_MM
    return details


def _two_far_places(strays: int) -> tuple[SheetView, Lines]:
    """Y общие, X делятся на две тройки со сдвигом 0 и 20 м; прочие X не согласны ни с кем."""
    own = {**GRID_X, "4": 12000.0, "5": 15500.0, "6": 19300.0}
    placed = {label: (d if label in GRID_X else d + 20000.0,) for label, d in own.items()}
    extra = {"7": (24100.0, 5300.0), "8": (30000.0, 9400.0), "9": (37000.0, 13700.0)}
    for label, (d, shift) in list(extra.items())[:strays]:
        own[label] = d
        placed[label] = (d + shift,)
    return _view(own, GRID_Y), _target(placed, {label: (d,) for label, d in GRID_Y.items()})


def test_details_are_optional() -> None:
    error = AmbiguousError("причина")

    assert isinstance(error, SkipError)
    assert str(error) == "причина"
    assert error.details is None


@pytest.mark.parametrize(
    ("x", "y", "reason"),
    [
        ({"1": 0.0}, {"А": 0.0}, "Общих марок осей 2"),
        (GRID_X, {}, "только по одной стороне сетки"),
    ],
    ids=["мало общих марок", "одно направление"],
)
def test_not_enough_axes_is_a_plain_skip(
    x: dict[str, float], y: dict[str, float], reason: str
) -> None:
    with pytest.raises(SkipError, match=reason) as caught:
        fit(_view(x, y), _copied(0.0))

    assert type(caught.value) is SkipError


def test_five_of_eleven_is_a_plain_skip() -> None:
    view, target = _two_far_places(strays=3)

    with pytest.raises(SkipError, match="Сошлось марок осей 5 из 11 общих") as caught:
        fit(view, target)

    assert type(caught.value) is SkipError


def test_five_of_ten_in_two_far_places_is_ambiguous() -> None:
    details = _ambiguity(*_two_far_places(strays=2))

    assert details["top"] == 5
    assert details["common_total"] == 10
    count = details["candidate_count"]
    assert isinstance(count, int)
    assert count >= 2
    assert details["max_corner_distance_mm"] == pytest.approx(20000.0)
    # Каждое место отбрасывает чужую тройку и обе лишние марки.
    assert details["dropped_labels"] == ["1", "2", "3", "4", "5", "6", "7", "8"]


@pytest.mark.parametrize("offset", [0.0, _MAX_RESIDUAL_MM, SAME_PLACE_MM])
def test_solutions_within_two_tolerances_are_one_place(offset: float) -> None:
    seat = fit(_view(GRID_X, GRID_Y), _copied(offset))

    assert seat.common == (3, 2)
    assert seat.dropped == ()
    assert min(abs(seat.shift[0]), abs(seat.shift[0] - offset)) == pytest.approx(0.0)
    assert seat.shift[1] == pytest.approx(0.0)


def test_one_millimetre_over_two_tolerances_is_ambiguous() -> None:
    details = _ambiguity(_view(GRID_X, GRID_Y), _copied(SAME_PLACE_MM + 1))

    assert details["top"] == 5
    assert details["common_total"] == 5
    assert details["max_corner_distance_mm"] == pytest.approx(SAME_PLACE_MM + 1)
    assert details["dropped_labels"] == []


def test_smaller_residual_does_not_choose_the_place() -> None:
    """Невязка 0 против 6 мм при равном числе марок места не доказывает."""
    target = _target(
        {"1": (0.0, 20000.0), "2": (3000.0, 23000.0), "3": (7200.0, 27209.0)},
        {label: (d,) for label, d in GRID_Y.items()},
    )

    details = _ambiguity(_view(GRID_X, GRID_Y), target)

    assert details["top"] == 5
    residuals = details["residuals_mm"]
    assert isinstance(residuals, list)
    assert min(residuals) == pytest.approx(0.0)
    assert max(residuals) == pytest.approx(6.0)
    assert details["max_corner_distance_mm"] == pytest.approx(20003.0)


def test_half_turn_of_symmetric_grid_is_ambiguous() -> None:
    """Пятно здания одно и то же, но углы вида при развороте меняются местами."""
    view = _view({"1": 0.0, "2": 3000.0, "3": 6000.0}, GRID_Y)
    target = _target(
        {"1": (0.0, 6000.0), "2": (3000.0,), "3": (6000.0, 0.0)},
        {"А": (0.0, 5000.0), "Б": (5000.0, 0.0)},
    )

    details = _ambiguity(view, target)

    assert details["top"] == 5
    angles = details["angles_deg"]
    assert isinstance(angles, list)
    assert set(angles) == {0.0, 180.0}
    assert details["max_corner_distance_mm"] == pytest.approx(math.hypot(6000, 5000), abs=0.01)


def test_sixth_mark_from_a_neighbour_settles_the_place() -> None:
    """Марки «4» на опоре нет: её приносит сосед, севший первым проходом."""
    target = _copied(20000.0) | _target({"5": (12000.0,), "6": (15500.0,)}, {"В": (9000.0,)})
    view = _view({**GRID_X, "4": 10400.0}, GRID_Y, "спорный")
    # Начало листа соседа — в точке (1000, 2000) опоры.
    neighbour = _view({"4": 9400.0, "5": 11000.0, "6": 14500.0}, {"В": 7000.0}, "сосед")

    assert _ambiguity(view, target)["top"] == 5
    seats, refused = settle([view, neighbour], target)

    assert refused == {}
    assert seats["сосед"].shift == pytest.approx((1000.0, 2000.0))
    assert seats["сосед"].via == ()
    assert seats["спорный"].common == (4, 2)
    assert seats["спорный"].shift == pytest.approx((0.0, 0.0))
    assert seats["спорный"].via == ("сосед",)
