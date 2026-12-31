"""Обратная проекция: место на опоре (мм) → точка листа (pt, Y вниз). Данные синтетические."""

from __future__ import annotations

import math

import pytest

from app.contracts.cad_monolith import MonolithElementFile, MonolithPlanView
from app.services.cad_sheet_axes import Point, Seat, SheetView, Tear

# Лист 1:100: миллиметров здания в одной точке PDF.
SCALE = 25.4 / 72 * 100
SHIFT = (12345.6, -9876.5)
ANGLES = (0.0, 90.0, 180.0, 270.0)
MAX_ERROR_MM = 0.5

# Разрыв на листе и сдвиг осей за ним, мм: на опоре пусто между 10 000 и 20 000.
NEAR, FAR, MOVE = 10000.0, 14000.0, 6000.0


def _view(scale: float = SCALE) -> SheetView:
    return SheetView("вид", MonolithPlanView(), [], {}, scale, {}, (), 0.0)


def _turned(p: Point, angle: float) -> Point:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


def _forward(seat: Seat, p_pt: Point) -> Point:
    """Прямое преобразование без разрыва и без округления `ring`."""
    return seat.point((p_pt[0] * SCALE, -p_pt[1] * SCALE))


def _error_mm(found: Point | None, expected: Point) -> float:
    assert found is not None
    return math.dist(found, expected) * SCALE


def _torn(angle: float, n: Point, sign: float = 1.0, move: float = MOVE) -> Seat:
    way = _turned(n, angle)
    by = (way[0] * move * sign, way[1] * move * sign)
    return Seat(angle, SHIFT, tear=Tear(n, NEAR * sign, FAR * sign, by, ("5", "6", "7")))


def _on_sheet(n: Point, d: float, across: float) -> Point:
    """Точка листа, pt: `d` вдоль нормали разрыва и `across` поперёк, мм с Y вверх."""
    x, y = n[0] * d - n[1] * across, n[1] * d + n[0] * across
    return x / SCALE, -y / SCALE


def _on_building(seat: Seat, n: Point, d: float, across: float) -> Point:
    """Точка опоры, мм: `d` отсчитан по основной части, сдвиг за разрывом уже в нём."""
    return seat.point((n[0] * d - n[1] * across, n[1] * d + n[0] * across))


@pytest.mark.parametrize("angle", [*ANGLES, 33.7])
@pytest.mark.parametrize("p", [(0.0, 0.0), (120.5, 340.25), (2380.0, 1680.0)])
def test_point_roundtrip(angle: float, p: Point) -> None:
    seat = Seat(angle, SHIFT)

    assert _error_mm(seat.inverse_point(_forward(seat, p), _view()), p) < MAX_ERROR_MM


@pytest.mark.parametrize("angle", ANGLES)
def test_point_is_inverse_of_ring(angle: float) -> None:
    """`ring` отдаёт метры, округлённые до миллиметра: до 0,5 мм по каждой координате."""
    seat, view = Seat(angle, SHIFT), _view()
    ring = [[100.0, 200.0], [500.0, 200.0], [500.0, 650.0]]

    for (x_m, y_m), (x, y) in zip(seat.ring(view, ring), ring, strict=True):
        found = seat.inverse_point((x_m * 1000, y_m * 1000), view)
        assert _error_mm(found, (x, y)) <= math.sqrt(0.5) + 1e-3


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("seat", [Seat(0.0, SHIFT), _torn(0.0, (1.0, 0.0))])
def test_not_finite_is_refused(seat: Seat, bad: float) -> None:
    view = _view()

    assert seat.inverse_point((bad, 0.0), view) is None
    assert seat.inverse_point((0.0, bad), view) is None
    assert seat.inverse_bbox((0.0, 0.0, bad, 100.0), view) is None


@pytest.mark.parametrize("scale", [0.0, -1.0, math.nan, math.inf])
def test_bad_scale_is_refused(scale: float) -> None:
    assert Seat(0.0, SHIFT).inverse_point((1.0, 1.0), _view(scale)) is None


@pytest.mark.parametrize("angle", ANGLES)
def test_bbox_roundtrip(angle: float) -> None:
    seat = Seat(angle, SHIFT)
    box = (100.0, 200.0, 460.0, 330.0)
    x0, y0, x1, y1 = box
    placed = [_forward(seat, p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    xs, ys = [x for x, _ in placed], [y for _, y in placed]

    found = seat.inverse_bbox((min(xs), min(ys), max(xs), max(ys)), _view())

    assert found == pytest.approx(box, abs=1e-6)


def test_bbox_of_skewed_view_covers_all_corners() -> None:
    seat, view = Seat(30.0, SHIFT), _view()
    corners = [(0.0, 0.0), (4000.0, 0.0), (4000.0, 1000.0), (0.0, 1000.0)]
    points = [seat.inverse_point(corner, view) for corner in corners]

    found = seat.inverse_bbox((0.0, 0.0, 4000.0, 1000.0), view)

    assert found is not None
    xs = [p[0] for p in points if p is not None]
    ys = [p[1] for p in points if p is not None]
    assert len(xs) == 4
    assert found == (min(xs), min(ys), max(xs), max(ys))


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize("n", [(1.0, 0.0), (0.0, 1.0)])
@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("d", [2000.0, NEAR, FAR, 19000.0])
def test_both_parts_of_torn_sheet_roundtrip(angle: float, n: Point, sign: float, d: float) -> None:
    """Прямой ход — тот же, что у элемента: `part` выбирает часть листа, `ring` ставит."""
    seat, view = _torn(angle, n, sign), _view()
    p = _on_sheet(n, d * sign, 3000.0)
    element = MonolithElementFile.model_construct(polygons_pt=[[[list(p)]]])
    expected = seat.part(view, element).point((p[0] * SCALE, -p[1] * SCALE))
    beyond = d >= FAR
    assert expected == pytest.approx(
        _on_building(seat, n, (d + (MOVE if beyond else 0.0)) * sign, 3000.0)
    )

    assert _error_mm(seat.inverse_point(expected, view), p) < MAX_ERROR_MM


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize("n", [(1.0, 0.0), (0.0, 1.0)])
@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("d", [NEAR + 1.0, 15000.0, FAR + MOVE - 1.0])
def test_point_in_tear_has_no_place(angle: float, n: Point, sign: float, d: float) -> None:
    seat = _torn(angle, n, sign)

    assert seat.inverse_point(_on_building(seat, n, d * sign, 3000.0), _view()) is None


@pytest.mark.parametrize("angle", ANGLES)
def test_point_on_both_parts_has_no_place(angle: float) -> None:
    """Части листа на опоре перекрылись: от 8 000 до 10 000 точка подходит обеим."""
    n = (1.0, 0.0)
    seat, view = _torn(angle, n, move=-MOVE), _view()

    assert seat.inverse_point(_on_building(seat, n, 9000.0, 0.0), view) is None
    assert seat.inverse_point(_on_building(seat, n, 7000.0, 0.0), view) is not None
    assert seat.inverse_point(_on_building(seat, n, 11000.0, 0.0), view) is not None


@pytest.mark.parametrize("angle", ANGLES)
@pytest.mark.parametrize(
    ("low", "high", "sheet"),
    [
        (2000.0, 6000.0, (2000.0, 6000.0)),
        (21000.0, 25000.0, (15000.0, 19000.0)),
        (6000.0, 15000.0, None),
        (15000.0, 25000.0, None),
    ],
)
def test_bbox_on_torn_sheet(
    angle: float, low: float, high: float, sheet: tuple[float, float] | None
) -> None:
    n = (1.0, 0.0)
    seat = _torn(angle, n)
    (ax, ay), (bx, by) = (_on_building(seat, n, d, t) for d, t in ((low, 0.0), (high, 1000.0)))

    found = seat.inverse_bbox((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), _view())

    if sheet is None:
        assert found is None
    else:
        expected = (sheet[0] / SCALE, -1000.0 / SCALE, sheet[1] / SCALE, 0.0)
        assert found == pytest.approx(expected, abs=1e-6)
