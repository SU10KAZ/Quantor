"""Контакт каждого следа с обеими плитами на уже совмещённых осях, в метрах."""

import asyncio
import json
from collections import Counter
from itertools import pairwise

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_slab_preview import (
    CadSlabFloorRead,
    CadSlabPreviewRead,
    CadVolumeAssemblyRead,
)
from app.services.cad_slab_preview import Part

# Как в site_audit, 25 мм — допуск выхода кромки. Само пересечение по
# площади обязательно и до буферизации: нельзя «закрыть» узкий вырез.
_CONTACTS = text("""
WITH raw AS MATERIALIZED (
    SELECT k, n, ST_SetSRID(ST_GeomFromGeoJSON(geom), 0) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb)) AS s(k text, n int, geom jsonb)
), valid AS MATERIALIZED (
    SELECT k, n, CASE WHEN ST_IsValid(g) AND ST_Area(g)>0 THEN g END AS g FROM raw
), plates AS MATERIALIZED (
    SELECT k, g, ST_Buffer(g, 0.025) AS allowed FROM valid WHERE n=0
), pairs AS (
    SELECT * FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS t(foot text, plate text)
), checks AS MATERIALIZED (
    SELECT t.foot, t.plate, v.n, CASE
        WHEN s.g IS NULL OR v.g IS NULL THEN 'invalid'
        WHEN ST_CoveredBy(v.g, s.g) THEN NULL
        WHEN NOT ST_Relate(v.g, s.g, 'T********') THEN 'detached'
        WHEN NOT ST_CoveredBy(v.g, s.allowed) THEN 'edge'
    END AS reason
    FROM pairs t
    LEFT JOIN plates s ON s.k=t.plate
    LEFT JOIN valid v ON v.k=t.foot AND v.n>0
)
SELECT DISTINCT ON (foot, plate) foot, plate, n, reason
FROM checks WHERE reason IS NOT NULL ORDER BY foot, plate, n
""")

_REASONS = {
    "invalid": "нет корректных контуров",
    "detached": "нет пересечения по площади",
    "edge": "выход за край или в вырез более 25 мм",
}


def _encode(
    pairs: set[tuple[str, str]], slabs: dict[str, list[Part]], feet: dict[str, list[Part]]
) -> str:
    shapes: list[dict[str, object]] = []
    for key in sorted({plate for _, plate in pairs}):
        if parts := slabs.get(key):
            shapes.append(
                {"k": key, "n": 0, "geom": {"type": "MultiPolygon", "coordinates": parts}}
            )
    for key in sorted({foot for foot, _ in pairs}):
        for n, part in enumerate(feet.get(key, []), 1):
            shapes.append({"k": key, "n": n, "geom": {"type": "Polygon", "coordinates": part}})
    return json.dumps(shapes, allow_nan=False, separators=(",", ":"))


async def check(session: AsyncSession, model: CadSlabPreviewRead | CadVolumeAssemblyRead) -> None:
    """Снимает только предложенные высоты. Типовой вид проверяется один раз."""
    await _check_intervals(session, model)
    if isinstance(model, CadSlabPreviewRead) and model.stairs:
        linked = {
            (lo.grid, lo.floor, lo.view, hi.top_mm)
            for lo, hi in pairwise(model.floors)
            if lo.vertical_top_mm is not None and not lo.contact_hold
        }
        model.stairs = [s for s in model.stairs if (s.grid, s.floor, s.view, s.top_mm) in linked]


async def _check_intervals(
    session: AsyncSession, model: CadSlabPreviewRead | CadVolumeAssemblyRead
) -> None:
    if isinstance(model, CadSlabPreviewRead):
        levels = model.floors
        slabs = model.shapes_m
        feet = {
            k: [p for v in group for p in v.polygons_m] for k, group in model.verticals_m.items()
        }
    else:
        levels = model.levels
        slabs = {k: v.geometry.slabs_m for k, v in model.views.items()}
        feet = {k: v.geometry.verticals_m for k, v in model.views.items()}
    intervals: list[tuple[CadSlabFloorRead, CadSlabFloorRead]] = []
    pairs: set[tuple[str, str]] = set()
    counts = Counter((row.grid, row.floor) for row in levels)
    for index, low in enumerate(levels):
        if low.vertical_top_mm is None:
            continue
        high = levels[index + 1] if index + 1 < len(levels) else None
        if (
            high is None
            or low.grid != high.grid
            or high.floor != low.floor + 1
            or counts[low.grid, low.floor] != 1
            or counts[high.grid, high.floor] != 1
            or low.vertical_top_mm <= low.top_mm
            or min(low.thickness_mm, high.thickness_mm) <= 0
            or low.vertical_top_mm != high.top_mm - high.thickness_mm
            or low.contact_hold
        ):
            low.vertical_top_mm = None
            low.contact_hold = low.contact_hold or "Нет согласованной пары соседних плит"
            continue
        intervals.append((low, high))
        pairs.update(((low.view, low.view), (low.view, high.view)))
    if not pairs:
        return
    if not await session.scalar(text("SELECT 1 FROM pg_extension WHERE extname='postgis'")):
        for low, _ in intervals:
            low.vertical_top_mm = None
            low.contact_hold = "Проверка опирания недоступна"
        return
    result = await session.execute(
        _CONTACTS,
        {
            "shapes": await asyncio.to_thread(_encode, pairs, slabs, feet),
            "pairs": json.dumps([{"foot": a, "plate": b} for a, b in sorted(pairs)]),
        },
    )
    failed = {(r.foot, r.plate): r for r in result}
    for low, high in intervals:
        for plate in (low, high):
            if issue := failed.get((low.view, plate.view)):
                trace = f", след {issue.n}" if issue.n else ""
                low.vertical_top_mm = None
                low.contact_hold = f"Плита этажа {plate.floor}{trace}: {_REASONS[issue.reason]}"
                break
