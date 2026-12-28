"""Синтетический этаж для сверки монолита АР и КР: один и тот же план с двух сторон."""

from __future__ import annotations

import uuid
from typing import Any

from app.contracts.cad_monolith import MonolithPagesFile
from app.models import DocumentRevision, Job
from app.services import axes_proof, monolith_kr_views
from app.services.model_sheets import normalize_label
from app.services.monolith_compare import ArSheet
from app.services.monolith_pairs import ArFloor, KrView

Point = tuple[float, float]
Box = tuple[float, float, float, float]

KR = uuid.UUID(int=2)
# Масштаб листа КР: 100 мм в пункте. Все размеры плана ниже - мм, Y вверх.
MM_PER_PT = 100.0
X_AXES = {"3.1": 0.0, "3.2": 8000.0, "3.3": 16000.0, "3.4": 24000.0}
Y_AXES = {"3.А": 0.0, "3.Б": 8000.0, "3.В": 16000.0}
PLATE: Box = (-500, -500, 24500, 16500)
# Наружные стены, колонны и узел лифтов 4 × 3 м со стенами 200 мм.
WALLS: tuple[Box, ...] = (
    (0, 0, 24000, 200),
    (0, 15800, 24000, 16000),
    (0, 200, 200, 15800),
    (23800, 200, 24000, 15800),
    (7800, 7800, 8200, 8200),
)
CORE: tuple[Box, ...] = (
    (14000, 6000, 18000, 6200),
    (14000, 8800, 18000, 9000),
    (14000, 6200, 14200, 8800),
    (17800, 6200, 18000, 8800),
    (15900, 6200, 16100, 8800),
)


def shifted(boxes: tuple[Box, ...], dx: float, dy: float = 0.0) -> tuple[Box, ...]:
    return tuple((a + dx, b + dy, c + dx, d + dy) for a, b, c, d in boxes)


def ring(box: Box) -> list[Point]:
    x0, y0, x1, y1 = box
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def ar_sheet(
    walls: tuple[Box, ...] = WALLS + CORE,
    *,
    key: str = "ar",
    masonry: tuple[Box, ...] = (),
    slab: Box | None = PLATE,
    slab_mm: int | None = 200,
    confirmed: bool | None = True,
    axes: tuple[dict[str, float], dict[str, float]] = (X_AXES, Y_AXES),
) -> ArSheet:
    """План АР; `confirmed=None` - прежний прогон без признака у осей."""
    flag = confirmed is True
    return ArSheet(
        key,
        tuple([ring(box)] for box in walls),
        tuple([ring(box)] for box in masonry),
        None if slab is None else ([ring(slab)],),
        slab_mm,
        (
            *(
                axes_proof.Line(normalize_label(name), (x, 0.0), (x, 1.0), flag)
                for name, x in axes[0].items()
            ),
            *(
                axes_proof.Line(normalize_label(name), (0.0, y), (1.0, y), flag)
                for name, y in axes[1].items()
            ),
        ),
        confirmed is not None,
    )


def ar_floor(sheet: ArSheet | None = None, **changes: Any) -> ArFloor:
    fields: dict[str, Any] = {
        "key": "f1",
        "group_key": "a",
        "group_label": "Секция А",
        "label": "5 эт.",
        "number": 5,
        "level_mm": 12100,
        "revision_id": uuid.UUID(int=1),
        "page": 7,
        "typical": False,
        "axes_confirmed": True,
        "dated": (2026, 11),
        "sheet": sheet or ar_sheet(),
    }
    return ArFloor(**(fields | changes))


def _pt(box: Box) -> list[list[float]]:
    points = [[x / MM_PER_PT + 500, 500 - y / MM_PER_PT] for x, y in ring(box)]
    return [*points, points[0]]


def kr_page(
    number: int = 70,
    uprights: tuple[Box, ...] = WALLS + CORE,
    *,
    plate: Box | None = PLATE,
    plate_mm: int | None = 200,
    levels: tuple[int, ...] = (12000,),
    floors: tuple[int, ...] = (5,),
    confirmed: bool = True,
    axes: tuple[dict[str, float], dict[str, float]] = (X_AXES, Y_AXES),
    title: str | None = "План несущих конструкций",
) -> dict[str, Any]:
    """Лист КР в формате движка: оси и маски в пунктах страницы, Y вниз."""
    grid = {
        "x_pt": {name: x / MM_PER_PT + 500 for name, x in axes[0].items()},
        "y_pt": {name: 500 - y / MM_PER_PT for name, y in axes[1].items()},
    }
    elements = [
        {"id": f"v{i}", "class": "wall", "polygons_pt": [[_pt(box)]], "details": {}}
        for i, box in enumerate(uprights)
    ]
    if plate is not None:
        elements.append({"id": "s1", "class": "slab", "polygons_pt": [[_pt(plate)]], "details": {}})
    region = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "axes": grid,
        "building_axes": {},
        "line_confirmed_marks": [*axes[0], *axes[1]] if confirmed else [],
    }
    return {
        "page": number,
        "status": "ok",
        "sheet": {"kind": "combined"},
        "scale": {"confirmed": True, "mm_per_pt": MM_PER_PT},
        "axes": grid,
        "elements": elements,
        "diagnostics": {
            "page_size_pt": [1000.0, 1000.0],
            "region_candidates": [region],
            "plan_views": {
                "views": [
                    {
                        "roi": None,
                        "title": title,
                        "tops_mm": list(levels),
                        "floors": list(floors),
                        "plates": {"s1": {"mm": plate_mm, "top_mm": levels[0] if levels else None}},
                    }
                ]
            },
        },
    }


def pages_file(*pages: dict[str, Any]) -> MonolithPagesFile:
    return MonolithPagesFile.model_validate({"generator_version": "test", "pages": list(pages)})


def kr_views(
    *pages: dict[str, Any],
    status: str = "ready",
    dated: tuple[int, int] | None = (2026, 11),
    lines: dict[int, tuple[axes_proof.Line, ...]] | None = None,
    captions: dict[int, monolith_kr_views.SheetCaption] | None = None,
) -> list[KrView]:
    document = pages_file(*pages)
    numbers = frozenset(page.page for page in document.pages)
    revision = DocumentRevision(
        id=KR, document_id=KR, source_filename="КР2.pdf", source_sha256="b" * 64
    )
    volume = monolith_kr_views.KrVolume(
        revision,
        Job(),
        "b" * 64,
        tuple(sorted(numbers)),
        dict.fromkeys(numbers, status),
        numbers,
        numbers,
    )
    dates = {} if dated is None else {(KR, number): dated for number in numbers}
    return monolith_kr_views.kr_views(
        volume,
        document.pages,
        lines or {},
        dates,
        {(KR, number): caption for number, caption in (captions or {}).items()},
    )
