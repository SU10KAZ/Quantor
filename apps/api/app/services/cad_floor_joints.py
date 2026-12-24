"""Условные призмы между смежными плитами одного корпуса. Только для проверки."""

import asyncio
import json
import math
from collections.abc import Iterable
from itertools import pairwise

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_slab_preview import (
    CadFloorJointRead,
    CadJointScenarioRead,
    CadSlabPreviewRead,
)
from app.services import cad_floor_contact
from app.services.cad_mask_import import MaskSet
from app.services.cad_mask_site import VERTICAL_CLASSES, visual

# Только вычисление над параметрами: геометрия в метрах, без таблиц и перепроекции.
# Вертикали объединяем, пересекающиеся капители или выход за плиту — отказ.
_SECTIONS = text("""
WITH shapes AS MATERIALIZED (
    SELECT k, kind, depth, ST_SetSRID(ST_GeomFromGeoJSON(geom), 0) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb))
         AS s(k text, kind text, depth integer, geom jsonb)
), valid AS MATERIALIZED (
    SELECT * FROM shapes WHERE ST_IsValid(g) AND ST_Area(g) > 0
), sections AS MATERIALIZED (
    SELECT k, ST_Union(g) AS g FROM valid WHERE kind = 'vertical' GROUP BY k
), caps AS MATERIALIZED (
    SELECT k, depth, g FROM valid WHERE kind = 'capital'
), additions AS (
    SELECT c.k, sum(ST_Area(c.g) * c.depth) / 1000 AS extra,
           sum(ST_Area(c.g)) - ST_Area(ST_Union(c.g)) AS shared,
           sum(ST_Area(ST_Difference(c.g, s.g))) AS outside
    FROM caps c JOIN valid s ON s.k = c.k AND s.kind = 'slab' GROUP BY c.k
), pairs AS (
    SELECT * FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS p(lo text, hi text)
)
SELECT p.lo, p.hi, ST_Area(v.g) AS area, a.extra, a.shared, a.outside,
       (SELECT sum(ST_Area(ST_Intersection(v.g, c.g)) * c.depth) / 1000
        FROM caps c WHERE c.k = p.hi AND c.g && v.g) AS overlap
FROM pairs p LEFT JOIN sections v ON v.k = p.lo LEFT JOIN additions a ON a.k = p.hi
WHERE (SELECT count(*) FROM valid) = (SELECT count(*) FROM shapes)
""")


def _geometry(bundle: MaskSet, preview: CadSlabPreviewRead) -> str:
    slabs = bundle.slabs
    if slabs is None or bundle.snapshot != preview.snapshot_sha256:
        raise ValueError("Нет среза плит")
    shapes: list[dict[str, object]] = []
    for slab_key, parts in preview.shapes_m.items():
        shapes.append(
            {"k": slab_key, "kind": "slab", "geom": {"type": "MultiPolygon", "coordinates": parts}}
        )
    depths: dict[str, int] = {}
    included = {int(k.split(".")[0]) for k in preview.shapes_m}
    for page in bundle.document.pages:
        if page.page not in included:
            continue
        diag = page.diagnostics
        w, h = diag.page_size_pt
        for el in page.elements:
            if el.element_class not in VERTICAL_CLASSES and el.element_class != "capital":
                continue
            if el.element_class in VERTICAL_CLASSES and el.outside_grid:
                continue
            key = el.details.get("view")
            if not isinstance(key, str) or key not in slabs.views:
                raise ValueError("Нет связи с видом")
            if key not in preview.shapes_m:
                continue
            view = slabs.views[key]
            if (
                not key.startswith(f"{page.page}.")
                or el.details.get("mask_sha256") != view.mask_sha256
            ):
                raise ValueError("Другая маска вида")
            depth = 0
            if el.element_class == "capital":
                mm = el.details.get("mm")
                evidence = el.details.get("evidence")
                if (
                    not isinstance(mm, int)
                    or not view.thickness_mm[0] < mm <= 100000
                    or not isinstance(evidence, dict)
                    or evidence.get("mm") != mm
                    or evidence.get("status")
                    != ("open" if el.details.get("recovered") else "capital")
                ):
                    raise ValueError("Не подтверждена полная толщина капители")
                depth = mm - view.thickness_mm[0]
                depths[key] = max(depths.get(key, 0), depth)
            parts = [
                [
                    [view.point_m(*visual(x, y, w, h, diag.rotation)) for x, y in ring]
                    for ring in part
                ]
                for part in el.polygons_pt
            ]
            shapes.append(
                {
                    "k": key,
                    "kind": "capital" if depth else "vertical",
                    "depth": depth,
                    "geom": {"type": "MultiPolygon", "coordinates": parts},
                }
            )
    for lo, hi in pairwise(preview.floors):
        if lo.grid == hi.grid and hi.top_mm - hi.thickness_mm - depths.get(hi.view, 0) < lo.top_mm:
            raise ValueError("Капитель пересекла нижнюю плиту")
    return json.dumps(shapes, allow_nan=False, separators=(",", ":"))


def _total(values: Iterable[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return math.fsum(known) if known else None


async def calculate(
    session: AsyncSession, bundle: MaskSet, preview: CadSlabPreviewRead
) -> CadJointScenarioRead | None:
    counts = {key: [0, 0, 0] for key in preview.shapes_m}
    for page in bundle.document.pages:
        for el in page.elements:
            key = el.details.get("view")
            if not isinstance(key, str) or key not in counts:
                continue
            if el.element_class == "capital":
                counts[key][0] += 1
                counts[key][1] += int(bool(el.details.get("recovered")))
            elif el.element_class in VERTICAL_CLASSES and not el.outside_grid:
                counts[key][2] += 1
    if not any(c or v for c, _, v in counts.values()):
        return None
    shapes = await asyncio.to_thread(_geometry, bundle, preview)
    return await _intervals(session, preview, counts, shapes, gross_only=False)


async def automatic_prisms(
    session: AsyncSession, preview: CadSlabPreviewRead
) -> CadJointScenarioRead | None:
    """Без масок капителей на верхнем плане известна только призма до вычета."""
    await cad_floor_contact.check(session, preview)
    counts = {key: [0, 0, len(preview.verticals_m.get(key, []))] for key in preview.shapes_m}
    if not any(f.vertical_top_mm is not None and counts[f.view][2] for f in preview.floors):
        return None
    shapes = [
        {
            "k": key,
            "kind": "vertical",
            "geom": {"type": "MultiPolygon", "coordinates": el.polygons_m},
        }
        for key in counts
        for el in preview.verticals_m.get(key, [])
    ]
    raw = await asyncio.to_thread(json.dumps, shapes, allow_nan=False, separators=(",", ":"))
    return await _intervals(session, preview, counts, raw, gross_only=True)


async def _intervals(
    session: AsyncSession,
    preview: CadSlabPreviewRead,
    counts: dict[str, list[int]],
    shapes: str,
    *,
    gross_only: bool,
) -> CadJointScenarioRead | None:
    levels = {(f.grid, f.floor): f for f in preview.floors}
    pairs = {(k, k) for k in preview.shapes_m}
    for f in preview.floors:
        if upper := levels.get((f.grid, f.floor + 1)):
            pairs.add((f.view, upper.view))
    if not await session.scalar(text("SELECT 1 FROM pg_extension WHERE extname='postgis'")):
        return None
    result = await session.execute(
        _SECTIONS, {"shapes": shapes, "pairs": json.dumps([{"lo": a, "hi": b} for a, b in pairs])}
    )
    sections = {(r.lo, r.hi): r for r in result}
    if sections.keys() != pairs or any(
        (r.shared or 0) > 1e-7 or (r.outside or 0) > 1e-7 for r in sections.values()
    ):
        if gross_only:
            # Невалидное сечение не обнуляет отдельный расчёт плит.
            return None
        raise ValueError("Проверьте контуры или пересечения капителей")
    rows = []
    for f in preview.floors:
        upper = levels.get((f.grid, f.floor + 1))
        if gross_only and upper and f.vertical_top_mm != upper.top_mm - upper.thickness_mm:
            upper = None
        own = sections[f.view, f.view]
        gap = gross = overlap = net = other = None
        if upper:
            gap = upper.top_mm - upper.thickness_mm - f.top_mm
            pair = sections[f.view, upper.view]
            if pair.area is not None:
                gross = pair.area * gap / 1000
                if not gross_only:
                    overlap = pair.overlap or 0.0
                    net = gross - overlap
            alt = sections[upper.view, upper.view]
            if alt.area is not None and not gross_only:
                other = alt.area * gap / 1000 - (alt.overlap or 0.0)
        caps, recovered, verticals = counts[f.view]
        rows.append(
            CadFloorJointRead(
                grid=f.grid,
                floor=f.floor,
                view=f.view,
                capital_count=caps,
                recovered_count=recovered,
                capital_extra_m3=own.extra,
                upper_view=upper.view if upper else None,
                gap_mm=gap,
                vertical_count=verticals,
                gross_m3=gross,
                overlap_m3=overlap,
                vertical_net_m3=net,
                upper_net_m3=other,
            )
        )
    return CadJointScenarioRead(
        floors=rows,
        gross_m3=_total(r.gross_m3 for r in rows),
        gross_only=gross_only,
        capital_extra_m3=_total(r.capital_extra_m3 for r in rows),
        vertical_net_m3=_total(r.vertical_net_m3 for r in rows),
        overlap_m3=_total(r.overlap_m3 for r in rows),
        upper_net_m3=_total(r.upper_net_m3 for r in rows),
    )
