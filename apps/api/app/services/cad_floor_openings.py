"""Проверка кромок по PDF. Вариант на копии, без подгонки по соседним планам."""

import json
import math
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import CadFloorCheckRead
from app.contracts.cad_slab_preview import CadSlabPreviewRead
from app.services import cad_floor_check, cad_slab_preview
from app.services.cad_mask_site import Projection


class Edge(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    ring: int = Field(ge=1)
    edge: int = Field(ge=0)
    dimension: Literal[0, 1]
    position_pt: float = Field(ge=0)
    support: int = Field(ge=16, le=20)


class Evidence(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source: Literal["tiles", "vector", "mixed", "unknown", "unsupported"]
    edges: list[Edge] = Field(max_length=4096)
    confirmed: list[int] = Field(default_factory=list)
    islands: list[int] = Field(default_factory=list)


class Opening(BaseModel):
    ring: int
    before_m2: float
    after_m2: float
    boundary_norm: list[tuple[float, float]]


class Result(BaseModel):
    status: Literal["unchanged", "rejected", "review"] = "unchanged"
    evidence: Evidence
    changed: list[int] = Field(default_factory=list)
    delta_m2: float = 0
    outside_before_m2: float
    outside_after_m2: float | None = None
    iou_after: dict[str, float] = Field(default_factory=dict)
    intersections: list[Opening] = Field(default_factory=list)
    beyond_shell_m2: float = 0


_INTERSECTIONS = text("""
WITH shapes AS (
    SELECT kind, ST_GeomFromGeoJSON(geom) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb)) AS s(kind text, geom jsonb)
), walls AS (
    SELECT ST_Union(g) AS v FROM shapes WHERE kind='vertical'
), rings AS (
    SELECT r.path[1] AS n, r.geom AS g
    FROM shapes CROSS JOIN LATERAL ST_DumpRings(g) AS r WHERE kind='slab'
)
SELECT n, CASE WHEN n=0 THEN ST_Area(ST_Difference(v,g))
               ELSE ST_Area(ST_Intersection(v,g)) END AS area
FROM rings CROSS JOIN walls ORDER BY n
""")


async def _areas(session: AsyncSession, data: CadSlabPreviewRead, view: str) -> list[float]:
    result = await session.execute(
        _INTERSECTIONS, {"shapes": cad_floor_check._shapes(data, view, None)}
    )
    return [r.area for r in result]


# Геометрия уже в метрах корпуса. Новая пустота целиком внутри прежней,
# сокращение до 3%; хотя бы половина добавки пересекает маску вертикалей.
# Это фильтр пробной правки растровой обводки, не строительный допуск.
_FILTER = text("""
WITH shapes AS (
    SELECT kind, ST_GeomFromGeoJSON(geom) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb)) AS s(kind text, geom jsonb)
), walls AS (
    SELECT ST_Union(g) AS v FROM shapes WHERE kind='vertical'
), rings AS MATERIALIZED (
    SELECT n, ST_GeomFromGeoJSON(a) AS old, ST_GeomFromGeoJSON(b) AS new
    FROM jsonb_to_recordset(CAST(:rings AS jsonb)) AS r(n int, a jsonb, b jsonb)
), valid AS MATERIALIZED (
    SELECT * FROM rings WHERE ST_IsValid(new) AND ST_Area(new) >= ST_Area(old)*0.97
        AND ST_Area(new) < ST_Area(old)
)
SELECT n FROM valid CROSS JOIN walls WHERE ST_CoveredBy(new,old)
    AND ST_Area(ST_Intersection(ST_Difference(old,new),v)) >= (ST_Area(old)-ST_Area(new))/2
ORDER BY n
""")


def _move(
    ring: cad_slab_preview.Ring, edges: list[Edge], frame: Projection, rotation: int
) -> cad_slab_preview.Ring:
    if rotation not in (0, 90):
        raise ValueError("Неподдерживаемый поворот вида")
    points = list(ring[:-1])
    seen = set()
    for edge in edges:
        if edge.edge >= len(points) or edge.edge in seen:
            raise ValueError("Неоднозначная грань выреза")
        seen.add(edge.edge)
        # CAD возвращает координату в исходном PDF, до поворота листа.
        dim = 1 - edge.dimension if rotation else edge.dimension
        pt = frame.size_pt[0] - edge.position_pt if rotation and dim == 0 else edge.position_pt
        if not 0 <= pt <= frame.size_pt[dim]:
            raise ValueError("Грань за листом")
        coord = (frame.offset_mm[dim] + (1 if dim == 0 else -1) * pt * frame.mm_per_pt) / 1000
        for i in (edge.edge, (edge.edge + 1) % len(points)):
            if abs(ring[i][dim] - coord) * 1000 > 2 * frame.mm_per_pt + 1e-8:
                raise ValueError("Смещение грани более 2 pt")
            x, y = points[i]
            points[i] = (coord, y) if dim == 0 else (x, coord)
    return [*points, points[0]]


def _outside(check: CadFloorCheckRead) -> float:
    (area,) = (layer.area_m2 for layer in check.layers if layer.kind == "outside")
    return area


async def refine(
    session: AsyncSession,
    data: CadSlabPreviewRead,
    frames: dict[str, Projection],
    checks: list[CadFloorCheckRead],
    evidence: Evidence,
    rotation: int,
) -> tuple[Result, cad_slab_preview.Part]:
    row = checks[0].current
    (original,) = data.shapes_m[row.view]
    report = Result(evidence=evidence, outside_before_m2=_outside(checks[0]))
    frame = frames[row.view]
    dx, dy = frame.offset_mm
    width, height = (value * frame.mm_per_pt for value in frame.size_pt)
    areas = await _areas(session, data, row.view)
    if len(areas) != len(original) or abs(math.fsum(areas) - report.outside_before_m2) > 1e-7:
        raise ValueError("Разложение выходов не согласуется с внешним контуром")
    report.beyond_shell_m2 = areas[0]
    report.intersections = [
        Opening(
            ring=n,
            before_m2=area,
            after_m2=area,
            boundary_norm=[
                ((1000 * x - dx) / width, (dy - 1000 * y) / height) for x, y in original[n]
            ],
        )
        for n, area in enumerate(areas)
        if n
    ]
    if (
        not set(evidence.islands) <= set(evidence.confirmed) <= set(range(1, len(original)))
        or (evidence.source != "tiles" and evidence.edges)
        or (evidence.source != "vector" and evidence.confirmed)
    ):
        raise ValueError("Неверные свидетельства вырезов")
    if not evidence.edges:
        return report, original
    groups: dict[int, list[Edge]] = defaultdict(list)
    for edge in evidence.edges:
        if edge.ring >= len(original):
            raise ValueError("Нет такого выреза")
        groups[edge.ring].append(edge)
    proposed = {
        n: _move(original[n], group, frames[row.view], rotation) for n, group in groups.items()
    }
    rings = [
        {
            "n": n,
            "a": {"type": "Polygon", "coordinates": [original[n]]},
            "b": {"type": "Polygon", "coordinates": [ring]},
        }
        for n, ring in proposed.items()
    ]
    selected = list(
        await session.scalars(
            _FILTER,
            {
                "shapes": cad_floor_check._shapes(data, row.view, None),
                "rings": json.dumps(rings, allow_nan=False),
            },
        )
    )
    report.status = "rejected"
    if not selected:
        return report, original
    part = list(original)
    for n in selected:
        part[n] = proposed[n]
    delta = math.fsum(
        cad_slab_preview._area(original[n]) - cad_slab_preview._area(part[n]) for n in selected
    )
    if not 0 < delta <= row.area_m2 * 0.001:
        return report, original
    trial = data.model_copy(update={"shapes_m": {**data.shapes_m, row.view: [part]}})
    for before in checks:
        neighbor = before.neighbor
        if neighbor is None or before.slab_iou is None:
            return report, original
        direction: Literal[-1, 1] = -1 if neighbor.floor < row.floor else 1
        after = await cad_floor_check.check(session, trial, frames, row.grid, row.floor, direction)
        report.outside_after_m2 = _outside(after)
        if after.slab_iou is not None:
            report.iou_after[neighbor.view] = after.slab_iou
        if (
            after.slab_iou is None
            or after.slab_iou < before.slab_iou - 1e-10
            or report.outside_after_m2 >= report.outside_before_m2
            or before.outside_count is None
            or after.outside_count is None
            or after.outside_count > before.outside_count
        ):
            return report, original
    report.status = "review"
    corrected = await _areas(session, trial, row.view)
    for opening in report.intersections:
        opening.after_m2 = corrected[opening.ring]
    report.changed = selected
    report.delta_m2 = delta
    return report, part
