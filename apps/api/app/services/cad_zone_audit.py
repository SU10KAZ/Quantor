"""Происхождение сохранённой геометрии зоны. Ссылки не подтверждают её качество."""

import hashlib
import json
import math
import re
from itertools import pairwise

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.contracts.cad_monolith import CadMonolithSheetMasksRead
from app.contracts.cad_zones import CadZoneMaskRef
from app.domain import AuditAction
from app.errors import DomainError, ErrorCode
from app.models import CadZone
from app.services import audit, cad_monolith
from app.services.cad_monolith_regions import normalize_point_from_mediabox
from app.storage.base import ObjectStorage


def summary(zone: CadZone) -> dict[str, object]:
    raw = json.dumps(zone.points, allow_nan=False, separators=(",", ":")).encode()
    return {
        "revision_id": str(zone.revision_id),
        "page_index": zone.page_index,
        "kind": zone.kind,
        "vertices": len(zone.points),
        "points_sha256": hashlib.sha256(raw).hexdigest(),
    }


def _edges(
    masks: CadMonolithSheetMasksRead, ref: CadZoneMaskRef, points: list[list[float]]
) -> dict[str, object]:
    matches = [el for el in masks.elements if el.id == ref.mask_id]
    if len(matches) != 1 or len(matches[0].polygons_pt) != 1 or len(matches[0].polygons_pt[0]) != 1:
        raise ValueError("mask")
    proof = matches[0].details.get("primitive_review")
    if (
        not isinstance(proof, dict)
        or proof.get("schema") != "cad_monolith.primitive_review.v1"
        or proof.get("edge_match") is not True
        or proof.get("ambiguous") != 0
    ):
        raise ValueError("unverified")
    ring, edges = proof.get("source_ring_pt"), proof.get("edges")
    if (
        not isinstance(ring, list)
        or not isinstance(edges, list)
        or not 3 <= len(ring) <= 64
        or len(ring) != len(edges)
        or len(edges) != proof.get("edge_count")
    ):
        raise ValueError("incomplete")
    vertices = []
    for pair in ring:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("point")
        vertices.append(
            normalize_point_from_mediabox(pair[0], pair[1], masks.page_size_pt, masks.rotation)
        )
    # Ключи словаря сохраняют все 64 стороны даже при ограничении длины списков журнала.
    # Значение — число вершин на конечном отрезке. Совпадение не доказывает жест привязки.
    hits: dict[str, int] = {}
    for i, ((x, y), (u, v)) in enumerate(pairwise([*vertices, vertices[0]])):
        edge = edges[i]
        if not isinstance(edge, dict) or edge.get("side") != i:
            raise ValueError("side")
        key = edge.get("primitive")
        if (
            not isinstance(key, str)
            or not re.fullmatch(rf"{masks.page_index}:[0-9]+:[0-9]+:[0-9]+", key)
            or key in hits
        ):
            raise ValueError("primitive")
        dx, dy = u - x, v - y
        length = dx * dx + dy * dy
        if not length:
            raise ValueError("degenerate")
        hits[key] = 0
        for a, b in points:
            t = max(0.0, min(1.0, ((a - x) * dx + (b - y) * dy) / length))
            if math.hypot(a - x - t * dx, b - y - t * dy) <= 1e-10:
                hits[key] += 1
    return {**ref.model_dump(mode="json"), "vertices_on_pdf_edges": hits}


async def record(
    session: AsyncSession,
    context: AuthContext,
    storage: ObjectStorage,
    zone: CadZone,
    ref: CadZoneMaskRef | None,
    before: dict[str, object] | None = None,
) -> None:
    after = summary(zone)
    if ref:
        sheet = await cad_monolith.get_sheet(
            session,
            workspace_id=zone.workspace_id,
            project_id=zone.project_id,
            revision_id=zone.revision_id,
            page_index=zone.page_index + 1,
            for_update=True,
        )
        stale = DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите выбранный контур КР")
        if sheet is None or not cad_monolith._row_has_masks(sheet):
            raise stale
        latest = await cad_monolith.latest_job(
            session,
            workspace_id=zone.workspace_id,
            project_id=zone.project_id,
            revision_id=zone.revision_id,
        )
        published = await cad_monolith.published_masks(session, latest)
        if not published or published.id != ref.snapshot_id:
            raise stale
        masks = await cad_monolith.read_sheet_masks(
            session,
            storage,
            workspace_id=zone.workspace_id,
            project_id=zone.project_id,
            revision_id=zone.revision_id,
            page_index=zone.page_index + 1,
            expected_publication=ref.snapshot_id,
        )
        try:
            after["selected_mask"] = _edges(masks, ref, zone.points)
        except (ValueError, TypeError, OverflowError) as exc:
            raise stale from exc
    await audit.record(
        session,
        context,
        action=AuditAction.CAD_ZONE_CREATED if before is None else AuditAction.CAD_ZONE_RESHAPED,
        resource_type="cad_zone",
        resource_id=str(zone.id),
        before=before,
        after=after,
    )
