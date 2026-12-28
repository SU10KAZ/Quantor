"""Общий план корпусов: у вида несколько сеток. PYTHONPATH как у test_monolith_scale."""

from collections.abc import Sequence
from itertools import pairwise

import monolith_view_masks as masks
import pymupdf
import pytest
from cad_monolith.dimension_ticks import Control
from cad_monolith.params import load_params
from monolith_axis_scale import Label, Window
from monolith_view_masks import Grid, ScaleError, View

S = 6000 * 72 / 2540
ROTATIONS = pytest.mark.parametrize("rotation", [0, 90])


def _grid(xs: Sequence[float], ys: Sequence[float], rotation: int, mark: str) -> Grid:
    """Сетка по координатам листа: при 90° цифровые оси идут по Y."""
    digits, letters = (ys, xs) if rotation == 90 else (xs, ys)
    return {
        "x_pt": {f"{i + 1}{mark}": v for i, v in enumerate(digits)},
        "y_pt": {f"А{i}{mark}": v for i, v in enumerate(letters)},
        "rotation_deg": rotation,
    }


def _labels(xs: Sequence[float], ys: Sequence[float], mm: int = 6000) -> list[Label]:
    """Наружные дорожки: над сеткой и слева от неё, снаружи и соседней сетки."""
    top = [Label((a + b) / 2, ys[0] - 60, mm) for a, b in pairwise(xs)]
    left = [Label(xs[0] - 30, (a + b) / 2, mm) for a, b in pairwise(ys)]
    return top + left


def _solve(
    grid: Grid, words: list[Label], bars: list[Control], plan: Window | None
) -> tuple[float | None, dict[str, object]]:
    scale, proof = masks._plan_scale(grid, words, [], bars, [], "1", "A", set(), plan=plan)
    return scale.mm_per_pt, proof


def _observed(proof: dict[str, object]) -> set[str]:
    fitted = proof["axis_fit"]
    assert isinstance(fitted, dict)
    return {row["text_id"] for row in fitted["observations"]}


AXES = [0.0, S, 2 * S]
# Соседний корпус справа: шаг букв 7500 мм, свои размеры в промежутке между корпусами.
NEAR_X = [4 * S, 5 * S, 6 * S]
NEAR_Y = [-0.2 * S, 1.05 * S, 2.3 * S]
GAP = [Label(3.5 * S, (a + b) / 2, 7500) for a, b in pairwise(NEAR_Y)]


@ROTATIONS
def test_track_of_the_neighbor_grid_is_not_outer(rotation: int) -> None:
    grid = _grid(AXES, AXES, rotation, "п")
    plan = masks._common_box({"A": grid, "B": _grid(NEAR_X, NEAR_Y, rotation, "с")})
    words = _labels(AXES, AXES) + GAP
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        _solve(grid, words, [], None)
    k, proof = _solve(grid, words, [], plan)
    assert k == pytest.approx(6000 / S, rel=1e-5)
    assert _observed(proof) == {w.text_id for w in _labels(AXES, AXES)}


# Шаг осей неравный: середина размера через две оси попадает в длинный пролёт.
UNEVEN = [0.0, 0.5 * S, 2.5 * S, 3 * S, 5 * S]
FAR_X = [7 * S, 8 * S]
SHORT = [Label((a + 0.25 * S), -30, 3000) for a in (0.0, 2.5 * S)]
LETTERS = [Label(-30, t, 6000) for t in (S / 2, 1.5 * S)]


def _through(mm: int) -> tuple[list[Label], list[Control]]:
    """Два размера по 2,5S через ось; у 15000 мм тот же масштаб, что у пролётов."""
    ends = [(0.0, 2.5 * S), (2.5 * S, 5 * S)]
    return (
        [Label((a + b) / 2, -60, mm) for a, b in ends],
        [Control(False, -60, a, b, mm) for a, b in ends],
    )


@ROTATIONS
def test_dimension_through_axes_is_not_a_neighbor_span(rotation: int) -> None:
    grid = _grid(UNEVEN, AXES, rotation, "п")
    plan = masks._common_box({"A": grid, "B": _grid(FAR_X, AXES, rotation, "с")})
    long, bars = _through(15000)
    words = SHORT + LETTERS + long
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        _solve(grid, words, bars, None)
    k, proof = _solve(grid, words, bars, plan)
    assert k == pytest.approx(6000 / S, rel=1e-5)
    assert _observed(proof) == {w.text_id for w in SHORT + LETTERS}


@ROTATIONS
def test_wrong_dimension_through_axes_still_refuses(rotation: int) -> None:
    """Из пролётов размер убран, поэтому расхождение обязаны увидеть засечки."""
    grid = _grid(UNEVEN, AXES, rotation, "п")
    plan = masks._common_box({"A": grid, "B": _grid(FAR_X, AXES, rotation, "с")})
    long, bars = _through(18000)
    with pytest.raises(ScaleError, match="scale_conflict"):
        _solve(grid, SHORT + LETTERS + long, bars, plan)


@ROTATIONS
def test_outer_tracks_of_the_common_plan_still_conflict(rotation: int) -> None:
    grid = _grid(AXES, AXES, rotation, "п")
    plan = masks._common_box({"A": grid, "B": _grid(NEAR_X, NEAR_Y, rotation, "с")})
    rival = [Label(-60, t, 7500) for t in (S / 2, 1.5 * S)]
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        _solve(grid, _labels(AXES, AXES) + rival, [], plan)


@ROTATIONS
def test_single_grid_keeps_the_previous_rule(rotation: int) -> None:
    grid = _grid(AXES, AXES, rotation, "п")
    plan = masks._common_box({"": grid})
    assert plan is None
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        _solve(grid, _labels(AXES, AXES) + GAP, [], plan)
    uneven = _grid(UNEVEN, AXES, rotation, "п")
    long, bars = _through(15000)
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        _solve(uneven, SHORT + LETTERS + long, bars, masks._common_box({"": uneven}))


@ROTATIONS
def test_view_passes_the_box_of_all_grids(monkeypatch: pytest.MonkeyPatch, rotation: int) -> None:
    seen: list[object] = []

    def stop(*_: object, **kwargs: object) -> None:
        seen.append(kwargs["plan"])
        raise ValueError("stop")

    monkeypatch.setattr(masks, "_plan_scale", stop)
    grids = {
        "A": _grid([100.0, 200.0], [100.0, 300.0], rotation, "п"),
        "B": _grid([400.0, 500.0], [50.0, 250.0], rotation, "с"),
    }
    view: View = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "building_axes": grids,
        "axes": grids["A"],
        "line_confirmed_marks": [m for g in grids.values() for m in [*g["x_pt"], *g["y_pt"]]],
        "mark_grid": {"loose_marks": []},
    }
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=400)
        with pytest.raises(ValueError, match="stop"):
            masks.process(pdf, page, load_params(None), [view], [], "vertical", empty_sheet=False)
    assert seen == [(100.0, 50.0, 500.0, 300.0)]
