"""Отдельный 3D-слой с перепадом верха. Не входит в итоги однотолщинных плит."""

import json
import re
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import CadFloorGapRead
from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import CadSlabFloorRead, CadSlabPreviewRead
from app.models import Region, Sheet
from app.services import (
    cad_floor_axes,
    cad_floor_check,
    cad_floor_text,
    cad_mask_site,
    cad_slab_preview,
)

type _Unit = Annotated[float, Field(ge=0, le=1)]
type _Thickness = Annotated[int, Field(gt=0, le=10000)]


class Scan(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    tops_mm: tuple[int, int]
    thickness_mm: tuple[_Thickness, _Thickness]
    detail: str = Field(pattern=r"^\d{1,3}\.\d{1,3}$")
    ring_pt: cad_slab_preview.Ring = Field(max_length=8192)
    labels_norm: list[tuple[_Unit, _Unit]] = Field(min_length=4, max_length=4)
    local_labels: list[tuple[_Thickness, _Unit, _Unit]] = Field(max_length=1024)

    def bottom(self) -> int:
        a, b = self.tops_mm
        x, y = self.thickness_mm
        if x >= y or a - x != b - y:
            raise ValueError("Разные отметки низа или нет перепада")
        return a - x


def _quotes(body: str, scan: Scan) -> list[str]:
    # Не смешивать отметки соседних сечений и общий список Entities.
    name = re.escape(scan.detail)
    pattern = rf"\bсечение\s+{name}(?:\s*[-–—]\s*{name})?(?![\d.]|\s*[-–—]\s*\d)"
    expected = {*scan.tops_mm, scan.bottom()}
    result = []
    for sentence in re.split(r"(?<=\.)\s+|\n", cad_floor_text._PAGE.split(body, 1)[0]):
        if (
            not re.search(pattern, sentence, re.I)
            or "entities:" in sentence.lower()
            or len(re.findall(r"\bсечение\s+\d+\.\d+", sentence, re.I)) != 1
        ):
            continue
        levels = {cad_floor_text._mm(s) for s in re.findall(r"[+-]\d{1,3}[.,]\d{3}", sentence)}
        if levels and levels != expected:
            raise ValueError("Распознанное сечение противоречит отметкам плиты")
        if levels and len(sentence) <= 500:
            result.append(sentence)
    return result


async def _detail(session: AsyncSession, revision: UUID, page: int, scan: Scan) -> dict[str, str]:
    rows = await session.execute(
        select(Region.id, func.left(Region.raw_content_md, 32768))
        .join(Sheet, Sheet.id == Region.sheet_id)
        .where(
            Sheet.revision_id == revision,
            Sheet.page_index == page - 1,
            Region.recognition_status == "recognized",
            Region.raw_content_md.contains(scan.detail),
        )
        .order_by(Region.ordinal, Region.id)
        .limit(65)
    )
    blocks = rows.all()
    if len(blocks) > 64:
        raise ValueError("Слишком много упоминаний сечения")
    quotes = [(rid, q) for rid, body in blocks for q in _quotes(body, scan)]
    if not quotes:
        raise ValueError("Сечение не подтверждено распознанным текстом")
    return {"region_id": str(quotes[0][0]), "quote": quotes[0][1]}


_SPLIT = text("""
WITH raw AS MATERIALIZED (
    SELECT kind, ST_GeomFromGeoJSON(geom) AS g
    FROM jsonb_to_recordset(CAST(:shapes AS jsonb)) AS s(kind text, geom jsonb)
), valid AS MATERIALIZED (
    SELECT * FROM raw WHERE ST_IsValid(g) AND ST_Area(g)>0
), masks AS MATERIALIZED (
    SELECT ST_Union(g) FILTER (WHERE kind='slab') AS s,
           ST_Union(g) FILTER (WHERE kind='vertical') AS v,
           ST_Union(g) FILTER (WHERE kind='next_slab') AS t,
           ST_Union(g) FILTER (WHERE kind='next_vertical') AS w,
           ST_GeomFromGeoJSON(:ring) AS z
    FROM valid HAVING count(*)=(SELECT count(*) FROM raw)
), parts AS MATERIALIZED (
    SELECT *, ST_Intersection(s,z) AS low, ST_Difference(s,z) AS high
    FROM masks WHERE ST_IsValid(z) AND ST_Area(z)>0
)
SELECT ST_Area(s) AS total, ST_Area(low) AS low_area, ST_Area(high) AS high_area,
       ST_AsGeoJSON(ST_Multi(low),12) AS low_geo, ST_AsGeoJSON(ST_Multi(high),12) AS high_geo,
       ST_Area(z)-ST_Area(low) AS clipped_area,
       (SELECT sum(ST_Area(piece.geom)) - max(ST_Area(piece.geom))
        FROM ST_Dump(high) AS piece) AS detached_area,
       ST_Area(ST_Intersection(s,t))/ST_Area(ST_Union(s,t)) AS slab_iou,
       ST_Area(ST_Intersection(v,w))/ST_Area(ST_Union(v,w)) AS vertical_iou,
       ST_Area(ST_Difference(v,s)) AS outside_m2
FROM parts WHERE ST_IsValid(low) AND ST_IsValid(high)
    AND GeometryType(low)='POLYGON' AND GeometryType(high) IN ('POLYGON','MULTIPOLYGON')
    AND ST_Area(low)>=0.999*ST_Area(z) AND ST_Area(low)<ST_Area(high)
    AND abs(ST_Area(low)+ST_Area(high)-ST_Area(s))<1e-7
""")


async def overlay(
    session: AsyncSession,
    data: CadSlabPreviewRead,
    frames: dict[str, cad_mask_site.Projection],
    plans: dict[str, cad_mask_site.PlanCheck],
    page: MonolithPageFile,
    gap: CadFloorGapRead,
    below: CadSlabFloorRead,
    scan: Scan,
    slabs: cad_slab_preview.SlabInputs | None,
) -> dict[str, object]:
    (key,) = (k for k, p in plans.items() if k.startswith(f"{page.page}.") and p.grid == below.grid)
    section = frames[below.view].section
    bottom = scan.bottom()
    top = scan.tops_mm[1]
    if (
        gap.plan_page != page.page
        or not section
        or not section.labels.get(top)
        or gap.floor != below.floor + 1
        or gap.floor <= max(r.floor for r in data.floors if r.grid == below.grid)
        or below.top_mm >= bottom
        or key in data.shapes_m
        or plans[key].warnings
        or not plans[key].axes
        or gap.thickness_mm != list(scan.thickness_mm)
        or gap.plan_top_mm is not None
        or not any(a.view == below.view for a in gap.axes)
    ):
        raise ValueError("Нет подтверждения зон верхнего этажа")
    local = frames.copy()
    ref = cad_floor_axes._reference(plans[below.view], frames[below.view])
    view, _, items = cad_mask_site._view(page, key, ref, local, section)
    (part,) = view.slabs_m
    frame = local[key]
    width, height = frame.size_pt
    dx, dy = frame.offset_mm
    ring = []
    for x, y in scan.ring_pt:
        u, v = cad_mask_site.visual(x, y, width, height, page.diagnostics.rotation)
        if not (0 <= u <= width and 0 <= v <= height):
            raise ValueError("Зона за листом")
        ring.append(((u * frame.mm_per_pt + dx) / 1000, (dy - v * frame.mm_per_pt) / 1000))
    cad_slab_preview._area(ring)
    # Для поиска записки используем только атрибуты основной подписи плиты.
    target = below.model_copy(
        update={
            "view": key,
            "floor": gap.floor,
            "top_mm": top,
            "thickness_mm": scan.thickness_mm[1],
        }
    )
    evidence = await cad_floor_text.read(session, data.revision_id, target, None)
    if (
        any(e.status == "conflict" for e in evidence)
        or not any(e.kind == "title" and e.status == "match" for e in evidence)
        or not any(
            e.kind == "slab_note" and e.status == "match" and e.top_mm == top for e in evidence
        )
    ):
        raise ValueError("Нет согласованной записки и штампа для зон")
    citation = await _detail(session, data.revision_id, page.page, scan)
    shapes = data.model_copy(
        update={
            "shapes_m": {**data.shapes_m, key: [part]},
            "verticals_m": {**data.verticals_m, key: items},
        }
    )
    result = await session.execute(
        _SPLIT,
        {
            "shapes": cad_floor_check._shapes(shapes, key, below.view),
            "ring": json.dumps({"type": "Polygon", "coordinates": [ring]}, allow_nan=False),
        },
    )
    row = result.one_or_none()
    if not row or not items or row.slab_iou is None:
        raise ValueError("Не удалось разделить плиту на две валидные зоны")
    if slabs:
        source = slabs.views[key]
        if (
            not source.axes_ok
            or not source.scale_ok
            or source.section != section.page
            or [r.floor for r in source.floors] != [gap.floor]
            or abs(row.total - source.control_m2) > 1e-5
        ):
            raise ValueError("Зоны не соответствуют срезу")
    return {
        "accepted": False,
        "grid": below.grid,
        "floor": gap.floor,
        "view": key,
        "neighbor": below.view,
        "bottom_mm": bottom,
        "scan": scan.model_dump(mode="json"),
        "section_page": section.page,
        "section_labels_norm": section.labels[top],
        "evidence": [e.model_dump(mode="json") for e in evidence],
        "detail_text": citation,
        "area_m2": row.total,
        "holes": len(part) - 1,
        "verticals": [item.model_dump(mode="json") for item in items],
        "slab_iou": row.slab_iou,
        "vertical_iou": row.vertical_iou,
        "outside_m2": row.outside_m2,
        "clipped_m2": row.clipped_area,
        "detached_m2": row.detached_area,
        "zones": [
            {"area_m2": area, "parts_m": json.loads(geo)["coordinates"], "source": kind}
            for area, geo, kind in (
                (row.low_area, row.low_geo, "closed_fill"),
                (row.high_area, row.high_geo, "remainder_assumed"),
            )
        ],
    }
