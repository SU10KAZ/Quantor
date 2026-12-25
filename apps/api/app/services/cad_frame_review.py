"""Примерка в замечаниях. Отдельное задание проверки не меняет срез КР."""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_frame_review import (
    MAX_FRAMES,
    MAX_REPORT_BYTES,
    CadFrameHole,
    CadFrameReviewCreate,
    CadFrameReviewRead,
    FrameReport,
)
from app.contracts.cad_monolith import CadMonolithFrameRead, CadMonolithSheetMasksRead
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode, not_found
from app.models import DocumentRevision, Job, Project
from app.services import cad, cad_monolith, jobs
from app.services.cad_constructions import _point_segment_distance
from app.services.cad_monolith_regions import (
    load_revision_region_contexts,
    normalize_point_from_mediabox,
)
from app.storage.base import ObjectNotFoundError, ObjectStorage

REVIEW_MODE = "monolith_frames.v1"
VERSION_FIELDS = {"generator_version", "current_generator_version", "masks_built_at"}
type Point = tuple[float, float]


def _clip(ring: list[Point], bounds: tuple[float, float, float, float]) -> list[Point]:
    """Отсечение замкнутого кольца по четырём полуплоскостям, с касаниями."""
    clipped = ring[:-1]
    for axis in (0, 1):
        for direction, limit in ((1, bounds[axis]), (-1, bounds[axis + 2])):
            result: list[Point] = []
            for i, point in enumerate(clipped):
                prev = clipped[i - 1]
                inside = direction * (point[axis] - limit) >= 0
                if inside != (direction * (prev[axis] - limit) >= 0):
                    t = (limit - prev[axis]) / (point[axis] - prev[axis])
                    result.append(
                        (prev[0] + t * (point[0] - prev[0]), prev[1] + t * (point[1] - prev[1]))
                    )
                if inside:
                    result.append(point)
            clipped = result
    return clipped


def _area(ring: list[Point]) -> float:
    twice = 0.0
    for i, (x, y) in enumerate(ring):
        u, v = ring[(i + 1) % len(ring)]
        twice += x * v - y * u
    return abs(twice) / 2


def _check_overlap(old: list[Point], new: list[Point]) -> None:
    # Те же исходные pt и порядок вычислений, что в frame-hole.ts на пороге 80%.
    xs, ys = zip(*new, strict=True)
    common = _area(_clip(old, (min(xs), min(ys), max(xs), max(ys))))
    a, b = _area(old), _area(new)
    if 5 * common < 4 * max(a, b) or a + b - 2 * common <= 1e-12 * (a + b):
        raise ValueError("Вырез не соответствует исходному")


@dataclass(frozen=True)
class Source:
    workspace: UUID
    project: UUID
    revision: UUID
    pdf: str
    publication: UUID
    page: int
    updated: datetime
    frames: list[CadMonolithFrameRead]
    exclude: list[list[float]]
    identity: str

    def matches(self, job: Job) -> bool:
        return (
            job.job_type == JobType.CAD_OUTLINE_REVIEW
            and job.workspace_id == self.workspace
            and job.project_id == self.project
            and job.idempotency_key == self.identity
            and job.payload.get("review_mode") == REVIEW_MODE
            and job.payload.get("revision_id") == str(self.revision)
            and job.payload.get("snapshot_id") == str(self.publication)
            and job.payload.get("page_index") == self.page
            and "walls_job_id" not in job.payload
        )

    def report_key(self, job: Job) -> str:
        return (
            f"workspaces/{self.workspace}/projects/{self.project}/revisions/{self.revision}"
            f"/frame-review/{job.id}/attempt-{job.attempt}/review.json"
        )

    def cli_input(self, masks: CadMonolithSheetMasksRead) -> bytes:
        return cad.params_bytes(
            {
                "mode": "revit_raster_tiles",
                "pdf": self.pdf,
                "job": str(self.publication),
                "page": {
                    # Метка версии — для показа: отчёты прежних рамок остаются действительными.
                    **masks.model_dump(mode="json", exclude=VERSION_FIELDS),
                    "updated_at": self.updated.astimezone(UTC).isoformat(),
                },
                "frames": [f.model_dump(mode="json") for f in self.frames],
                "exclude": self.exclude,
            }
        )

    def check(self, report: FrameReport, masks: CadMonolithSheetMasksRead) -> None:
        if (
            masks.page_index != self.page
            or masks.revision_id != self.revision
            or (report.entries and masks.sheet_kind not in {"horizontal", "foundation"})
            or (report.entries and masks.mask_status not in {"ready", "needs_review"})
            or len(report.entries) + len(report.holds) != len(self.frames)
        ):
            raise ValueError("Состав замечаний изменился")
        elements = {e.id: e for e in masks.elements}
        if report.entries and len(elements) != len(masks.elements):
            raise ValueError("Повторный идентификатор маски")
        counts = Counter(f.bbox_norm for f in self.frames)
        for entry in report.entries:
            p = entry.proposal
            frame = self.frames[p.index]
            element = elements.get(p.mask_id)
            if (
                frame.resolved
                or frame.edge_ids
                or frame.snapshot_id != self.publication
                or p.frame != frame.bbox_norm
                or counts[p.frame] != 1
                or (p.kind == "foundation") != (masks.sheet_kind == "foundation")
                or p.publication != self.publication
                or p.revision != self.revision
                or p.pdf != self.pdf
                or p.page != self.page
                or p.updated_at != self.updated
                or p.rotation != masks.rotation
                or list(p.size) != masks.page_size_pt
                or not element
                or element.element_class != p.kind
                or element.polygons_pt != [entry.model_dump(mode="json")["proposal"]["original"]]
            ):
                raise ValueError("Вариант относится к другому источнику")
            left, top, right, bottom = p.frame
            roi = element.details.get("roi")
            regions = masks.plan_regions_norm
            if (
                type(roi) is not int
                or not 1 <= roi <= len(regions)
                or element.details.get("view") != f"{self.page}.{roi}"
            ):
                raise ValueError("Не определён вид маски")
            x, y, u, v = regions[roi - 1]
            if not (x < left < right < u and y < top < bottom < v) or any(
                a <= right and b <= bottom and c >= left and d >= top
                for a, b, c, d in [*regions[: roi - 1], *regions[roi:], *self.exclude]
            ):
                raise ValueError("Рамка выходит за вид или касается исключения")
            for other in masks.elements:
                if other.element_class not in {
                    "slab",
                    "foundation",
                    "slab_hole",
                    "stair_review",
                    "shaft_review",
                }:
                    continue
                if other.id == p.mask_id or (
                    isinstance(p, CadFrameHole) and other.id == p.owner.id
                ):
                    continue
                if not other.polygons_pt:
                    raise ValueError("Отсутствует контекст маски")
                for part in other.polygons_pt:
                    if not part or len(part[0]) < 4 or part[0][0] != part[0][-1]:
                        raise ValueError("Проверьте контекст маски")
                    outer = [
                        normalize_point_from_mediabox(x, y, p.size, p.rotation) for x, y in part[0]
                    ]
                    if _clip(outer, p.frame):
                        raise ValueError("Рамка касается соседней маски")
            if isinstance(p, CadFrameHole):
                owner = elements.get(p.owner.id)
                if (
                    frame.comment != p.comment
                    or not owner
                    or owner.element_class != "slab"
                    or type(owner.details.get("roi")) is not int
                    or owner.details.get("roi") != roi
                    or owner.details.get("view") != element.details.get("view")
                    or owner.polygons_pt != [p.owner.model_dump(mode="json")["original"]]
                ):
                    raise ValueError("Изменилась плита")
                _check_overlap(p.original[0], p.variant[0])
                changed = p.original[0] + p.variant[0]
                margin = 0.0
            else:
                # Для врезки ограничиваем обе изменённые части, включая точки стыка.
                a_ring, b_ring = p.original[0], p.variant[0]
                start = 0
                while start < min(len(a_ring), len(b_ring)) and a_ring[start] == b_ring[start]:
                    start += 1
                i, j = len(a_ring), len(b_ring)
                while i > start and j > start and a_ring[i - 1] == b_ring[j - 1]:
                    i -= 1
                    j -= 1
                if not start or i == len(a_ring) or j - start < 3:
                    raise ValueError("Нужна одна врезка во внешнее кольцо")
                if (
                    _point_segment_distance(b_ring[start], a_ring[start - 1], a_ring[start]) > 1e-8
                    or _point_segment_distance(b_ring[j - 1], a_ring[i - 1], a_ring[i]) > 1e-8
                    or any(a == b for a, b in pairwise(b_ring[start - 1 : j + 1]))
                ):
                    raise ValueError("Неверные точки стыка с исходным контуром")
                changed = a_ring[start:i] + b_ring[start:j]
                margin = 1e-7  # float32 в матрице растровой вставки MuPDF
            for point in changed:
                px, py = normalize_point_from_mediabox(*point, p.size, p.rotation)
                if not (
                    left - margin < px < right + margin and top - margin < py < bottom + margin
                ):
                    raise ValueError("Изменение вышло за рамку")


async def source(
    session: AsyncSession,
    project: Project,
    revision: DocumentRevision,
    page: int,
    *,
    lock: bool = False,
) -> Source | None:
    if lock:
        await session.get(DocumentRevision, revision.id, with_for_update=True)
    sheet = await cad_monolith.get_sheet(
        session,
        workspace_id=project.workspace_id,
        project_id=project.id,
        revision_id=revision.id,
        page_index=page,
        for_update=lock,
    )
    if sheet is None:
        raise not_found("Лист монолита")
    if not lock:
        await session.refresh(sheet)
    if (
        sheet.extraction_mode != "revit_raster_tiles"
        or sheet.sheet_kind not in {"foundation", "horizontal"}
        or sheet.mask_status not in {"ready", "needs_review"}
        or not 1 <= len(sheet.review_frames) <= MAX_FRAMES
        or not sheet.polygons_storage_key
    ):
        return None
    latest = await cad_monolith.latest_job(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    publication = await cad_monolith.published_masks(session, latest)
    if publication is None:
        return None
    result = cad.current_result(publication)
    frames = [CadMonolithFrameRead.model_validate(f) for f in sheet.review_frames]
    digest = result.get("polygons_sha256", {}).get(str(page))
    if (
        result.get("input_sha256") != revision.source_sha256
        or not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or sheet.polygons_storage_key
        != cad_monolith.masks_storage_key(
            project.workspace_id, project.id, revision.id, publication.id, publication.attempt, page
        )
        or not any(
            f.snapshot_id == publication.id and not f.resolved and not f.edge_ids for f in frames
        )
    ):
        return None
    regions = await load_revision_region_contexts(session, revision_id=revision.id, pages=[page])
    context = regions.get(page)
    if not context:
        return None
    identity = cad.params_sha256(
        {
            "version": REVIEW_MODE,
            "workspace": str(project.workspace_id),
            "project": str(project.id),
            "revision": str(revision.id),
            "pdf": revision.source_sha256,
            "publication": str(publication.id),
            "attempt": publication.attempt,
            "page": page,
            "sheet": str(sheet.id),
            "updated": sheet.updated_at.astimezone(UTC).isoformat(),
            "frames": [f.model_dump(mode="json") for f in frames],
            "exclude": context.exclude_regions_norm,
            "mask": digest,
            "layers": [
                result.get(key, {}).get(str(page))
                for key in ("binding_sha256", "opening_reviews_sha256", "plan_reviews_sha256")
            ],
        }
    )
    return Source(
        project.workspace_id,
        project.id,
        revision.id,
        revision.source_sha256,
        publication.id,
        page,
        sheet.updated_at,
        frames,
        context.exclude_regions_norm,
        f"cad-frame:{identity}",
    )


async def enqueue(session: AsyncSession, item: Source) -> Job:
    return await jobs.enqueue(
        session,
        job_type=JobType.CAD_OUTLINE_REVIEW,
        workspace_id=item.workspace,
        project_id=item.project,
        idempotency_key=item.identity,
        payload={
            "review_mode": REVIEW_MODE,
            "revision_id": str(item.revision),
            "page_index": item.page,
            "snapshot_id": str(item.publication),
        },
    )


async def review(
    session: AsyncSession,
    storage: ObjectStorage,
    project: Project,
    revision: DocumentRevision,
    page: int,
    request: CadFrameReviewCreate | None = None,
) -> CadFrameReviewRead:
    item = await source(session, project, revision, page, lock=request is not None)
    if request and (
        item is None
        or item.publication != request.snapshot_id
        or item.updated != request.expected_updated_at
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите лист и замечания")
    if not item:
        return CadFrameReviewRead(status="unavailable", entries=[], holds=[])
    job = (
        await enqueue(session, item)
        if request
        else await jobs.find_by_idempotency_key(session, idempotency_key=item.identity)
    )
    if not job:
        return CadFrameReviewRead(status="idle", entries=[], holds=[])
    if not item.matches(job):
        raise not_found("Задание проверки")
    if job.status == JobStatus.QUEUED:
        return CadFrameReviewRead(status="queued", entries=[], holds=[])
    if job.status == JobStatus.RUNNING:
        return CadFrameReviewRead(status="running", entries=[], holds=[])
    if job.status == JobStatus.SUCCEEDED and job.payload.get("report_attempt") == job.attempt:
        try:
            raw = bytearray()
            async for chunk in storage.iter_stream(item.report_key(job), chunk_size=65536):
                if len(raw) + len(chunk) > MAX_REPORT_BYTES:
                    raise ValueError("Слишком большой отчёт")
                raw.extend(chunk)
            if hashlib.sha256(raw).hexdigest() != job.payload.get("report_sha256"):
                raise ValueError("Изменился отчёт")
            report = FrameReport.model_validate_json(raw)
            if report.has_holes() and job.payload.get("checked_holes_sha256") != job.payload.get(
                "report_sha256"
            ):
                raise ValueError("Нет сверки вырезов с исходным растром")
            masks = await cad_monolith.read_sheet_masks(
                session,
                storage,
                workspace_id=item.workspace,
                project_id=item.project,
                revision_id=item.revision,
                page_index=page,
                expected_publication=item.publication,
            )
            item.check(report, masks)
            if hashlib.sha256(item.cli_input(masks)).hexdigest() != job.payload.get("input_sha256"):
                raise ValueError("Изменились входные данные повторной обводки")
            # Пока читали объекты, инженер мог сохранить новую версию или принять лист.
            # У POST блокировки уже взяты; GET не удерживает их на время чтения.
            if request is None:
                current = await source(session, project, revision, page)
                if current is None or current.identity != item.identity:
                    return CadFrameReviewRead(status="unavailable", entries=[], holds=[])
            return CadFrameReviewRead(status="ready", entries=report.entries, holds=report.holds)
        except (ValueError, ObjectNotFoundError):
            return CadFrameReviewRead(status="failed", entries=[], holds=[])
    return CadFrameReviewRead(status="failed", entries=[], holds=[])
