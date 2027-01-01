"""Независимые сетки и плоские контуры КР только для просмотра."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator

from app.contracts.cad_slab_preview import CadSheetPlanPreviewRead
from app.services import cad_sheet_axes, cad_sheet_bodies, cad_sheet_volumes
from app.services.cad_sheet_axes import Seat, SheetView

_PART = re.compile(
    r"(?<!\w)(корпус(?:а)?|корп\.?|секци[яи]|секц?\.?|блок(?:-секция)?)"
    r"\s*№?\s*(\d+(?:[./-]\d+)*[а-яa-z]?|[а-яa-z])(?!\w)",
    re.I,
)


def _identity(view: SheetView) -> tuple[str, ...]:
    """Равные номера осей не связывают разные явно подписанные корпуса или секции."""
    title = (view.plan.title or "").casefold()
    names = tuple(sorted(f"{key[:3]}:{value}" for key, value in _PART.findall(title)))
    # Несколько подписей одного вида не дают однозначного номера.
    if len({name[:3] for name in names}) < len(names):
        return (view.key,)
    return names


def local_groups(
    views: list[SheetView],
) -> Iterator[tuple[str, list[tuple[SheetView, Seat]]]]:
    """У каждой группы своя опора. Не переносим подгонку между разными группами."""
    groups: dict[tuple[str, ...], list[SheetView]] = defaultdict(list)
    for view in views:
        if view.plan.tops_mm and not view.plan.reason:
            groups[_identity(view)].append(view)
    for group in groups.values():
        waiting = sorted(group, key=lambda view: -len(view.marks))
        while waiting:
            anchor, *others = waiting
            own = cad_sheet_axes.anchor_seat(anchor)
            lines = cad_sheet_axes.anchor_lines(anchor, own)
            found, refused = cad_sheet_axes.settle(others, lines)
            placed = [(v, found[v.key]) for v in others if v.key in found]
            yield anchor.key, [(anchor, own), *placed]
            waiting = [v for v in others if v.key in refused]


def plans(views: list[SheetView], drawn: set[str]) -> list[CadSheetPlanPreviewRead]:
    """Нет тел — оставляем контуры в метрах листа, без назначения Z и без выдавливания."""
    result: list[CadSheetPlanPreviewRead] = []
    for view in views:
        if view.key in drawn:
            continue
        seat = cad_sheet_axes.anchor_seat(view)
        outlines: cad_sheet_bodies.Parts = []
        for element in view.elements:
            if (
                element.element_class not in cad_sheet_volumes._PLATES | cad_sheet_volumes._UPRIGHTS
                or cad_sheet_bodies.disputed(element)
            ):
                continue
            try:
                parts, _, _ = cad_sheet_bodies._shape(view, seat, element)
            except ValueError:
                continue
            outlines.extend(parts)
        if outlines:
            floors = view.plan.floors
            result.append(
                CadSheetPlanPreviewRead(
                    view=view.key,
                    title=view.plan.title,
                    floor=floors[0] if len(floors) == 1 else None,
                    outlines_m=outlines,
                )
            )
    return result
