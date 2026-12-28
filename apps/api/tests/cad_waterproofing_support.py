"""Синтетические помещения, составы и решения для тестов гидроизоляции (ADR-0072).

Помещения - в мм вида; кадр листа - начало 10;20 pt, 35,2778 мм на точку.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetManualEdge,
    CadWetSheetRead,
    WallsRoom,
    WallsRooms,
)
from app.models import CadWetRoomDecision
from app.services import cad_waterproofing_geometry as geometry
from app.services import cad_waterproofing_views as views
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import mm_to_norm
from app.services.cad_waterproofing_sheet import WetSheetKey, build_wet_sheet
from app.services.cad_wet_rooms import classify, guess_owner

NOW = datetime(2026, 12, 26, tzinfo=UTC)
FRAME = FinishFrame(1191.0, 842.0, (10.0, 20.0), 35.2778)
KEY = WetSheetKey(uuid.uuid4(), uuid.uuid4(), 0, 1)

MEMBRANE: dict[str, Any] = {
    "name": "Состав 1",
    "work": "Гидроизоляция пола",
    "material": "мембрана тестовая",
    "coats": 2,
    "upstand_mm": 100,
    "basis": "requirement",
    "room_classes": ["bathroom"],
    "owners": ["apartment"],
}


def rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def room(key: str, box: tuple[float, float, float, float], name: str, **extra: Any) -> Any:
    """Прямоугольное помещение с одной дверью 800 мм на нижней стене."""
    x0, y0, x1, y1 = box
    return {
        "id": key,
        "mark": f"т-{key}",
        "name": name,
        "section_title": "Квартира 1",
        "expl_area_m2": 5.17,
        "status": "ok",
        "reasons": [],
        "kind": "room",
        "zone_label_m2": None,
        "mark_mm": [(x0 + x1) / 2, (y0 + y1) / 2],
        "shell": rect(*box),
        "holes": [],
        "area_mm2": (x1 - x0) * (y1 - y0),
        "perimeter_mm": 2 * (x1 - x0 + y1 - y0),
        "holes_perimeter_mm": 0.0,
        "openings": [
            {
                "opening_id": None,
                "kind": "door",
                "width_mm": 800.0,
                "line": [[x0, y0], [x0 + 800, y0]],
            }
        ],
        "open_edges": [],
        "wall_ids": ["w1", "w2"],
        **extra,
    }


# 2 x 3 м: пол 6 м², длина завода 10 - 0,8 = 9,2 м.
BATH = room("r001", (1000, -4000, 3000, -1000), "С/У")
LAUNDRY = room("r002", (4000, -3000, 6000, -1000), "Постирочная")
KITCHEN = room("r003", (7000, -6000, 12000, -1000), "Кухня-столовая")
ZONE = room(
    "r004", (7000, -3000, 9000, -1000), "Кухонная зона", kind="kitchen_zone", zone_label_m2=4
)
SHOP = room("r005", (13000, -4000, 15000, -1000), "Горячий цех", section_title="Арендатор 1")
STRANGE = room("r006", (16000, -4000, 18000, -1000), "Хамам")
CORRIDOR = room("r007", (1000, -9000, 6000, -7000), "Коридор")


def mark(
    label: str,
    name: str,
    at: tuple[float, float] = (2000, -2000),
    section: str = "Квартира 1",
    reason: str = "not_closed",
) -> dict[str, Any]:
    """Марка, для которой движок не нашёл замкнутой грани."""
    return {
        "mark": label,
        "name": name,
        "section_title": section,
        "expl_area_m2": 6.0,
        "mark_mm": list(at),
        "reason": reason,
    }


def skip(of: dict[str, Any], **extra: Any) -> CadWetRoomDecision:
    """«Не считать» марку такой, какой её видели."""
    norm = mm_to_norm((of["mark_mm"][0], of["mark_mm"][1]), FRAME)
    auto_class = classify(of["name"]).room_class
    return CadWetRoomDecision(
        **{
            "id": uuid.uuid4(),
            "x_norm": norm.x,
            "y_norm": norm.y,
            "source": "mark",
            "room_kind": "mark",
            "decision": "excluded",
            "mark": of["mark"],
            "name": of["name"],
            "room_class": auto_class,
            "auto_class": auto_class,
            "reasons": [],
            **extra,
        }
    )


def expl(
    label: str, name: str, area: float | None = 3.25, section: str = "Квартира 1"
) -> dict[str, Any]:
    """Строка экспликации, для которой на плане нет подписи помещения."""
    return {"mark": label, "name": name, "section_title": section, "expl_area_m2": area}


def skip_expl(of: dict[str, Any], **extra: Any) -> CadWetRoomDecision:
    """«Не считать» помещение экспликации: места на листе у решения нет."""
    auto_class = classify(of["name"]).room_class
    return CadWetRoomDecision(
        **{
            "id": uuid.uuid4(),
            "source": "explication",
            "room_kind": "explication",
            "decision": "excluded",
            "mark": of["mark"],
            "name": of["name"],
            "room_class": auto_class,
            "auto_class": auto_class,
            "expl_area_m2": of["expl_area_m2"],
            "reasons": [],
            **extra,
        }
    )


def link(at: tuple[float, float]) -> dict[str, float]:
    """Привязка ручного контура к марке."""
    norm = mm_to_norm(at, FRAME)
    return {"linked_x_norm": norm.x, "linked_y_norm": norm.y}


def block(*items: dict[str, Any], status: str = "ok", **extra: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "status": status,
        "message": "",
        "marks_total": len(items),
        "items": list(items),
        "marks_unplaced": [],
        **extra,
    }


def template(**extra: Any) -> CadWaterproofingTemplateRead:
    return CadWaterproofingTemplateRead.model_validate(
        {
            "id": uuid.uuid4(),
            "project_id": KEY.project_id,
            "scope": "rooms",
            "thickness_mm": None,
            "created_at": NOW,
            "updated_at": NOW,
            **MEMBRANE,
            **extra,
        }
    )


def decision(of: dict[str, Any], kind: str = "accepted", **extra: Any) -> CadWetRoomDecision:
    """Решение по помещению таким, каким его видели: класс, площадь и длина завода из `of`."""
    seen = WallsRoom.model_validate(of)
    norm = mm_to_norm(seen.mark_mm, FRAME)
    length = geometry.upstand_length_mm(seen)
    auto_class = classify(seen.name, seen.kind).room_class
    owner = guess_owner(seen.name, seen.section_title)
    return CadWetRoomDecision(
        **{
            "id": uuid.uuid4(),
            "x_norm": norm.x,
            "y_norm": norm.y,
            "source": "engine",
            "room_kind": seen.kind,
            "decision": kind,
            "mark": seen.mark,
            "name": seen.name,
            "room_class": auto_class,
            "owner": owner,
            "auto_class": auto_class,
            "auto_owner": owner,
            "area_mm2": round(seen.area_mm2),
            "upstand_length_mm": None if length is None else round(length),
            "reasons": sorted(seen.reasons),
            "outline": views.norm_rings([seen.shell, *seen.holes], FRAME),
            "template_id": None,
            **extra,
        }
    )


def manual(
    box: tuple[float, float, float, float],
    edges: Sequence[dict[str, int | str]] = (),
    **extra: Any,
) -> CadWetRoomDecision:
    points = [mm_to_norm((x, y), FRAME) for x, y in rect(*box)]
    contour = [[point.x, point.y] for point in points]
    measure = geometry.measure_contour(
        contour, [CadWetManualEdge.model_validate(edge) for edge in edges], FRAME
    )
    return CadWetRoomDecision(
        **{
            "id": uuid.uuid4(),
            "x_norm": 0.5,
            "y_norm": 0.5,
            "source": "manual",
            "room_kind": "manual",
            "decision": "accepted",
            "mark": "т-0",
            "name": "С/У",
            "room_class": "bathroom",
            "owner": "apartment",
            "auto_class": "bathroom",
            "auto_owner": "apartment",
            "area_mm2": round(measure.area_mm2),
            "upstand_length_mm": round(measure.upstand_length_mm or 0),
            "reasons": [],
            "template_id": None,
            "contour": contour,
            "edges": list(edges),
            **extra,
        }
    )


def sheet_of(
    rooms: dict[str, Any] | None,
    decisions: Sequence[CadWetRoomDecision] = (),
    templates: Sequence[CadWaterproofingTemplateRead] = (),
    *,
    frame: FinishFrame | None = FRAME,
    other_views: Sequence[CadWetRoomDecision] = (),
    floor_plan: bool = False,
) -> CadWetSheetRead:
    return build_wet_sheet(
        key=KEY,
        rooms=None if rooms is None else WallsRooms.model_validate(rooms),
        frame=frame,
        decisions=decisions,
        templates=templates,
        walls_sha256="a" * 64,
        other_views=other_views,
        floor_plan=floor_plan,
    )


def codes(sheet: CadWetSheetRead) -> dict[str, list[str]]:
    return {warning.code: warning.room_ids for warning in sheet.warnings}
