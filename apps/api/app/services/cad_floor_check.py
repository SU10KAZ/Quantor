"""Проверка двух сечений сборки КР в общей системе координат корпуса."""

import asyncio
import json
import math
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import (
    CadFloorCheckLayer,
    CadFloorCheckRead,
    CadFloorGapRead,
    CadGapAxesRead,
    CadSectionCheckRead,
)
from app.contracts.cad_monolith import MonolithSectionFile
from app.contracts.cad_slab_preview import CadMaskSourceRead, CadSlabFloorRead, CadSlabPreviewRead
from app.services.cad_floor_text import is_floor_plan
from app.services.cad_mask_site import PlanCheck, Projection, compare_plan_axes

# Разность считаем в метрах до перевода на PDF. Пересекающиеся стены и ядра
# объединяем, а выход за контур (включая отверстия) считаем по исходным элементам.
_CHECK = text("""
WITH raw AS MATERIALIZED (
    SELECT kind, ST_SetSRID(ST_GeomFromGeoJSON(geom), 0) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb)) AS s(kind text, geom jsonb)
), valid AS MATERIALIZED (
    SELECT * FROM raw WHERE ST_IsValid(g) AND ST_Area(g) > 0
), duplicates AS (
    SELECT ST_AsBinary(ST_Normalize(g)) AS shape FROM valid WHERE kind='vertical'
    GROUP BY 1 HAVING count(*) > 1
), masks AS MATERIALIZED (
    SELECT ST_Union(g) FILTER (WHERE kind = 'slab') AS s,
           ST_Union(g) FILTER (WHERE kind = 'next_slab') AS t,
           ST_Union(g) FILTER (WHERE kind = 'vertical') AS v,
           ST_Union(g) FILTER (WHERE kind = 'next_vertical') AS w
    FROM valid HAVING count(*) = (SELECT count(*) FROM raw)
), layers AS (
    SELECT k, ST_CollectionExtract(shape, 3) AS g
    FROM masks, LATERAL (VALUES
        ('slab', s), ('vertical', v), ('slab_delta', ST_SymDifference(s,t)),
        ('only_here', ST_Difference(v,w)), ('only_there', ST_Difference(w,v)),
        ('outside', ST_Difference(v,s)),
        ('duplicate', (SELECT ST_Union(ST_GeomFromWKB(shape)) FROM duplicates))
    ) AS layer(k, shape)
    WHERE shape IS NOT NULL
), framed AS (
    SELECT k, g, ST_MakeEnvelope(:left, :bottom, :right, :top, 0) AS frame FROM layers
), projected AS MATERIALIZED (
    -- После affine очень узкие клинья разности могут схлопнуться. Все
    -- топологические операции выполняем до нормализации, в исходных метрах.
    SELECT k, ST_Area(g) AS area, NOT ST_IsEmpty(g) AND NOT (g @ frame) AS clipped,
           CASE WHEN g @ frame OR ST_IsEmpty(g) THEN g
                ELSE ST_CollectionExtract(ST_Intersection(g,frame),3) END AS visible
    FROM framed
), outlines AS MATERIALIZED (
    -- Объединение внешних колец учитывает и островки внутри вырезов.
    SELECT kind, ST_Union(ST_MakePolygon(ST_ExteriorRing(g))) AS shell
    FROM valid WHERE kind IN ('slab', 'next_slab') GROUP BY kind
), stats AS MATERIALIZED (
    SELECT ST_Area(ST_Intersection(s,t)) / NULLIF(ST_Area(ST_Union(s,t)),0) AS slab_iou,
           ST_Area(ST_Difference(s,(SELECT shell FROM outlines WHERE kind='next_slab')))
           + ST_Area(ST_Difference(t,(SELECT shell FROM outlines WHERE kind='slab')))
           AS outer_delta,
           ST_Area(ST_Intersection(v,w)) / NULLIF(ST_Area(ST_Union(v,w)),0) AS vertical_iou,
           CASE WHEN v IS NOT NULL THEN (
               SELECT count(*) FROM valid WHERE kind='vertical' AND NOT ST_CoveredBy(g,s)
           ) END AS outside_count
    FROM masks
)
SELECT k, area, clipped,
        ST_AsGeoJSON(ST_Affine(ST_Multi(visible), :sx, :xy, :yx, :sy, :tx, :ty),12) AS geo,
       stats.*
FROM projected CROSS JOIN stats
""")


def _shapes(data: CadSlabPreviewRead, view: str, other: str | None) -> str:
    shapes = []
    for prefix, key in [("", view), ("next_", other)]:
        if not key:
            continue
        for part in data.shapes_m[key]:
            shapes.append(
                {"kind": prefix + "slab", "geom": {"type": "Polygon", "coordinates": part}}
            )
        for element in data.verticals_m.get(key, []):
            shapes.append(
                {
                    "kind": prefix + "vertical",
                    "geom": {"type": "MultiPolygon", "coordinates": element.polygons_m},
                }
            )
    return json.dumps(shapes, allow_nan=False, separators=(",", ":"))


def _between(
    section: MonolithSectionFile, lo: CadSlabFloorRead | None, hi: CadSlabFloorRead | None
) -> int | None:
    # Только единственная пара в тех же двух столбцах между опорами.
    # Не ищем ближайшее число и не заполняем разрыв интерполяцией.
    labels = section.labels
    if (
        not lo
        or not hi
        or any(
            r.section_page not in (None, section.page) or len(labels.get(r.top_mm, [])) != 2
            for r in (lo, hi)
        )
    ):
        return None
    band = [h for h in labels if lo.top_mm < h < hi.top_mm]
    if len(band) != 1 or len(labels[band[0]]) != 2:
        return None
    z = band[0]
    if not all(
        upper[3] < mid[1] < mid[3] < lower[1]
        and max(upper[0], mid[0], lower[0]) < min(upper[2], mid[2], lower[2])
        for upper, mid, lower in zip(labels[hi.top_mm], labels[z], labels[lo.top_mm], strict=True)
    ):
        return None
    return z


def missing_floors(
    data: CadSlabPreviewRead,
    source: CadMaskSourceRead,
    row: CadSlabFloorRead,
    section: MonolithSectionFile | None,
    checks: dict[str, PlanCheck],
) -> list[CadFloorGapRead]:
    levels = {r.floor: r for r in data.floors if r.grid == row.grid}
    gaps = []
    for floor in (row.floor - 1, row.floor + 1):
        if floor in levels:
            continue
        plans = [
            s
            for s in source.sheets
            if s.building_keys == [row.grid]
            and is_floor_plan(s.title, row.grid, floor)
            and any(key.split(".")[0] == str(s.page_index) for key in data.excluded)
        ]
        page = plans[0].page_index if len(plans) == 1 else None
        lo, hi = levels.get(floor - 1), levels.get(floor + 1)
        # У края сборки сообщаем только о явно названном исключённом плане.
        if page is None and (not lo or not hi):
            continue
        reasons = [
            reason
            for key, items in data.excluded.items()
            if key.split(".")[0] == str(page)
            for reason in items
        ]
        views = [v for k, v in checks.items() if k.startswith(f"{page}.") and v.grid == row.grid]
        plan = views[0] if len(views) == 1 else None
        axes = []
        if plan:
            reasons.extend(plan.warnings)
            compared: set[str] = set()
            for other in (lo, hi):
                if other is None or other.view not in checks or other.view in compared:
                    continue
                compared.add(other.view)
                match = compare_plan_axes(plan, checks[other.view])
                if match:
                    axes.append(
                        CadGapAxesRead(
                            floor=other.floor,
                            view=other.view,
                            common_axes=match[0],
                            residual_mm=match[1],
                        )
                    )
        z = _between(section, lo, hi) if section else None
        gaps.append(
            CadFloorGapRead(
                floor=floor,
                plan_page=page,
                reasons=list(dict.fromkeys(reasons)),
                thickness_mm=plan.thickness_mm if plan else [],
                plan_top_mm=plan.tops.get(floor) if plan else None,
                axes=axes,
                section_top_mm=z,
                labels_norm=section.labels[z] if section and z is not None else [],
            )
        )
    return gaps


def section_check(
    section: MonolithSectionFile | None,
    levels: dict[int, CadSlabFloorRead],
    row: CadSlabFloorRead,
    neighbor: CadSlabFloorRead | None,
) -> CadSectionCheckRead | None:
    if not section or section.page in {int(r.view.split(".")[0]) for r in levels.values()}:
        return None
    if row.section_page is not None and row.section_page != section.page:
        return None
    labels = section.labels
    z = row.top_mm
    result = CadSectionCheckRead(
        page=section.page,
        status="unresolved",
        observed_mm=None,
        delta_mm=None,
        labels_norm=[],
        interval_mm=None,
    )
    if z in labels:
        result.status = "single" if len(labels[z]) == 1 else "paired"
        # Отметка уже взята из этого разреза или проверена по нему в срезе.
        if row.section_page is not None or row.level_source == "section":
            result.status = "source"
    else:
        observed = _between(section, levels.get(row.floor - 1), levels.get(row.floor + 1))
        if observed is None:
            return result
        z = observed
        result.status = "mismatch"
    result.labels_norm = labels[z]
    result.observed_mm = z
    result.delta_mm = z - row.top_mm
    if neighbor and len(labels[z]) == len(labels.get(neighbor.top_mm, [])) == 2:
        result.interval_mm = abs(z - neighbor.top_mm)
    return result


async def check(
    session: AsyncSession,
    data: CadSlabPreviewRead,
    projections: dict[str, Projection],
    grid: str,
    floor: int,
    direction: Literal[-1, 1],
) -> CadFloorCheckRead:
    levels = {r.floor: r for r in data.floors if r.grid == grid}
    row = levels.get(floor)
    if not row or row.view not in projections or not data.shapes_m.get(row.view):
        raise ValueError("Нет проверенной привязки плана")
    neighbor = levels.get(floor + direction)
    other = neighbor.view if neighbor and neighbor.view != row.view else None
    projection = projections[row.view]
    width, height = (n * projection.mm_per_pt for n in projection.size_pt)
    dx, dy = projection.offset_mm
    if min(width, height) <= 0 or not all(map(math.isfinite, (width, height, dx, dy))):
        raise ValueError("Нет рамки PDF")
    if not await session.scalar(text("SELECT 1 FROM pg_extension WHERE extname='postgis'")):
        raise ValueError("Для контроля сборки требуется PostGIS")
    # Сначала нормализуем в базисе сетки, затем возвращаемся в видимый PDF.
    # Для поворота +90° это (1-y, x), для -90° — (y, 1-x).
    sx, sy, tx, ty = 1000 / width, -1000 / height, -dx / width, dy / height
    xy = yx = 0.0
    if projection.pdf_turn == 90:
        sx, xy, yx, sy, tx, ty = 0.0, -sy, sx, 0.0, 1 - ty, tx
    elif projection.pdf_turn == -90:
        sx, xy, yx, sy, tx, ty = 0.0, sy, -sx, 0.0, ty, 1 - tx
    result = await session.execute(
        _CHECK,
        {
            "shapes": await asyncio.to_thread(_shapes, data, row.view, other),
            "left": dx / 1000,
            "bottom": (dy - height) / 1000,
            "right": (dx + width) / 1000,
            "top": dy / 1000,
            "sx": sx,
            "sy": sy,
            "xy": xy,
            "yx": yx,
            "tx": tx,
            "ty": ty,
        },
    )
    rows = result.all()
    if not rows:
        raise ValueError("Недопустимая геометрия сечения")
    stats = rows[0]
    outer = holes = None
    if other and stats.outer_delta is not None:
        # Всё, что осталось внутри обоих наружных контуров, относится к вырезам.
        total = next(r.area for r in rows if r.k == "slab_delta")
        if stats.outer_delta > total + 1e-7:
            raise ValueError("Разность плит не согласуется с внешними контурами")
        outer = min(stats.outer_delta, total)
        holes = total - outer
    return CadFloorCheckRead(
        revision_id=data.revision_id,
        inputs_sha256=data.inputs_sha256,
        accepted=False,
        current=row,
        section=section_check(projection.section, levels, row, neighbor),
        neighbor=neighbor,
        comparison="independent_view" if other else "repeated_view" if neighbor else "no_neighbor",
        common_axes=projection.common_axes,
        residual_mm=projection.residual_mm,
        slab_iou=stats.slab_iou,
        slab_outer_delta_m2=outer,
        slab_holes_delta_m2=holes,
        vertical_iou=stats.vertical_iou,
        vertical_count=len(data.verticals_m.get(row.view, [])),
        outside_count=stats.outside_count,
        layers=[
            CadFloorCheckLayer(
                kind=r.k,
                area_m2=r.area,
                clipped=r.clipped,
                polygons_norm=json.loads(r.geo)["coordinates"],
            )
            for r in rows
        ],
    )
