"""Две оси рядом: подпись подходит к обеим, решают засечки, а не выбор удобного масштаба."""

import monolith_axis_scale as engine
import monolith_view_masks as masks
import pytest
from cad_monolith.dimension_ticks import Control

K = 25.4 / 72 * 200
XS = [213.72, 458.76, 468.84]
YS = [1340.4, 1399.92, 1459.44]


def _label(x: float, y: float, value: int, vertical: bool) -> engine.Label:
    return engine.Label(x, y, value, vertical, 10.0)


def _sizes(value: int) -> tuple[list[engine.Label], list[Control]]:
    """17290 между первой парой осей, value — до дальней; у каждого размера свои засечки."""
    labels, ticks = [], []
    for track, end, size in ((900.0, XS[1], 17290), (930.0, XS[2], value)):
        labels.append(_label((XS[0] + end) / 2, track - 5, size, False))
        ticks.append(Control(False, track, XS[0], end, size))
    for a, b in zip(YS, YS[1:], strict=False):
        labels.append(_label(145, (a + b) / 2, 4200, True))
        ticks.append(Control(True, 150.0, a, b, 4200))
    return labels, ticks


def _fit(value: int, *, ticks: bool) -> tuple[object, dict[str, object]]:
    labels, bars = _sizes(value)
    return masks.fit(XS, YS, 0, labels, [200], bars if ticks else [], check_only=True)


def test_ticks_choose_between_the_readings_of_the_axes() -> None:
    scale, evidence = _fit(18000, ticks=True)
    assert scale.mm_per_pt == pytest.approx(K, rel=1e-3)
    assert scale.source == "axis_grid" and evidence["ambiguity"] == "resolved_by_ticks"


def test_without_ticks_the_reading_stays_ambiguous() -> None:
    with pytest.raises(masks.ScaleError, match="ambiguous_scale"):
        _fit(18000, ticks=False)
