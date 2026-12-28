"""Синтетика подземной гидроизоляции: лист 100 на 100 м, точки - в метрах от левого верха."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import TypeAdapter

from app.contracts.cad_underground import (
    CadUndergroundPartRead,
    CadUndergroundRead,
    CadUndergroundSettings,
)
from app.contracts.cad_underground_params import PartParams
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead
from app.domain import VerificationState
from app.models import PageGeometry, ScaleCalibration
from app.services.cad_underground_measure import SheetKey, UndergroundPart
from app.services.cad_underground_sheet import build_underground
from app.services.cad_zones import PageScale

PARAMS: TypeAdapter[PartParams] = TypeAdapter(PartParams)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
PAGE_PT = 1000
SHEET: SheetKey = (uuid.UUID(int=1), 0)
OTHER: SheetKey = (uuid.UUID(int=1), 1)
TEMPLATE = uuid.UUID(int=7)
PROJECT = uuid.UUID(int=9)

Metres = tuple[float, float]


def page_scale(mm_per_pt: str = "100") -> PageScale:
    geometry = PageGeometry(
        sheet_id=uuid.uuid4(),
        display_width_pt=Decimal(PAGE_PT),
        display_height_pt=Decimal(PAGE_PT),
        pdf_rotation=0,
        geometry_fingerprint="c" * 64,
    )
    calibration = ScaleCalibration(
        id=uuid.uuid4(),
        sheet_id=geometry.sheet_id,
        mm_per_pt=Decimal(mm_per_pt),
        page_geometry_fingerprint="c" * 64,
        verification_state=VerificationState.VERIFIED,
    )
    return PageScale(geometry, calibration)


SCALE = page_scale()
SCALES: dict[SheetKey, PageScale] = {SHEET: SCALE}


def norm(points: Sequence[Metres], sheet_m: float = 100.0) -> tuple[Metres, ...]:
    return tuple((x / sheet_m, y / sheet_m) for x, y in points)


def box(x0: float, y0: float, x1: float, y1: float) -> list[Metres]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def marks(*pairs: tuple[float, float]) -> list[dict[str, float]]:
    """Отметки: расстояние вдоль участка, м, и высота, мм."""
    return [{"at_mm": at * 1000, "elevation_mm": value} for at, value in pairs]


def settings(**extra: Any) -> CadUndergroundSettings:
    """Ноль здания на 100 м, заведение 300 мм, верх плиты -4 м."""
    values = {"zero_abs_mm": 100_000, "raise_mm": 300, "slab_top_mm": -4000}
    return CadUndergroundSettings.model_validate(values | extra)


def part(
    params: Mapping[str, Any],
    points: Sequence[Metres] = (),
    *,
    sheet: SheetKey | None = SHEET,
    scale: PageScale = SCALE,
    sheet_m: float = 100.0,
    **extra: Any,
) -> UndergroundPart:
    calibration = scale.calibration
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": "Участок",
        "source_note": "разрез 1-1",
        "assumption": False,
        "decision": "accepted",
        "template_id": TEMPLATE,
        "sheet": sheet if points else None,
        "points": norm(points, sheet_m),
        "params": PARAMS.validate_python(dict(params)),
        "calibration_id": calibration.id if points and calibration is not None else None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    return UndergroundPart(**(values | extra))


def facade(ground: Sequence[tuple[float, float]] = ((0, 99_500),), **extra: Any) -> dict[str, Any]:
    return {"kind": "wall", "location": "facade", "ground": marks(*ground)} | extra


def yard(**extra: Any) -> dict[str, Any]:
    values = {"kind": "yard_wall", "deck": marks((0, -1500)), "ground": marks((0, 99_500))}
    return values | extra


def template(**extra: Any) -> CadWaterproofingTemplateRead:
    values = {"id": TEMPLATE, "project_id": PROJECT, "scope": "underground"}
    values |= {"name": "Мембрана", "work": "Гидроизоляция", "material": "мембрана тестовая"}
    values |= {"coats": 2, "thickness_mm": 8, "upstand_mm": None, "basis": "requirement"}
    values |= {"room_classes": [], "owners": [], "created_at": NOW, "updated_at": NOW}
    return CadWaterproofingTemplateRead.model_validate(values | extra)


def ledger(
    *parts: UndergroundPart,
    of: CadUndergroundSettings | None = None,
    scales: Mapping[SheetKey, PageScale] = SCALES,
    roof_upstands: Sequence[str] = (),
    templates: Sequence[CadWaterproofingTemplateRead] = (),
) -> CadUndergroundRead:
    return build_underground(
        project_id=PROJECT,
        settings=of or settings(),
        parts=parts,
        scales=scales,
        templates={item.id: item for item in templates or [template()]},
        roof_upstands=roof_upstands,
        sha256="a",
    )


def only(*args: Any, **kwargs: Any) -> CadUndergroundPartRead:
    """Единственная часть ведомости."""
    (found,) = ledger(*args, **kwargs).parts
    return found


def codes(sheet: CadUndergroundRead) -> set[str]:
    return {warning.code for warning in sheet.warnings}
