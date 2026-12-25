"""Масштаб вида с наклонными осями: доказывает размер вдоль оси, противоречие — отказ."""

import math

import monolith_axis_scale as engine
import monolith_view_masks as masks
import pymupdf
import pytest
from cad_monolith.ray_grid import turn
from cad_monolith.scale import ScaleInfo

K = 25.4 / 72 * 200
WIN = (0.0, 0.0, 1000.0, 1000.0)


def _page(rows: list[tuple[str, float, float, float, bool]]) -> pymupdf.Page:
    """Подписи (текст, u, v, наклон, поперёк) в осях сетки с этим наклоном."""
    page = pymupdf.open().new_page(width=1000, height=1000)
    for text, u, v, tilt, across in rows:
        deg = tilt + (90 if across else 0)
        half = pymupdf.get_text_length(text, fontsize=8) / 2
        du, dv = (2.8, -half) if across else (-half, 2.8)
        point = pymupdf.Point(turn((u + du * (-1 if across else 1), v + dv), -tilt))
        page.insert_text(
            point,
            text,
            fontsize=8,
            morph=(point, pymupdf.Matrix(1, 0, 0, 1, 0, 0).prerotate(-deg)),
        )
    return page


def _axes(tilt: float, step: float = 100.0) -> masks.Grid:
    return {
        "x_pt": {f"7/{n}": 200 + step * n for n in range(4)},
        "y_pt": {ch: 200 + step * i for i, ch in enumerate("АБВ")},
        "rotation_deg": 0,
        "tilt_deg": tilt,
    }


def _sizes(
    tilt: float, value: int, step: float = 100.0
) -> list[tuple[str, float, float, float, bool]]:
    along = [(str(value), 250 + step * n, 150.0, tilt, False) for n in range(3)]
    across = [(str(value), 150.0, 250 + step * n, tilt, True) for n in range(2)]
    return [*along, *across]


def _solve(
    page: pymupdf.Page, *grids: masks.Grid, loose: tuple[str, ...] = ()
) -> tuple[ScaleInfo, dict[str, object]]:
    first, *rest = grids
    view: masks.View = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "axes": first,
        "second_axes": rest,
        "building_axes": {},
        "mark_grid": {"loose_marks": list(loose)},
    }
    labels = engine._extract_numeric_labels(page)
    return masks._tilted_scale(page, WIN, [], view, list(grids), [200], labels)


VALUE = round(100 * K)


@pytest.mark.parametrize("tilt", [5.0, -12.0])
def test_label_is_read_only_along_its_own_axes(tilt: float) -> None:
    page = _page(_sizes(tilt, VALUE))
    found = engine.tilted_labels(page, WIN, tilt)
    assert sorted(label.value for label in found) == [VALUE] * 5
    assert sum(label.vertical for label in found) == 2
    assert min(math.dist((q.x, q.y), (250, 150)) for q in found) < 1.5
    assert engine.tilted_labels(page, WIN, tilt + 3) == []


def test_tilted_grid_gives_the_scale() -> None:
    scale, _ = _solve(_page(_sizes(12, VALUE)), _axes(12))
    assert scale.mm_per_pt == pytest.approx(K, rel=1e-3)


def test_silent_second_grid_is_harmless_and_a_conflicting_one_is_refused() -> None:
    sizes = _sizes(12, VALUE)
    silent, _ = _solve(_page(sizes), _axes(12), _axes(5))
    assert silent.mm_per_pt == pytest.approx(K, rel=1e-3)
    with pytest.raises(masks.ScaleError):
        _solve(_page([*sizes, *_sizes(5, 2 * VALUE)]), _axes(12), _axes(5))


def test_no_sizes_no_scale() -> None:
    with pytest.raises(masks.ScaleError, match="unconfirmed_scale"):
        _solve(_page([]), _axes(12))


def test_loose_mark_needs_a_second_proof_of_the_tilted_scale() -> None:
    # Марка 7/Д без линии: какие пролёты сетки полные, по ней самой не видно.
    sizes = _sizes(12, VALUE)
    with pytest.raises(masks.ScaleError, match="loose_axis_marks"):
        _solve(_page(sizes), _axes(12), loose=("7/Д",))
    # Вторая сетка промолчала: довод по-прежнему один.
    with pytest.raises(masks.ScaleError, match="loose_axis_marks"):
        _solve(_page(sizes), _axes(12), _axes(5), loose=("7/Д",))
    # Тот же масштаб по своим осям и своим размерам дала сетка другого наклона.
    scale, proof = _solve(_page([*sizes, *_sizes(5, VALUE)]), _axes(12), _axes(5), loose=("7/Д",))
    assert scale.mm_per_pt == pytest.approx(K, rel=1e-3)
    assert proof["loose_marks"] == {"marks": ["7/Д"], "proved_by": "second_grid"}


def test_straight_grid_of_the_view_is_the_second_proof() -> None:
    page = _page([*_sizes(12, VALUE), *_sizes(0, VALUE)])
    scale, proof = _solve(page, _axes(12), _axes(0), loose=("7/Д",))
    assert scale.mm_per_pt == pytest.approx(K, rel=1e-3)
    assert proof["loose_marks"] == {"marks": ["7/Д"], "proved_by": "second_grid"}


@pytest.mark.parametrize("other", [13.0, -78.0])
def test_grid_reading_the_same_sizes_is_not_a_second_proof(other: float) -> None:
    # Наклоны разнятся на градус: обе сетки читают одни и те же подписи.
    page = _page(_sizes(12.5, VALUE))
    grids = _axes(12), {**_axes(other)}
    if other < 0:
        grids[1]["x_pt"], grids[1]["y_pt"] = grids[1]["y_pt"], grids[1]["x_pt"]
    with pytest.raises(masks.ScaleError):
        _solve(page, *grids, loose=("7/Д",))
