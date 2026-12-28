"""Виды страницы: принадлежность ручного контура виду и двойной счёт между видами (ADR-0072).

На одной странице бывают план 1:100 и фрагмент 1:50: контур, нарисованный на чужом виде, получил бы
площадь в чужом масштабе. Границы вида читаются из хранилища до блокировки записи.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.errors import DomainError, ErrorCode
from app.models import CadWetRoomDecision, Job
from app.services import cad as cad_service
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import Ring, mm_to_norm
from app.services.cad_walls_zones import ViewZonePt, _artifact_json, view_zone_pt
from app.services.cad_waterproofing_geometry import overlap_share
from app.services.cad_waterproofing_rooms import OVERLAP_SHARE, WetRoom
from app.storage.base import ObjectStorage

# Человек обводит по линии стены на краю вида: рука ошибается на толщину линии, не на помещение.
ZONE_TOLERANCE_MM: Final = 500.0
MESSAGE_OUTSIDE: Final = (
    "Контур выходит за границы вида. У другого вида страницы свой масштаб: "
    "обведите помещение на нём"
)
MESSAGE_NO_ZONE: Final = (
    "На странице несколько видов, а границы этого вида неизвестны: преобразуйте лист заново"
)


def page_views(parent: Job, page_index: int) -> frozenset[int]:
    """Номера видов страницы в текущем итоге преобразования."""
    pages = cad_service.current_result(parent).get("pages")
    found: set[int] = set()
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, dict) and page.get("index") == page_index:
            views = page.get("views")
            for row in views if isinstance(views, list) else []:
                view = row.get("view") if isinstance(row, dict) else None
                if type(view) is int:
                    found.add(view)
    return frozenset(found)


@dataclass(frozen=True, slots=True)
class ViewArea:
    """Границы вида в пунктах PDF; `None` - превью вида их не содержит."""

    zone: ViewZonePt | None
    only_view: bool


async def view_area(
    storage: ObjectStorage,
    *,
    parent: Job,
    revision_id: uuid.UUID,
    page_index: int,
    view: int,
    frame: FinishFrame,
) -> ViewArea:
    """Читает хранилище: вызывать до блокировки."""
    only_view = len(page_views(parent, page_index)) <= 1
    attempt = cad_service.current_result(parent).get("attempt")
    if type(attempt) is not int:
        return ViewArea(None, only_view)
    name = f"{cad_service.view_folder(page_index, view)}/preview.json"
    preview = await _artifact_json(storage, parent, revision_id, attempt, name)
    zone = view_zone_pt(
        preview.get("bbox") if isinstance(preview, dict) else None,
        origin_pt=frame.origin_pt,
        mm_per_pdf_point=frame.mm_per_pdf_point,
    )
    return ViewArea(zone, only_view)


def check_inside(contour: Sequence[Sequence[float]], frame: FinishFrame, area: ViewArea) -> None:
    """Каждая вершина - в границах вида, если на странице он не один.

    Чужого масштаба на странице с единственным видом нет, а рамка такого вида бывает уже чертежа:
    повёрнутое крыло она срезает (тот же случай, что `--sole-view` у стен).
    """
    if area.only_view:
        return
    if area.zone is None:
        raise DomainError(ErrorCode.VALIDATION_FAILED, MESSAGE_NO_ZONE)
    gap = ZONE_TOLERANCE_MM / frame.mm_per_pdf_point
    left, top, right, bottom = area.zone
    for x_norm, y_norm in contour:
        x, y = x_norm * frame.page_width_pt, y_norm * frame.page_height_pt
        if not (left - gap <= x <= right + gap and top - gap <= y <= bottom + gap):
            raise DomainError(ErrorCode.VALIDATION_FAILED, MESSAGE_OUTSIDE)


# --------------------------------------------------------------------------- двойной счёт


def norm_rings(rings: Sequence[Ring], frame: FinishFrame) -> list[list[tuple[float, float]]]:
    """Кольца помещения на странице: у разных видов мм разные, а страница одна."""
    points = [[mm_to_norm(point, frame) for point in ring] for ring in rings]
    return [[(point.x, point.y) for point in ring] for ring in points]


def _row_rings(row: CadWetRoomDecision) -> list[Ring]:
    rings = [row.contour] if row.contour is not None else (row.outline or [])
    return [[(point[0], point[1]) for point in ring] for ring in rings]


def taken_on_other_views(
    rooms: Sequence[WetRoom], frame: FinishFrame | None, others: Sequence[CadWetRoomDecision]
) -> dict[str, list[int]]:
    """Помещения, место которых на странице принято ещё и на другом виде: id - номера видов.

    Другой вид известен по его решениям, а не по расчёту: устарело решение там или нет, отсюда не
    видно, поэтому сомнение - в пользу предупреждения.
    """
    if frame is None:
        return {}
    known = [(row.view, rings) for row in others if (rings := _row_rings(row))]
    result: dict[str, list[int]] = {}
    for room in rooms if known else ():
        own = norm_rings(room.rings, frame)
        views = {view for view, rings in known if overlap_share(own, rings) > OVERLAP_SHARE}
        if views:
            result[room.id] = sorted(views)
    return result
