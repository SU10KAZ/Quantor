"""Сетка осей этажа в IFC: одна запись для `coordination.ifc` и выгрузки модели (ADR-0071)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.ifc_step import StepWriter, step_text

# На сколько оси выходят за крайние пересечения в IFC: чтобы подписи не лежали на углу здания.
AXIS_OVERHANG_MM = 3000.0
# Ось без пересечений (в группе нет осей другого направления) рисуется отрезком такой длины.
LONE_AXIS_MM = 20000.0


def _segment(
    axis: ObjectBaseCoordinationAxis, others: Sequence[ObjectBaseCoordinationAxis]
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Отрезок оси в мм здания: от крайнего пересечения с осями другого направления до другого, с
    вылетом.
    """
    px, py = axis.point_mm
    dx, dy = axis.direction
    params: list[float] = []
    for other in others:
        ox, oy = other.point_mm
        ex, ey = other.direction
        det = dx * ey - dy * ex
        if abs(det) < 1e-6:
            continue
        params.append(((ox - px) * ey - (oy - py) * ex) / det)
    if params:
        lo, hi = min(params) - AXIS_OVERHANG_MM, max(params) + AXIS_OVERHANG_MM
    else:
        lo, hi = -LONE_AXIS_MM / 2, LONE_AXIS_MM / 2
    return (px + dx * lo, py + dy * lo), (px + dx * hi, py + dy * hi)


def _grid_axes(
    step: StepWriter,
    axes: Sequence[ObjectBaseCoordinationAxis],
    others: Sequence[ObjectBaseCoordinationAxis],
    curves: list[str],
) -> list[str]:
    """Оси одной семьи как IfcGridAxis; их линии добавляются в `curves` (вид «FootPrint» сетки)."""
    refs = []
    for axis in axes:
        (x1, y1), (x2, y2) = _segment(axis, others)
        if step.view_definition == "ReferenceView_V1.2":
            curve = step.indexed_curve(((x1, y1), (x2, y2)), closed=False)
        else:
            curve = step.add(f"IFCPOLYLINE(({step.point2(x1, y1)},{step.point2(x2, y2)}))")
        curves.append(curve)
        refs.append(step.add(f"IFCGRIDAXIS({step_text(axis.label)},{curve},.T.)"))
    return refs


def add_grid(
    step: StepWriter,
    axes: Sequence[ObjectBaseCoordinationAxis],
    storey_place: str,
    storey_ref: str,
    axis_context: str,
    guid: Callable[[], str],
) -> bool:
    """`IfcGrid` на этаже. IfcGrid требует обе семьи осей: при одной сетки нет - `False`."""
    vertical = [a for a in axes if a.orient == "vertical"]
    horizontal = [a for a in axes if a.orient == "horizontal"]
    if not vertical or not horizontal:
        return False
    curves: list[str] = []
    u = _grid_axes(step, vertical, horizontal, curves)
    v = _grid_axes(step, horizontal, vertical, curves)
    curve_set = step.add(f"IFCGEOMETRICCURVESET(({','.join(curves)}))")
    shape = step.add(
        f"IFCSHAPEREPRESENTATION({axis_context},'FootPrint','GeometricCurveSet',({curve_set}))"
    )
    product_shape = step.add(f"IFCPRODUCTDEFINITIONSHAPE($,$,({shape}))")
    grid_place = step.placement(0.0, storey_place)
    grid = step.add(
        f"IFCGRID({guid()},$,{step_text('Сетка осей')},$,$,{grid_place},{product_shape},"
        f"({','.join(u)}),({','.join(v)}),$,$)"
    )
    step.add(f"IFCRELCONTAINEDINSPATIALSTRUCTURE({guid()},$,$,$,({grid}),{storey_ref})")
    return True
