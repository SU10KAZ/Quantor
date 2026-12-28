"""Какие марки вида КР подтверждены линией на чертеже.

Движок масок пишет это только у части видов. Если тот же лист КР прошёл и через «PDF → CAD», признак
берётся из его осей: марка подтверждена, когда та же ось там подтверждена и стоит на том же месте.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from app.contracts.cad_monolith import MonolithPageFile
from app.services import axes_proof
from app.services.cad_sheet_axes import Line, SheetView, dot

# Марка -> ось вида и подтверждена ли она линией.
Flagged = Mapping[str, tuple[Line, bool]]


def _unturned(
    x: float, y: float, width: float, height: float, rotation: int
) -> tuple[float, float]:
    """Точка видимой страницы в осях неповёрнутой: обратное к `cad_mask_site.visual`."""
    if rotation == 90:
        return y, width - x
    if rotation == 180:
        return width - x, height - y
    if rotation == 270:
        return height - y, x
    return x, y


def _same(own: Line, other: axes_proof.Line) -> bool:
    """Та же ось: параллельна и не дальше допуска; `other` - в мм вида."""
    normal = math.degrees(math.atan2(own.n[1], own.n[0]))
    return axes_proof.turn(other.angle, normal + 90) <= axes_proof.PARALLEL_DEG and (
        abs(dot(own.n, other.p) - own.d) <= axes_proof.MAX_RESIDUAL_MM
    )


def flagged(
    page: MonolithPageFile, view: SheetView, lines: Sequence[axes_proof.Line] | None
) -> Flagged | None:
    """Признаки марок вида; `lines` - оси того же листа из `walls.json`, pt видимой страницы."""
    if view.flagged is not None:
        return view.flagged
    size = page.diagnostics.page_size_pt
    if lines is None or len(size) != 2:
        return None
    width, height, rotation = size[0], size[1], page.diagnostics.rotation

    def place(x: float, y: float) -> tuple[float, float]:
        px, py = _unturned(x, y, width, height, rotation)
        return px * view.scale, -py * view.scale

    placed = [line.moved(place) for line in lines if line.confirmed]
    return {
        label: (own, any(other.label == label and _same(own, other) for other in placed))
        for label, own in view.marks.items()
    }
