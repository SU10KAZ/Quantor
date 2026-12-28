"""Проба на копии масок и журнал решений инженера без изменения публикации."""

import asyncio
import hashlib
import json
from typing import Literal
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import (
    CadFloorCheckRead,
    CadFloorReviewCreate,
    CadFloorReviewRead,
    CadFloorTrialRead,
)
from app.contracts.cad_slab_preview import CadMaskVerticalRead, CadSlabPreviewRead
from app.errors import DomainError, ErrorCode
from app.models import CadFloorReview
from app.services.cad_floor_check import check
from app.services.cad_mask_site import Projection

# Границы эксперимента, не допуски для приёмки. Не подгоняем геометрию
# под другой этаж. После пересечения сохраняем компоненты и отверстия.
_PROPOSE = text("""
WITH slab AS (
    SELECT ST_SetSRID(ST_GeomFromGeoJSON(:slab),0) AS s
), items AS MATERIALIZED (
    SELECT i, kind, ST_SetSRID(ST_GeomFromGeoJSON(geom),0) AS g
    FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS t(i int, kind text, geom jsonb)
), ranked AS (
    SELECT *, row_number() OVER (
        PARTITION BY kind, ST_AsBinary(ST_Normalize(g)) ORDER BY i
    ) AS n FROM items
), proposed AS MATERIALIZED (
    SELECT i, n, g, CASE WHEN n = 1 AND NOT ST_CoveredBy(g,s)
          AND ST_CoveredBy(g,ST_Buffer(s,0.001))
        THEN ST_Multi(ST_CollectionExtract(ST_Intersection(g,s),3)) END AS p
    FROM ranked CROSS JOIN slab
)
SELECT i, ST_AsGeoJSON(p,15) AS geo FROM proposed
WHERE n > 1 OR (
    ST_IsValid(p) AND ST_Area(p) >= ST_Area(g)*0.999 AND ST_Area(p) < ST_Area(g)
    AND ST_NumGeometries(p) = ST_NumGeometries(g)
    AND ST_NRings(p) = ST_NRings(g)
    AND ST_CoveredBy(g, ST_Buffer(p,0.001))
    AND ST_HausdorffDistance(ST_Boundary(g),ST_Boundary(p)) <= 0.001
)
ORDER BY i
""")


def _arguments(data: CadSlabPreviewRead, view: str) -> dict[str, str]:
    return {
        "slab": json.dumps({"type": "MultiPolygon", "coordinates": data.shapes_m[view]}),
        "items": json.dumps(
            [
                {
                    "i": i,
                    "kind": item.kind,
                    "geom": {"type": "MultiPolygon", "coordinates": item.polygons_m},
                }
                for i, item in enumerate(data.verticals_m[view])
            ]
        ),
    }


def _outside(report: CadFloorCheckRead) -> float | None:
    return next((layer.area_m2 for layer in report.layers if layer.kind == "outside"), None)


def _regressed(before: float | None, after: float | None) -> bool:
    return before is not None and (after is None or after < before - 1e-10)


async def simulate(
    session: AsyncSession,
    data: CadSlabPreviewRead,
    projections: dict[str, Projection],
    before: CadFloorCheckRead,
    direction: Literal[-1, 1],
    publication_id: UUID,
) -> CadFloorTrialRead:
    row = before.current
    view = row.view
    trial = CadFloorTrialRead(
        status="no_change",
        removed_ids=[],
        trimmed_ids=[],
        outside_count=None,
        outside_m2=None,
        vertical_iou=None,
        opposite_iou_before=None,
        opposite_iou_after=None,
        candidate_sha256=None,
        layers=[],
    )
    if (before.section and before.section.status == "mismatch") or any(
        item.status == "conflict" for item in before.evidence
    ):
        trial.status = "conflict"
        return trial
    if sum(r.view == view for r in data.floors) != 1:
        trial.status = "shared_view"
        return trial
    items = data.verticals_m.get(view, [])
    if not items:
        return trial
    if len({v.id for v in items}) != len(items):
        raise ValueError("Стена или колонна записана дважды")
    changes = dict(
        (await session.execute(_PROPOSE, await asyncio.to_thread(_arguments, data, view)))
        .tuples()
        .all()
    )
    if not changes:
        return trial
    updated: list[CadMaskVerticalRead] = []
    for i, item in enumerate(items):
        if i not in changes:
            updated.append(item)
        elif changes[i] is None:
            trial.removed_ids.append(item.id)
        else:
            trial.trimmed_ids.append(item.id)
            updated.append(
                CadMaskVerticalRead(
                    id=item.id,
                    kind=item.kind,
                    polygons_m=json.loads(changes[i])["coordinates"],
                )
            )
    candidate = data.model_copy(update={"verticals_m": {**data.verticals_m, view: updated}})
    after = await check(session, candidate, projections, row.grid, row.floor, direction)
    opposite: Literal[-1, 1] = -1 if direction == 1 else 1
    if any(r.grid == row.grid and r.floor == row.floor + opposite for r in data.floors):
        other = await check(session, data, projections, row.grid, row.floor, opposite)
        trial.opposite_iou_before = other.vertical_iou
        other = await check(session, candidate, projections, row.grid, row.floor, opposite)
        trial.opposite_iou_after = other.vertical_iou
    trial.outside_count = after.outside_count
    trial.outside_m2 = _outside(after)
    trial.vertical_iou = after.vertical_iou
    old_area = _outside(before)
    if (
        old_area is None
        or trial.outside_m2 is None
        or trial.outside_m2 > old_area
        or before.outside_count is None
        or after.outside_count is None
        or after.outside_count > before.outside_count
        or (not trial.removed_ids and trial.outside_m2 >= old_area)
        or _regressed(before.vertical_iou, after.vertical_iou)
        or _regressed(trial.opposite_iou_before, trial.opposite_iou_after)
    ):
        trial.status = "rejected"
        return trial
    trial.status = "review"
    digest = hashlib.sha256(f"floor-trial.v1:{publication_id}:{data.inputs_sha256}:{view}".encode())
    # Дополнительное свидетельство меняет предмет проверки. Интервал зависит
    # от направления просмотра, сама отметка и её источник — нет.
    if before.section:
        digest.update(before.section.model_dump_json(exclude={"interval_mm"}).encode())
    for gap in before.gaps:
        digest.update(gap.model_dump_json().encode())
    for citation in before.evidence:
        digest.update(citation.model_dump_json().encode())
    for v in updated:
        digest.update(v.model_dump_json().encode())
    trial.candidate_sha256 = digest.hexdigest()
    trial.layers = after.layers
    return trial


async def latest(
    session: AsyncSession, workspace_id: UUID, project_id: UUID, job_id: UUID, digest: str
) -> CadFloorReviewRead | None:
    record = await session.scalar(
        select(CadFloorReview)
        .where(
            CadFloorReview.workspace_id == workspace_id,
            CadFloorReview.project_id == project_id,
            CadFloorReview.job_id == job_id,
            CadFloorReview.candidate_sha256 == digest,
        )
        .order_by(CadFloorReview.version.desc())
        .limit(1)
    )
    return CadFloorReviewRead.model_validate(record, from_attributes=True) if record else None


async def decide(
    session: AsyncSession,
    workspace_id: UUID,
    project_id: UUID,
    user_id: UUID,
    body: CadFloorReviewCreate,
    trial: CadFloorTrialRead | None,
) -> CadFloorReviewRead:
    if not trial or trial.status != "review" or trial.candidate_sha256 != body.candidate_sha256:
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY, "Пробная правка изменилась. Обновите страницу"
        )
    if body.previous_version != (trial.decision.version if trial.decision else 0):
        raise DomainError(ErrorCode.CAD_ALREADY_DECIDED)
    record = await session.scalar(
        insert(CadFloorReview)
        .values(
            workspace_id=workspace_id,
            project_id=project_id,
            job_id=body.publication_id,
            inputs_sha256=body.inputs_sha256,
            candidate_sha256=body.candidate_sha256,
            grid=body.grid,
            floor=body.floor,
            approved=body.approved,
            comment=body.comment,
            version=body.previous_version + 1,
            decided_by=user_id,
        )
        .on_conflict_do_nothing()
        .returning(CadFloorReview)
    )
    if record is None:
        raise DomainError(ErrorCode.CAD_ALREADY_DECIDED)
    return CadFloorReviewRead.model_validate(record, from_attributes=True)
