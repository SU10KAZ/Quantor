"""Сервис полистового статуса конструктива КР, заданий `cad_monolith` и масок в хранилище."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import re
import uuid
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import Final, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import String, cast, delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.contracts.cad_monolith import (
    CadGuideProgress,
    CadMonolithAxesRead,
    CadMonolithAxisSpan,
    CadMonolithFrameRead,
    CadMonolithJobRead,
    CadMonolithMaskElementRead,
    CadMonolithPipelineStagesRead,
    CadMonolithProfileSummaryRead,
    CadMonolithRegionGridRead,
    CadMonolithRevisionRead,
    CadMonolithSheetHints,
    CadMonolithSheetMasksRead,
    CadMonolithSheetRead,
    CadMonolithSheetUpdate,
    CadMonolithStageStatusRead,
    MonolithAxesMeta,
    MonolithDepthGroup,
    MonolithOpeningReview,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithRasterStair,
    MonolithStageMode,
)
from app.core.config import Settings
from app.domain import AUTO_START_KEY, JobStatus, JobType
from app.errors import DomainError, ErrorCode, not_found
from app.models import Document, DocumentRevision, Job, Project
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad as cad_service
from app.services import cad_pins, cad_stairs
from app.services import jobs as jobs_service
from app.services.cad_monolith_regions import (
    SheetRegionContext,
    is_recomputed_note,
    load_revision_region_contexts,
    normalize_point_from_mediabox,
)
from app.storage.base import ObjectNotFoundError, ObjectStorage

MONOLITH_PAGES_JSON: Final = "monolith_pages.json"
RUNNER_NAME: Final = "run_monolith.py"
RESULT_READY: Final = "monolith_ready"
MASK_MODES: Final = ("auto_masks", "mask_snapshot")

_PINS_SCHEMA: Final = "quantor.cad_engine.pins.v1"
_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE: Final = re.compile(r"^[A-Za-z0-9._-]{1,48}$")
_KNOWN_SHEET_KINDS: Final = frozenset({"vertical", "horizontal", "foundation", "combined"})
_ACCEPTED_SCALE_SOURCES: Final = frozenset({"dimension_chains", "axis_grid"})
_ACCEPTED_SCALE_STATUS: Final = "dimension_checks_passed"
_OPENINGS = TypeAdapter(list[MonolithOpeningReview])

_StageStatus = Literal["not_started", "running", "ready", "needs_review", "frozen"]


def normalize_sheet_kind(kind: str | None) -> str:
    """Привести `sheet.kind` генератора к допустимому значению БД."""
    return kind if kind in _KNOWN_SHEET_KINDS else "unknown"


def normalize_extraction_mode(mode: str | None, sheet_kind: str) -> str:
    """Привести сырой `sheet.mode` генератора `cad_monolith` к допустимому значению БД."""
    if mode in ("revit_raster_tiles", "single_raster", "mixed"):
        return mode
    if mode in ("legend", "vector_legend"):
        return "vector_legend"
    if mode in ("slab", "fillzones", "vector_fill") or (
        sheet_kind in ("horizontal", "foundation")
        and mode not in ("hatch", "vector_hatch", "legend", "vector_legend")
    ):
        return "vector_fill"
    return "vector_hatch"


@dataclass(frozen=True, slots=True)
class MonolithParams:
    """Параметры генератора: путь к файлу, sha256 канонического JSON и версия генератора."""

    path: Path
    sha256: str
    generator_version: str


class _PlanReview(BaseModel):
    """Отдельный слой приёмки. Не участвует в хеше исходных масок."""

    axes: list[CadMonolithAxisSpan] = Field(default_factory=list, max_length=512)
    stairs: list[MonolithRasterStair] = Field(default_factory=list, max_length=128)


class _StoredMasksPayload(BaseModel):
    """Схема JSON-объекта масок листа, хранимого в MinIO/S3 (ADR-0002)."""

    page_size_pt: list[float]
    rotation: int = 0
    window_pt: list[float] | None = None
    elements: list[CadMonolithMaskElementRead] = Field(default_factory=list)
    axes: CadMonolithAxesRead | None = None
    scale_confirmed: bool = False
    scale_source: str | None = None
    mm_per_pt: float | None = None
    plan_regions_norm: list[list[float]] = Field(default_factory=list)
    region_grids: list[CadMonolithRegionGridRead] = Field(default_factory=list)


def runner_path(settings: Settings) -> Path | None:
    """Скрипт монолита: `CAD_MONOLITH_RUNNER` или `<CAD_GENERATORS_ROOT>/cad_monolith/`."""
    explicit = settings.cad_monolith_runner.strip()
    if explicit:
        return Path(explicit)
    root = cad_pins.generators_root(settings)
    return root / "cad_monolith" / RUNNER_NAME if root is not None else None


def _pin_error(detail: str) -> DomainError:
    return DomainError(
        ErrorCode.CAD_ENGINE_UNAVAILABLE, f"Расчёт контуров КР на сервере не настроен: {detail}"
    )


def _pin_text(entry: dict[str, object], key: str, pattern: re.Pattern[str]) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or pattern.match(value) is None:
        raise _pin_error(f"поле {key} неверно")
    return value


def _load_monolith_pin(settings: Settings) -> cad_pins.GeneratorPin:
    """Читает закрепление `generators.cad_monolith` из `pins.json`."""
    try:
        pins = json.loads(cad_pins.pins_path(settings).read_bytes())
    except (OSError, ValueError) as error:
        raise _pin_error("pins.json не найден или не читается") from error
    if not isinstance(pins, dict) or pins.get("schema") != _PINS_SCHEMA:
        raise _pin_error("pins.json неизвестной схемы")
    generators = pins.get("generators")
    entry = generators.get("cad_monolith") if isinstance(generators, dict) else None
    if not isinstance(generators, dict) or not isinstance(entry, dict):
        raise _pin_error("в pins.json нет generators.cad_monolith")
    root, params_path = generators.get("path"), entry.get("params_path")
    if not isinstance(root, str) or not isinstance(params_path, str):
        raise _pin_error("не заданы generators.path и params_path")
    try:
        relpath = Path(PurePosixPath(params_path).relative_to(PurePosixPath(root)))
    except ValueError as error:
        raise _pin_error("params_path вне каталога generators.path") from error
    return cad_pins.GeneratorPin(
        generator_version=_pin_text(entry, "generator_version", _VERSION_RE),
        params_relpath=relpath,
        params_sha256=_pin_text(entry, "params_sha256", _SHA256_RE),
        params_canonical_sha256=_pin_text(entry, "params_canonical_sha256", _SHA256_RE),
        floor3d_dxf_version=None,
    )


def load_params(settings: Settings) -> MonolithParams:
    """Версия и sha256 параметров из `pins.json` (`generators.cad_monolith`); нет пина — отказ.

    Файл параметров читает только исполнитель; если он настроен, его байты сверяются с пином.
    """
    pin = _load_monolith_pin(settings)
    path, configured = cad_pins.params_file(settings, settings.cad_monolith_params, pin)
    if configured:
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as error:
            raise DomainError(
                ErrorCode.CAD_ENGINE_UNAVAILABLE, "Параметры расчёта контуров КР не найдены"
            ) from error
        if actual != pin.params_sha256:
            raise DomainError(
                ErrorCode.CAD_ENGINE_UNAVAILABLE,
                "Расчёт контуров КР на сервере обновлён не полностью: "
                "параметры другие. Обратитесь к администратору",
            )
    return MonolithParams(
        path=path, sha256=pin.params_canonical_sha256, generator_version=pin.generator_version
    )


def current_generator_version(settings: Settings) -> str | None:
    """Закреплённая версия для показа. Недоступный пин не мешает читать готовые маски."""
    try:
        return _load_monolith_pin(settings).generator_version
    except DomainError:
        return None


def recorded_version(raw: object) -> str | None:
    """Версия движка из документа или задания; посторонний текст версией не считается."""
    return raw if isinstance(raw, str) and _VERSION_RE.match(raw) else None


def idempotency_key(
    revision_id: uuid.UUID,
    *,
    params_sha256: str,
    generator_version: str,
    page_indexes: list[int] | None,
) -> str:
    """Та же ревизия, параметры, версия генератора и набор страниц — то же задание."""
    pages = "all" if page_indexes is None else ",".join(str(i) for i in sorted(page_indexes))
    digest = hashlib.sha256(
        "|".join((str(revision_id), params_sha256, generator_version, pages)).encode()
    ).hexdigest()
    return f"cadmonolith:{digest[:48]}"


def normalized_pages(page_indexes: list[int] | None) -> list[int] | None:
    """Страницы (1-based) без повторов по возрастанию; `None` — все страницы PDF."""
    if page_indexes is None:
        return None
    if any(item < 1 for item in page_indexes):
        raise DomainError(ErrorCode.CAD_PARAMS_INVALID, "page_indexes: номера страниц >= 1")
    if len(set(page_indexes)) != len(page_indexes):
        raise DomainError(ErrorCode.CAD_PARAMS_INVALID, "page_indexes: индексы без повторов")
    return sorted(page_indexes)


def _publication_id(latest: Job) -> uuid.UUID | None:
    """Во время повторного прохода и после ошибки открывается прежняя публикация."""
    if latest.payload.get("stage_mode") not in MASK_MODES:
        return None
    if latest.status == JobStatus.SUCCEEDED:
        return latest.id
    previous = latest.payload.get("previous_job_id")
    return uuid.UUID(previous) if previous else None


async def published_masks(session: AsyncSession, latest: Job | None) -> Job | None:
    if latest is None or (publication_id := _publication_id(latest)) is None:
        return None
    if latest.status == JobStatus.SUCCEEDED:
        return latest
    result = await session.scalars(
        select(Job).where(
            Job.id == publication_id,
            Job.job_type == JobType.CAD_MONOLITH,
            Job.status == JobStatus.SUCCEEDED,
            Job.workspace_id == latest.workspace_id,
            Job.project_id == latest.project_id,
            Job.payload["revision_id"].astext == latest.payload["revision_id"],
            Job.payload["stage_mode"].astext.in_(MASK_MODES),
        )
    )
    return result.one_or_none()


async def _check_current_revision(session: AsyncSession, revision: DocumentRevision) -> None:
    newest = await session.scalar(
        select(DocumentRevision.id)
        .where(DocumentRevision.document_id == revision.document_id)
        .order_by(DocumentRevision.created_at.desc(), DocumentRevision.id.desc())
        .limit(1)
    )
    if newest != revision.id:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Откройте последнюю версию PDF")


async def _auto_rows(session: AsyncSession, revision_id: uuid.UUID) -> list[CadMonolithSheet]:
    return list(
        await session.scalars(
            select(CadMonolithSheet)
            .where(CadMonolithSheet.revision_id == revision_id)
            .order_by(CadMonolithSheet.page_index)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
    )


def _row_versions(rows: list[CadMonolithSheet]) -> dict[str, str]:
    return {str(row.page_index): row.updated_at.isoformat() for row in rows}


def edited_pages(published: Job, rows: Sequence[CadMonolithSheet]) -> set[int]:
    """Листы, где после публикации меняли замечания, рамки или статус. Контуры здесь не правят."""
    before = _int_pages(published.payload.get("edited_pages"))
    return {
        row.page_index
        for row in rows
        if row.page_index in before
        or (published.finished_at and row.updated_at > published.finished_at)
    }


async def schedule(
    session: AsyncSession,
    *,
    project: Project,
    revision: DocumentRevision,
    page_indexes: list[int] | None,
    force: bool,
    settings: Settings,
    hints: CadMonolithSheetHints | None = None,
    run_ai_review: bool = False,
    max_iterations: int = 3,
    stage_mode: MonolithStageMode | None = None,
    previous_job_id: uuid.UUID | None = None,
    auto_start: bool = False,
) -> Job:
    """Поставить задание `cad_monolith` по исходному PDF ревизии."""
    if not cad_service.is_pdf(revision):
        raise DomainError(ErrorCode.CAD_INPUT_INVALID, "Файл не PDF: посчитать его нельзя")
    await session.get(DocumentRevision, revision.id, with_for_update=True)
    current = await latest_job(
        session, workspace_id=project.workspace_id, project_id=project.id, revision_id=revision.id
    )
    # Под той же блокировкой, что у ручного запуска. Любая предыдущая попытка,
    # включая отказ и отмену, оставляет решение о повторе человеку.
    if auto_start and current is not None:
        return current
    published = await published_masks(session, current)
    if previous_job_id and (not published or previous_job_id != published.id):
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY, "Контуры КР изменились. Обновите страницу"
        )
    # Поверх публикации, в том числе снимка, — только авторазбор всего тома (ADR-0059).
    if (published is None and current and current.payload.get("stage_mode") == "mask_snapshot") or (
        published and (stage_mode != "auto_masks" or previous_job_id != published.id)
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите контуры КР целиком в «Здании»")
    auto_transition = stage_mode == "auto_masks" or (
        current and current.payload.get("stage_mode") == "auto_masks"
    )
    if auto_transition and await session.scalar(
        select(Job.id).where(
            Job.job_type == JobType.CAD_MONOLITH,
            Job.project_id == project.id,
            Job.payload["revision_id"].astext == str(revision.id),
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Уже идёт обработка тома КР")
    refresh: dict[str, object] = {}
    if stage_mode == "auto_masks":
        await _check_current_revision(session, revision)
        rows = await _auto_rows(session, revision.id)
        if published:
            if not rows or any(row.mask_status == "approved" for row in rows):
                raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте принятые листы КР")
            refresh = {
                "previous_job_id": str(published.id),
                "row_versions": _row_versions(rows),
                "edited_pages": sorted(edited_pages(published, rows)),
                # Явный повтор обводит том заново: прежние контуры не защищаются и не переносятся.
                "replace_masks": True,
                "legacy_view_pages": [],
            }
        elif rows:
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY, "Авторазбор доступен для нового тома КР"
            )
    pages = normalized_pages(page_indexes)
    effective_mode: MonolithStageMode = (
        stage_mode if stage_mode is not None else ("ai_review" if run_ai_review else "full")
    )
    effective_ai_review = run_ai_review or effective_mode == "ai_review"
    if effective_ai_review and (pages is None or len(pages) != 1):
        raise DomainError(
            ErrorCode.CAD_PARAMS_INVALID, "ИИ-доработка запускается строго по одному листу"
        )
    params = load_params(settings)
    key = (
        None
        if (force or hints is not None or effective_ai_review or effective_mode != "full")
        else idempotency_key(
            revision.id,
            params_sha256=params.sha256,
            generator_version=params.generator_version,
            page_indexes=pages,
        )
    )
    return await jobs_service.enqueue(
        session,
        job_type=JobType.CAD_MONOLITH,
        workspace_id=project.workspace_id,
        project_id=project.id,
        idempotency_key=key,
        payload={
            **refresh,
            **({AUTO_START_KEY: True} if auto_start else {}),
            "revision_id": str(revision.id),
            "page_indexes": pages,
            "params_sha256": params.sha256,
            "generator_version": params.generator_version,
            "engine_version": params.generator_version,
            "hints": None if hints is None else hints.model_dump(mode="json", exclude_none=True),
            "run_ai_review": effective_ai_review,
            "max_iterations": max_iterations,
            "stage_mode": effective_mode,
        },
    )


async def latest_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Job | None:
    """Последнее задание `cad_monolith` ревизии в рамках пространства и проекта."""
    stmt = (
        select(Job)
        .where(
            Job.job_type == JobType.CAD_MONOLITH,
            Job.workspace_id == workspace_id,
            Job.project_id == project_id,
            Job.payload["revision_id"].astext == str(revision_id),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return (await session.scalars(stmt)).one_or_none()


def job_to_read(job: Job) -> CadMonolithJobRead:
    """Преобразовать ORM-задание `cad_monolith` в контракт ответа."""
    raw = job.payload.get("page_indexes")
    raw_stage = job.payload.get("stage_mode")
    return CadMonolithJobRead(
        job_id=job.id,
        revision_id=uuid.UUID(str(job.payload["revision_id"])),
        status=job.status.value,
        attempt=job.attempt,
        error_code=job.error_code,
        error_message=job.error_message,
        page_indexes=[int(item) for item in raw] if isinstance(raw, list) else None,
        stage_mode=raw_stage if isinstance(raw_stage, str) else None,
        created_at=job.created_at,
        finished_at=job.finished_at,
    )


def masks_storage_key(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    job_id: uuid.UUID,
    attempt: int,
    page_index: int,
) -> str:
    """Ключ JSON-файла масок листа в объектном хранилище (ADR-0002)."""
    return (
        f"workspaces/{workspace_id}/projects/{project_id}/revisions/{revision_id}"
        f"/cad_monolith/{job_id}/attempt-{attempt}/p{page_index:04d}.json"
    )


def _extract_elevation_m(values: list[object]) -> float | None:
    """Первая конечная числовая отметка из `sheet.title_elevations`."""
    for item in values:
        if isinstance(item, int | float) and not isinstance(item, bool) and math.isfinite(item):
            return float(item)
        if isinstance(item, dict):
            for key in ("elevation_m", "value_m", "value"):
                candidate = item.get(key)
                if (
                    isinstance(candidate, int | float)
                    and not isinstance(candidate, bool)
                    and math.isfinite(candidate)
                ):
                    return float(candidate)
    return None


def _extract_axes_read(axes: MonolithAxesMeta | None) -> CadMonolithAxesRead | None:
    """Извлечь координатную сетку осей из `axes` страницы (`None`, если осей нет)."""
    if axes is None or (not axes.x_pt and not axes.y_pt):
        return None
    origin = axes.origin if isinstance(axes.origin, dict) else {}
    origin_x = origin.get("x_axis") if isinstance(origin.get("x_axis"), str) else None
    origin_y = origin.get("y_axis") if isinstance(origin.get("y_axis"), str) else None
    return CadMonolithAxesRead(
        x_pt=dict(axes.x_pt),
        y_pt=dict(axes.y_pt),
        x_mm=dict(axes.x_mm),
        y_mm=dict(axes.y_mm),
        origin_x_axis=origin_x,
        origin_y_axis=origin_y,
        rotation_deg=axes.rotation_deg,
        tilt_deg=axes.tilt_deg,
    )


def _region_grids(page: MonolithPageFile) -> list[CadMonolithRegionGridRead]:
    result: list[CadMonolithRegionGridRead] = []
    for view in page.diagnostics.region_candidates:
        confirmed = set(view.line_confirmed_marks)
        # Основная сетка уже входит в building_axes. Не рисовать её дважды.
        grids: Mapping[str, MonolithAxesMeta | None] = view.building_axes
        if not grids:
            grids = {"": view.axes}
        for key, grid in grids.items():
            warnings = list(view.marker_warnings)
            axes = None
            if grid is None:
                warnings.append(view.reason or "Сетка не найдена")
            else:
                missing = (grid.x_pt.keys() | grid.y_pt.keys()) - confirmed
                if missing:
                    warnings.append("Без подтверждения линией: " + ", ".join(sorted(missing)))
                axes = CadMonolithAxesRead(
                    x_pt=grid.x_pt,
                    y_pt=grid.y_pt,
                    rotation_deg=grid.rotation_deg,
                    tilt_deg=grid.tilt_deg,
                )
            result.append(
                CadMonolithRegionGridRead(
                    roi=view.roi, building=key or None, axes=axes, warnings=warnings
                )
            )
    return result


@dataclass(frozen=True, slots=True)
class _PreparedPage:
    page_index: int
    status: str
    sheet_kind: str
    extraction_mode: str
    building_keys: list[str]
    title: str | None
    elevation_m: float | None
    counts: dict[str, int]
    areas_m2: dict[str, float]
    has_mask_elements: bool
    mask_key: str | None
    mask_bytes: bytes | None
    binding_bytes: bytes | None
    opening_bytes: bytes | None
    review_bytes: bytes | None


def _has_existing_masks(existing: CadMonolithSheet) -> bool:
    return bool(
        existing.counts or existing.areas_m2 or existing.mask_status in ("ready", "approved")
    )


async def _read_stored_payload_or_none(
    storage: ObjectStorage, key: str | None
) -> _StoredMasksPayload | None:
    if not key:
        return None
    try:
        raw = await _read_storage_bytes(storage, key)
    except (ObjectNotFoundError, DomainError):
        return None
    try:
        return await asyncio.to_thread(_StoredMasksPayload.model_validate_json, raw)
    except ValidationError:
        return None


@dataclass
class MaskProtection:
    original: dict[int, str]
    edited: set[int]
    bindings: dict[str, str] = field(default_factory=dict)
    openings: dict[str, str] = field(default_factory=dict)
    previous_openings: dict[str, str] = field(default_factory=dict)
    plan_reviews: dict[str, str] = field(default_factory=dict)
    previous_plan_reviews: dict[str, str] = field(default_factory=dict)
    dropped: set[int] = field(default_factory=set)


def _previous_layout(
    payload: _StoredMasksPayload, page: MonolithPageFile, region: MonolithPageFile | None
) -> bytes | None:
    """Воспроизвести строго прежний формат; не округлять и не сортировать геометрию."""
    diag = page.diagnostics
    if region and diag.axis_checks:
        original = payload.model_copy(update={"region_grids": _region_grids(region)})
    elif (
        region is None
        and page.sheet.mode == "vector_hatch"
        and len(diag.region_candidates) == len(diag.view_scales) == 1
        and diag.region_candidates[0].axes == page.axes
        and page.axes
        and page.scale
        and list(diag.view_scales.values()) == [page.scale]
    ):
        elements = []
        for el in payload.elements:
            details = el.details.copy()
            if details.pop("roi", None) != 1 or details.get("view") != f"{page.page}.1":
                return None
            if el.element_class in {"slab_hole", "stairs", "review"}:
                details.pop("view")
            elements.append(el.model_copy(update={"details": details}))
        original = payload.model_copy(
            update={"elements": elements, "plan_regions_norm": [], "region_grids": []}
        )
    else:
        return None
    return original.model_dump_json().encode()


def _has_outlines(row: CadMonolithSheet) -> bool:
    """Есть построенные контуры, а не одни знаки проёмов и зоны лестниц для проверки."""
    counts = {k: n for k, n in row.counts.items() if k not in ("stair_review", "shaft_review")}
    return bool(row.polygons_storage_key) and (any(counts.values()) or bool(row.areas_m2))


_MARK_STATUSES: Final = {"ready": "Контуры готовы", "approved": "Принято"}


def _human_notes(result: Mapping[str, object], row: CadMonolithSheet) -> list[str]:
    """Заметки листа, кроме пометок сборки: пересчитываемых и записанных при публикации.

    У публикаций без `auto_notes` пометки сборки от слов человека не отличить: остаются все.
    """
    stored = result.get("auto_notes")
    auto = stored.get(str(row.page_index)) if isinstance(stored, dict) else None
    known = auto if isinstance(auto, list) else []
    return [v for v in row.qa_notes if v not in known and not is_recomputed_note(v)]


def _marks(result: Mapping[str, object], row: CadMonolithSheet, edited: set[int]) -> list[str]:
    """Неснятые отметки человека на листе без контуров.

    Важно нынешнее содержимое листа, а не факт правки: убрал человек своё — держать нечего.
    """
    if _has_outlines(row):
        return []
    touched = row.page_index in edited
    marks = _human_notes(result, row) if touched else []
    for i, frame in enumerate(row.review_frames or [], 1):
        if not frame.get("resolved"):
            marks.append(f"Рамка №{i}: {frame.get('comment') or 'без текста'}")
    if touched and row.mask_status in _MARK_STATUSES:
        marks.append(f"Статус «{_MARK_STATUSES[row.mask_status]}»")
    return marks


def _check_replacement(
    job: Job,
    result: Mapping[str, object],
    revision: DocumentRevision,
    document: MonolithPagesFile,
    rows: list[CadMonolithSheet],
    notes: dict[int, list[str]],
) -> MaskProtection:
    """Замена комплекта по правилам ADR-0059: тот же PDF и маски на каждом прежнем листе.

    Лист без контуров, который новый движок планом не считает, из реестра уходит. Если на нём
    есть неснятая отметка человека, действует прежний комплект: молча терять её нельзя.
    """
    if result.get("input_sha256") != revision.source_sha256 or result.get("processed_pages") != [
        row.page_index for row in rows
    ]:
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY, "Листы не совпадают с сохранёнными контурами КР"
        )
    found = {p.page for p in document.pages}
    built = {p.page for p in document.pages if any(el.polygons_pt for el in p.elements)}
    outlined = {row.page_index for row in rows if _has_outlines(row)}
    edited = _int_pages(job.payload.get("edited_pages"))
    marked = {row.page_index for row in rows if _marks(result, row, edited)}
    gone = {row.page_index for row in rows} - found
    for title, missing, advice in (
        ("Нет новых контуров на страницах", outlined - built, ""),
        (
            "Не найдены прежние листы с замечаниями на страницах",
            gone & marked,
            ". Откройте лист, нажмите «Снять отметки» и постройте контуры тома заново",
        ),
    ):
        if missing:
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY,
                f"{title} {', '.join(map(str, sorted(missing)))}. "
                f"Сохранены прежние контуры{advice}",
            )
    for row in rows:
        n = row.page_index
        if n in outlined or n in edited:
            kept = _human_notes(result, row)
            notes[n] = list(dict.fromkeys([*kept, *notes.get(n, [])]))
        else:
            notes.setdefault(n, [])
    return MaskProtection({}, edited, dropped=gone)


async def check_auto_publication(
    session: AsyncSession,
    job: Job,
    revision: DocumentRevision,
    document: MonolithPagesFile,
    model_pages: list[int],
    notes: dict[int, list[str]],
) -> MaskProtection:
    """Под блокировкой ревизии сверить базу перезапуска, вернуть защищённые SHA масок."""
    await session.get(DocumentRevision, revision.id, with_for_update=True)
    await _check_current_revision(session, revision)
    if job.workspace_id is None or job.project_id is None:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
    current = await latest_job(
        session, workspace_id=job.workspace_id, project_id=job.project_id, revision_id=revision.id
    )
    rows = await _auto_rows(session, revision.id)
    if (
        not current
        or current.id != job.id
        or _row_versions(rows) != job.payload.get("row_versions", {})
        or any(row.mask_status == "approved" for row in rows)
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Листы изменились во время авторазбора")
    if not rows and not job.payload.get("previous_job_id"):
        return MaskProtection({}, set())
    previous = await published_masks(session, job)
    if not previous or not previous.finished_at:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Нет предыдущего авторазбора")
    result = cad_service.current_result(previous)
    if job.payload.get("replace_masks") is True:
        return _check_replacement(job, result, revision, document, rows, notes)
    # Побайтовая защита — для повторов, поставленных до разрешения заменять контуры.
    protected = _int_pages(result.get("model_pages"))
    hashes = result.get("polygons_sha256")
    bindings = result.get("binding_sha256", {})
    previous_openings = result.get("opening_reviews_sha256", {})
    previous_reviews = result.get("plan_reviews_sha256", {})
    if (
        result.get("input_sha256") != revision.source_sha256
        or result.get("processed_pages") != [row.page_index for row in rows]
        or not {row.page_index for row in rows} <= {p.page for p in document.pages}
        or not protected
        or not protected.issubset(model_pages)
        or not isinstance(hashes, dict)
        or any(
            not isinstance(hashes.get(str(n)), str) or not _SHA256_RE.fullmatch(hashes[str(n)])
            for n in protected
        )
        or not isinstance(bindings, dict)
        or not bindings.keys() <= {str(n) for n in protected}
        or any(not isinstance(v, str) or not _SHA256_RE.fullmatch(v) for v in bindings.values())
        or any(
            not isinstance(layer, dict)
            or not layer.keys() <= {str(row.page_index) for row in rows}
            or any(not isinstance(v, str) or not _SHA256_RE.fullmatch(v) for v in layer.values())
            for layer in (previous_openings, previous_reviews)
        )
    ):
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Новый разбор не покрывает прежние листы")
    edited = _int_pages(job.payload.get("edited_pages"))
    for row in rows:
        n = row.page_index
        if n in protected or n in edited:
            kept = [v for v in row.qa_notes if not is_recomputed_note(v)]
            notes[n] = list(dict.fromkeys([*kept, *notes.get(n, [])]))
        elif n not in notes:
            notes[n] = []
    return MaskProtection(
        {n: hashes[str(n)] for n in protected},
        edited,
        dict(bindings),
        previous_openings=previous_openings,
        previous_plan_reviews=previous_reviews,
    )


def _check_axis_spans(
    spans: list[CadMonolithAxisSpan],
    grids: list[CadMonolithRegionGridRead],
    regions: list[list[float]],
    size: list[float],
    rotation: int,
) -> None:
    seen: set[tuple[int, str]] = set()
    common: dict[tuple[int, bool], list[tuple[int, float]]] = {}
    for span in spans:
        if span.roi > len(regions) or (span.roi, span.label) in seen:
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Неоднозначная ось плана")
        seen.add((span.roi, span.label))
        left, top, right, bottom = regions[span.roi - 1]
        local = [g.axes for g in grids if g.roi == span.roi and g.axes]
        if (
            len({a.rotation_deg for a in local}) != 1
            or local[0].rotation_deg not in (0, 90)
            or not all(left <= x <= right and top <= y <= bottom for x, y in (span.start, span.end))
        ):
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Ось вне своего вида")
        # Номер координаты, постоянной вдоль линии, на повёрнутой странице.
        dim = int(span.start[1] == span.end[1])
        horizontal = bool(dim) != (rotation in (90, 270))
        numeric = horizontal == (local[0].rotation_deg == 90)
        positions = [a.x_pt if numeric else a.y_pt for a in local]
        owners = [row[span.label] for row in positions if span.label in row]
        if owners:
            pos = owners[0]
            x, y = (0.0, pos) if horizontal else (pos, 0.0)
            norm = normalize_point_from_mediabox(x, y, size, rotation)
            if len(owners) != 1 or abs(norm[dim] - span.start[dim]) * size[dim] > 0.25:
                raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Смещение оси относительно сетки")
            continue
        if (
            len(local) < 2
            or not span.paired
            or not re.fullmatch(r"[1-9][0-9]{0,2}" if numeric else r"[А-Я]", span.label)
            or any("/" not in label for a in local for label in a.x_pt.keys() | a.y_pt.keys())
        ):
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Нет опоры для общей оси")
        order = int(span.label) if numeric else ord(span.label)
        common.setdefault((span.roi, numeric), []).append((order, span.start[dim]))
    for series in common.values():
        series.sort()
        if len(series) < 2 or not (
            all(a[1] < b[1] for a, b in pairwise(series))
            or all(a[1] > b[1] for a, b in pairwise(series))
        ):
            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Нарушен порядок общих осей")


async def publish_pages(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    job_id: uuid.UUID,
    attempt: int,
    document: MonolithPagesFile,
    extra_qa_notes: dict[int, list[str]] | None = None,
    force_needs_review: set[int] | None = None,
    axes_only: bool = False,
    region_contexts: Mapping[int, SheetRegionContext] | None = None,
    region_document: MonolithPagesFile | None = None,
    protected_masks: MaskProtection | None = None,
) -> tuple[int, dict[int, str]]:
    """Сохранить маски листов в MinIO и атомарно сделать upsert строк `cad_monolith_sheets`.

    Сначала проверяются размеры всех масок, затем загружаются объекты в хранилище, затем
    в savepoint (`begin_nested`) выполняются upsert-запросы. При сбое загруженные объекты
    удаляются, а savepoint откатывается.
    Возвращает `(число опубликованных листов, {page_index: polygons_sha256})`.
    """
    existing_by_page: dict[int, CadMonolithSheet] = {}
    local_pages = {p.page: p for p in region_document.pages} if region_document else {}
    protected = protected_masks.original if protected_masks else {}
    if document.pages and (axes_only or region_contexts or protected):
        page_nums = [p.page for p in document.pages]
        existing_rows = (
            await session.scalars(
                select(CadMonolithSheet).where(
                    CadMonolithSheet.revision_id == revision_id,
                    CadMonolithSheet.page_index.in_(page_nums),
                )
            )
        ).all()
        existing_by_page = {row.page_index: row for row in existing_rows}

    initial_keys = {n: row.polygons_storage_key for n, row in existing_by_page.items()}
    prepared: list[_PreparedPage] = []
    for page_item in document.pages:
        page_index = page_item.page
        axes_read = _extract_axes_read(page_item.axes)
        scale_confirmed = bool(page_item.scale.confirmed) if page_item.scale is not None else False
        scale_source = page_item.scale.source if page_item.scale is not None else None
        mm_per_pt = page_item.scale.mm_per_pt if page_item.scale is not None else None
        region_ctx = region_contexts.get(page_index) if region_contexts is not None else None
        plan_regions_norm = (
            [list(box) for box in region_ctx.plan_regions_norm] if region_ctx is not None else []
        )

        page_size_pt = list(page_item.diagnostics.page_size_pt)
        rotation = page_item.diagnostics.rotation
        local = local_pages.get(page_index)
        grids: list[CadMonolithRegionGridRead] = []
        if (
            local is None
            and not axes_only
            and not plan_regions_norm
            and page_item.sheet.mode == "vector_hatch"
            and page_item.diagnostics.region_candidates
            and page_item.diagnostics.view_scales
        ):
            local = page_item
            plan_regions_norm = [v.bounds_norm for v in page_item.diagnostics.region_candidates]
        if local is not None:
            if (
                local.diagnostics.page_size_pt != page_size_pt
                or local.diagnostics.rotation != rotation
                or [v.bounds_norm for v in local.diagnostics.region_candidates] != plan_regions_norm
            ):
                raise DomainError(
                    ErrorCode.CAD_ENGINE_FAILED, "Разные рамки листа и локальных осей"
                )
            checks = page_item.diagnostics.axis_checks
            if checks:
                diag = local.diagnostics.model_copy(update={"region_candidates": checks})
                local = local.model_copy(update={"diagnostics": diag})
            grids = _region_grids(local)
            for grid in grids:
                key = f"{grid.roi}.{grid.building}" if grid.building else str(grid.roi)
                scale = page_item.diagnostics.view_scales.get(key)
                if scale is not None:
                    grid.mm_per_pt = scale.mm_per_pt
                    grid.scale_source = scale.source
        elif not axes_only and plan_regions_norm and page_index in initial_keys:
            prior = await _read_stored_payload_or_none(storage, initial_keys[page_index])
            if (
                prior is not None
                and prior.page_size_pt == page_size_pt
                and prior.rotation == rotation
                and prior.plan_regions_norm == plan_regions_norm
            ):
                grids = prior.region_grids
        window_pt = (
            None
            if page_item.diagnostics.window_pt is None
            else list(page_item.diagnostics.window_pt)
        )

        if axes_only:
            mask_elements: list[CadMonolithMaskElementRead] = []
            existing_row = existing_by_page.get(page_index)
            has_overlay_meta = axes_read is not None or bool(plan_regions_norm)
            if existing_row is not None and _has_existing_masks(existing_row):
                existing_payload = (
                    await _read_stored_payload_or_none(storage, existing_row.polygons_storage_key)
                    if has_overlay_meta
                    else None
                )
                if existing_payload is not None:
                    if (
                        page_size_pt
                        and existing_payload.page_size_pt
                        and (
                            page_size_pt != existing_payload.page_size_pt
                            or rotation != existing_payload.rotation
                        )
                    ):
                        raise DomainError(
                            ErrorCode.CAD_ENGINE_FAILED, "Рамки контуров и осей не совпадают"
                        )
                    mask_elements = list(existing_payload.elements)
                    if not page_size_pt and existing_payload.page_size_pt:
                        page_size_pt = list(existing_payload.page_size_pt)
                        rotation = existing_payload.rotation
                    if window_pt is None and existing_payload.window_pt is not None:
                        window_pt = list(existing_payload.window_pt)
                    should_store_payload = True
                else:
                    should_store_payload = False
            else:
                should_store_payload = has_overlay_meta
        else:
            mask_elements = [
                CadMonolithMaskElementRead(
                    id=element.id,
                    element_class=element.element_class,
                    area_m2=element.area_m2,
                    polygons_pt=element.polygons_pt,
                    details=dict(element.details),
                )
                for element in page_item.elements
                if element.polygons_pt
            ]
            should_store_payload = bool(mask_elements or grids) or axes_read is not None

        mask_key: str | None = None
        mask_bytes: bytes | None = None
        binding_bytes = None
        payload = None
        if should_store_payload:
            payload = _StoredMasksPayload(
                page_size_pt=page_size_pt,
                rotation=rotation,
                window_pt=window_pt,
                elements=mask_elements,
                axes=axes_read,
                scale_confirmed=scale_confirmed,
                scale_source=scale_source,
                mm_per_pt=mm_per_pt,
                plan_regions_norm=plan_regions_norm,
                region_grids=grids,
            )
            raw_json = payload.model_dump_json().encode("utf-8")
            if len(raw_json) > cad_service.MAX_JSON_ARTIFACT_BYTES:
                raise DomainError(
                    ErrorCode.CAD_ENGINE_FAILED,
                    f"Файл контуров листа {page_index} превышает допустимый размер",
                )
            mask_key = masks_storage_key(
                workspace_id, project_id, revision_id, job_id, attempt, page_index
            )
            mask_bytes = raw_json

        if protected_masks and page_index in protected:
            expected = protected[page_index]
            binding = protected_masks.bindings.get(str(page_index))
            digest = hashlib.sha256(mask_bytes).hexdigest() if mask_bytes else None
            if digest != expected and payload and digest:
                # Отдельная привязка для просмотра. Исходный полистовой формат
                # сохраняем, только если его SHA воспроизведён.
                binding_bytes = mask_bytes
                mask_bytes = _previous_layout(payload, page_item, local_pages.get(page_index))
                protected_masks.bindings[str(page_index)] = digest
            if (
                not mask_bytes
                or hashlib.sha256(mask_bytes).hexdigest() != expected
                or (binding is not None and digest != binding)
            ):
                raise DomainError(
                    ErrorCode.CAD_RESULT_NOT_READY,
                    f"Изменились контуры или привязка листа {page_index}. "
                    "Сохранены прежние контуры",
                )
            previous_key = initial_keys.get(page_index)
            try:
                if (
                    not previous_key
                    or await _read_storage_bytes(storage, previous_key) != mask_bytes
                ):
                    raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Повреждён исходный лист")
                if (
                    binding
                    and await _read_storage_bytes(storage, previous_key + ".binding.json")
                    != binding_bytes
                ):
                    raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Повреждена привязка листа")
                previous_overlay = protected_masks.previous_openings.get(str(page_index))
                previous_review = protected_masks.previous_plan_reviews.get(str(page_index))
                if previous_review:
                    old_review = await _read_storage_bytes(storage, previous_key + ".review.json")
                    if hashlib.sha256(old_review).hexdigest() != previous_review:
                        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Повреждён слой сверки")
                if previous_overlay:
                    overlay_bytes = await _read_storage_bytes(
                        storage, previous_key + ".openings.json"
                    )
                    if hashlib.sha256(overlay_bytes).hexdigest() != previous_overlay:
                        raise DomainError(
                            ErrorCode.CAD_RESULT_NOT_READY, "Повреждены знаки проёмов"
                        )
            except ObjectNotFoundError as exc:
                raise DomainError(
                    ErrorCode.CAD_RESULT_NOT_READY, "Нет исходных контуров листа"
                ) from exc

        sheet_kind = normalize_sheet_kind(page_item.sheet.kind)
        extraction_mode = normalize_extraction_mode(page_item.sheet.mode, sheet_kind)
        if (
            page_item.axes is not None
            and page_item.axes.coord_base is not None
            and page_item.axes.coord_base.buildings
        ):
            building_keys = sorted(str(key) for key in page_item.axes.coord_base.buildings)
        else:
            building_keys = sorted(
                {g.building for g in grids if g.building}
                | {
                    str(key)
                    for cand in page_item.diagnostics.region_candidates
                    for key in cand.building_axes
                    if key
                }
            )
        title = page_item.sheet.title[:500] if page_item.sheet.title is not None else None
        elevation_m = _extract_elevation_m(page_item.sheet.title_elevations)
        counts = (
            {}
            if (axes_only or not mask_elements)
            else {cls_name: int(total.n) for cls_name, total in page_item.totals.items()}
        )
        review_bytes = None
        spans = page_item.diagnostics.axis_spans
        stairs = page_item.diagnostics.raster_stairs
        if (spans or stairs) and protected_masks and mask_bytes:
            _check_axis_spans(spans, grids, plan_regions_norm, page_size_pt, rotation)
            if stairs:
                # Ступени читаются из тайлов: они есть и на смешанном листе.
                if extraction_mode not in ("revit_raster_tiles", "mixed") or len(
                    {(s.roi, s.bounds_pt) for s in stairs}
                ) != len(stairs):
                    raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Проверьте источник лестниц")
                for zone in stairs:
                    if zone.roi > len(plan_regions_norm) or not any(
                        g.roi == zone.roi and g.mm_per_pt for g in grids
                    ):
                        raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Нет вида лестницы")
                    left, top, right, bottom = plan_regions_norm[zone.roi - 1]
                    x0, y0, x1, y1 = zone.bounds_pt
                    for a, b in ((x0, y0), (x1, y1)):
                        u, v = normalize_point_from_mediabox(a, b, page_size_pt, rotation)
                        if not (left <= u <= right and top <= v <= bottom):
                            raise DomainError(ErrorCode.CAD_ENGINE_FAILED, "Лестница вне вида")
                counts["stair_review"] = len(stairs)
            review_bytes = _PlanReview(axes=spans, stairs=stairs).model_dump_json().encode()
        opening_bytes = None
        reviews = cad_stairs.unpaired_opening_reviews(page_item.diagnostics)
        if reviews and protected_masks and mask_bytes:
            opening_bytes = _OPENINGS.dump_json(reviews)
            counts["shaft_review"] = len(reviews)
        areas_m2 = (
            {}
            if (axes_only or not mask_elements)
            else {
                cls_name: float(total.area_m2)
                for cls_name, total in page_item.totals.items()
                if total.area_m2 is not None
            }
        )
        prepared.append(
            _PreparedPage(
                page_index=page_index,
                status=page_item.status,
                sheet_kind=sheet_kind,
                extraction_mode=extraction_mode,
                building_keys=building_keys,
                title=title,
                elevation_m=elevation_m,
                counts=counts,
                areas_m2=areas_m2,
                has_mask_elements=bool(mask_elements),
                mask_key=mask_key,
                mask_bytes=mask_bytes,
                binding_bytes=binding_bytes,
                opening_bytes=opening_bytes,
                review_bytes=review_bytes,
            )
        )

    uploaded_keys: list[str] = []
    polygons_sha256: dict[int, str] = {}
    stored_keys: dict[int, str] = {}
    try:
        for item in prepared:
            if item.mask_key is not None and item.mask_bytes is not None:
                stored = await storage.put_bytes(
                    item.mask_key,
                    item.mask_bytes,
                    content_type="application/json",
                    original_filename=f"p{item.page_index:04d}.json",
                )
                uploaded_keys.append(stored.key)
                if item.page_index in protected and stored.sha256 != protected[item.page_index]:
                    raise DomainError(
                        ErrorCode.CAD_RESULT_NOT_READY,
                        "Контуры листа изменились во время сохранения",
                    )
                stored_keys[item.page_index] = stored.key
                polygons_sha256[item.page_index] = stored.sha256
                if item.binding_bytes is not None and protected_masks:
                    supplement = await storage.put_bytes(
                        item.mask_key + ".binding.json",
                        item.binding_bytes,
                        content_type="application/json",
                        original_filename=f"p{item.page_index:04d}.binding.json",
                    )
                    uploaded_keys.append(supplement.key)
                    if supplement.sha256 != protected_masks.bindings[str(item.page_index)]:
                        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Не совпал SHA привязки")
                if item.review_bytes and protected_masks:
                    review_file = await storage.put_bytes(
                        item.mask_key + ".review.json",
                        item.review_bytes,
                        content_type="application/json",
                        original_filename=f"p{item.page_index:04d}.review.json",
                    )
                    uploaded_keys.append(review_file.key)
                    if review_file.sha256 != hashlib.sha256(item.review_bytes).hexdigest():
                        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Не совпал SHA сверки")
                    protected_masks.plan_reviews[str(item.page_index)] = review_file.sha256
                if item.opening_bytes and protected_masks:
                    overlay = await storage.put_bytes(
                        item.mask_key + ".openings.json",
                        item.opening_bytes,
                        content_type="application/json",
                        original_filename=f"p{item.page_index:04d}.openings.json",
                    )
                    uploaded_keys.append(overlay.key)
                    if overlay.sha256 != hashlib.sha256(item.opening_bytes).hexdigest():
                        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Не совпал SHA проёмов")
                    protected_masks.openings[str(item.page_index)] = overlay.sha256

        now = datetime.now(UTC)
        async with session.begin_nested():
            if protected_masks and protected_masks.dropped:
                await session.execute(
                    delete(CadMonolithSheet).where(
                        CadMonolithSheet.revision_id == revision_id,
                        CadMonolithSheet.page_index.in_(protected_masks.dropped),
                    )
                )
            for item in prepared:
                storage_key = stored_keys.get(item.page_index)
                page_force_review = bool(
                    force_needs_review and item.page_index in force_needs_review
                )
                page_notes = (
                    extra_qa_notes.get(item.page_index) if extra_qa_notes is not None else None
                )
                existing = (
                    await session.scalars(
                        select(CadMonolithSheet)
                        .where(
                            CadMonolithSheet.revision_id == revision_id,
                            CadMonolithSheet.page_index == item.page_index,
                        )
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).one_or_none()

                if (axes_only or region_contexts or protected) and (
                    (existing is None) != (item.page_index not in initial_keys)
                    or (
                        existing is not None
                        and initial_keys.get(item.page_index) != existing.polygons_storage_key
                    )
                ):
                    raise DomainError(
                        ErrorCode.CAD_ENGINE_FAILED, "Контуры изменились во время обновления осей"
                    )
                # Принято конкретное содержимое, а не номер страницы. Сверяем под
                # блокировкой строки, включая сетку, масштаб и границы плана.
                same_approved = False
                if (
                    existing is not None
                    and existing.mask_status == "approved"
                    and item.mask_bytes is not None
                    and existing.polygons_storage_key
                ):
                    try:
                        previous = await _read_storage_bytes(storage, existing.polygons_storage_key)
                    except (ObjectNotFoundError, DomainError):
                        previous = None
                    same_approved = previous == item.mask_bytes and (
                        axes_only
                        or (
                            existing.counts == item.counts
                            and existing.areas_m2 == item.areas_m2
                            and existing.building_keys == item.building_keys
                            and existing.elevation_m == item.elevation_m
                        )
                    )
                if axes_only:
                    if existing is not None:
                        if _has_existing_masks(existing):
                            if storage_key is not None:
                                if existing.mask_status == "approved" and not same_approved:
                                    existing.mask_status = "needs_review"
                                existing.polygons_storage_key = storage_key
                            if item.building_keys:
                                existing.building_keys = item.building_keys
                            if item.title is not None:
                                existing.title = item.title
                            if item.elevation_m is not None:
                                existing.elevation_m = item.elevation_m
                            if page_notes is not None:
                                existing.qa_notes = list(page_notes)
                            existing.updated_at = now
                        else:
                            existing.sheet_kind = item.sheet_kind
                            existing.extraction_mode = item.extraction_mode
                            existing.mask_status = "pending"
                            existing.building_keys = item.building_keys
                            existing.title = item.title
                            existing.elevation_m = item.elevation_m
                            existing.counts = {}
                            existing.areas_m2 = {}
                            existing.polygons_storage_key = storage_key
                            if page_notes is not None:
                                existing.qa_notes = list(page_notes)
                            existing.updated_at = now
                    else:
                        session.add(
                            CadMonolithSheet(
                                workspace_id=workspace_id,
                                project_id=project_id,
                                revision_id=revision_id,
                                page_index=item.page_index,
                                sheet_kind=item.sheet_kind,
                                extraction_mode=item.extraction_mode,
                                mask_status="pending",
                                building_keys=item.building_keys,
                                title=item.title,
                                elevation_m=item.elevation_m,
                                counts={},
                                areas_m2={},
                                polygons_storage_key=storage_key,
                                qa_notes=list(page_notes) if page_notes else [],
                                updated_at=now,
                            )
                        )
                    continue

                computed_status = (
                    "ready"
                    if (
                        item.status == "ok"
                        and storage_key is not None
                        and item.has_mask_elements
                        and not page_force_review
                    )
                    else "needs_review"
                )
                if existing and protected_masks and item.page_index in protected_masks.edited:
                    if existing.mask_status == "needs_review":
                        computed_status = "needs_review"
                    elif (
                        existing.mask_status == "ready"
                        and item.page_index in protected
                        and protected_masks.previous_openings.get(str(item.page_index))
                        == protected_masks.openings.get(str(item.page_index))
                        and protected_masks.previous_plan_reviews.get(str(item.page_index))
                        == protected_masks.plan_reviews.get(str(item.page_index))
                        and set(page_notes or []) <= set(existing.qa_notes)
                    ):
                        computed_status = "ready"
                if existing is not None:
                    mask_status = (
                        "approved"
                        if same_approved and computed_status == "ready"
                        else computed_status
                    )
                    existing.sheet_kind = item.sheet_kind
                    existing.extraction_mode = item.extraction_mode
                    existing.mask_status = mask_status
                    existing.building_keys = item.building_keys
                    existing.title = item.title
                    existing.elevation_m = item.elevation_m
                    existing.counts = item.counts
                    existing.areas_m2 = item.areas_m2
                    existing.polygons_storage_key = storage_key
                    if page_notes is not None:
                        existing.qa_notes = list(page_notes)
                    existing.updated_at = now
                else:
                    session.add(
                        CadMonolithSheet(
                            workspace_id=workspace_id,
                            project_id=project_id,
                            revision_id=revision_id,
                            page_index=item.page_index,
                            sheet_kind=item.sheet_kind,
                            extraction_mode=item.extraction_mode,
                            mask_status=computed_status,
                            building_keys=item.building_keys,
                            title=item.title,
                            elevation_m=item.elevation_m,
                            counts=item.counts,
                            areas_m2=item.areas_m2,
                            polygons_storage_key=storage_key,
                            qa_notes=list(page_notes) if page_notes else [],
                            updated_at=now,
                        )
                    )
            await session.flush()
    except Exception:
        for key in uploaded_keys:
            with contextlib.suppress(Exception):
                await storage.delete(key)
        raise

    return len(prepared), polygons_sha256


def _row_has_masks(row: CadMonolithSheet) -> bool:
    """Есть ли у листа опубликованные полигоны масок (а не только оси/ROI без элементов)."""
    if not row.polygons_storage_key or row.mask_status in ("pending", "failed"):
        return False
    return any(count > 0 for count in row.counts.values()) or bool(row.areas_m2)


def sheet_to_read(
    row: CadMonolithSheet,
    *,
    has_axes: bool,
    has_mask_3d: bool = False,
    scale_confirmed: bool = False,
    has_plan_region: bool = False,
    ai_reviewed: bool = False,
    marks: Sequence[str] = (),
    snapshot_id: uuid.UUID | None = None,
) -> CadMonolithSheetRead:
    """Преобразовать ORM-запись листа монолита в контракт ответа."""
    return CadMonolithSheetRead(
        id=row.id,
        revision_id=row.revision_id,
        page_index=row.page_index,
        sheet_kind=row.sheet_kind,
        extraction_mode=row.extraction_mode,
        mask_status=row.mask_status,
        building_keys=list(row.building_keys),
        title=row.title,
        elevation_m=row.elevation_m,
        counts=dict(row.counts),
        areas_m2=dict(row.areas_m2),
        has_masks=_row_has_masks(row),
        has_mask_3d=has_mask_3d and _row_has_masks(row),
        has_axes=has_axes,
        scale_confirmed=scale_confirmed,
        has_plan_region=has_plan_region,
        ai_reviewed=ai_reviewed,
        qa_notes=list(row.qa_notes),
        guide_progress=(
            CadGuideProgress.model_validate(row.guide_progress)
            if snapshot_id
            and row.guide_progress
            and row.guide_progress.get("snapshot_id") == str(snapshot_id)
            else None
        ),
        review_frames=[CadMonolithFrameRead.model_validate(f) for f in row.review_frames or []],
        marks=list(marks),
        updated_at=row.updated_at,
    )


def _int_pages(raw: object) -> set[int]:
    if not isinstance(raw, list):
        return set()
    return {int(item) for item in raw if type(item) is int and item >= 1}


def _profile_summary_from_job(job: Job) -> CadMonolithProfileSummaryRead | None:
    result = cad_service.current_result(job)
    raw = result.get("profile")
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    source = raw.get("source")
    digest = raw.get("sha256")
    if not (
        isinstance(name, str)
        and name
        and isinstance(source, str)
        and source
        and isinstance(digest, str)
        and digest
    ):
        return None
    raw_samples = raw.get("sample_pages")
    sample_pages = (
        [int(p) for p in raw_samples if type(p) is int and p >= 1]
        if isinstance(raw_samples, list)
        else []
    )
    raw_keys = raw.get("overridden_keys")
    overridden_keys = (
        [str(k) for k in raw_keys if isinstance(k, str)] if isinstance(raw_keys, list) else []
    )
    return CadMonolithProfileSummaryRead(
        name=name,
        source=source,
        sha256=digest,
        sample_pages=sample_pages,
        overridden_keys=overridden_keys,
        job_id=job.id,
    )


async def _confirmed_convert_scale_pages(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> set[int]:
    """Номера страниц (1-based) с подтверждённым масштабом из последних `cad_pdf_convert`."""
    stmt = (
        select(Job)
        .where(
            Job.workspace_id == workspace_id,
            Job.project_id == project_id,
            Job.job_type == JobType.CAD_PDF_CONVERT,
            Job.status == JobStatus.SUCCEEDED,
            Job.payload["revision_id"].astext == str(revision_id),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
    )
    convert_jobs = list((await session.scalars(stmt)).all())
    seen_pages: set[int] = set()
    confirmed_pages: set[int] = set()
    for convert_job in convert_jobs:
        result = cad_service.current_result(convert_job)
        raw_pages = result.get("pages")
        if not isinstance(raw_pages, list):
            continue
        for page_entry in raw_pages:
            if not isinstance(page_entry, dict):
                continue
            page_index = page_entry.get("index")
            if type(page_index) is not int or page_index < 0:
                continue
            page_num = page_index + 1
            if page_num in seen_pages:
                continue
            seen_pages.add(page_num)
            views = page_entry.get("views")
            if not isinstance(views, list):
                continue
            if any(
                isinstance(view, dict)
                and view.get("scale_status") == _ACCEPTED_SCALE_STATUS
                and view.get("scale_source") in _ACCEPTED_SCALE_SOURCES
                for view in views
            ):
                confirmed_pages.add(page_num)
    return confirmed_pages


async def _sheet_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, list[CadMonolithSheet]]:
    stmt = (
        select(CadMonolithSheet)
        .where(
            CadMonolithSheet.workspace_id == workspace_id,
            CadMonolithSheet.project_id == project_id,
            CadMonolithSheet.revision_id.in_(revision_ids),
        )
        .order_by(CadMonolithSheet.revision_id, CadMonolithSheet.page_index)
    )
    rows: dict[uuid.UUID, list[CadMonolithSheet]] = {rid: [] for rid in revision_ids}
    for row in await session.scalars(stmt):
        rows[row.revision_id].append(row)
    return rows


async def project_mask_sheets(
    session: AsyncSession, project: Project
) -> AsyncIterator[tuple[Job, DocumentRevision, CadMonolithRevisionRead]]:
    """Последний успешный снимок каждой актуальной ревизии, от новых к старым."""
    # Новая ревизия скрывает старую даже до первого разбора масок.
    current_ids = (
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == project.id)
        .distinct(DocumentRevision.document_id)
        .order_by(
            DocumentRevision.document_id,
            DocumentRevision.created_at.desc(),
            DocumentRevision.id.desc(),
        )
    )
    revision_key = Job.payload["revision_id"].astext
    jobs = (
        select(Job)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_MONOLITH,
        )
        .distinct(revision_key)
        .order_by(revision_key, Job.created_at.desc(), Job.id.desc())
        .execution_options(populate_existing=True)
    )
    snapshot_ids = jobs.with_only_columns(Job.id).where(
        Job.status == JobStatus.SUCCEEDED,
        Job.payload["stage_mode"].astext.in_(MASK_MODES),
    )
    result = await session.execute(
        select(Job, DocumentRevision)
        .join_from(Job, DocumentRevision, revision_key == cast(DocumentRevision.id, String))
        .where(Job.id.in_(snapshot_ids), DocumentRevision.id.in_(current_ids))
        .order_by(Job.created_at.desc(), Job.id.desc())
        .execution_options(populate_existing=True)
    )
    snapshots = result.tuples().all()
    if not snapshots:
        return
    rows = await _sheet_rows(
        session,
        workspace_id=project.workspace_id,
        project_id=project.id,
        revision_ids=[revision.id for _, revision in snapshots],
    )
    # Проверяем и последнее задание любого режима, в том числе незавершённый пересчёт.
    latest_jobs = await session.scalars(jobs.where(revision_key.in_([str(rid) for rid in rows])))
    latest_by_revision = {job.payload["revision_id"]: job for job in latest_jobs}
    for snapshot, revision in snapshots:
        latest = latest_by_revision.get(str(revision.id))
        if latest is None or _publication_id(latest) != snapshot.id:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        report = _published_report(revision.id, rows[revision.id], latest, snapshot)
        yield snapshot, revision, report


async def list_revision_sheets(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> CadMonolithRevisionRead:
    """Вернуть сводку, список листов монолита, профиль тома и прогресс 4 этапов."""
    rows = await _sheet_rows(
        session, workspace_id=workspace_id, project_id=project_id, revision_ids=[revision_id]
    )

    jobs_stmt = (
        select(Job)
        .where(
            Job.job_type == JobType.CAD_MONOLITH,
            Job.workspace_id == workspace_id,
            Job.project_id == project_id,
            Job.payload["revision_id"].astext == str(revision_id),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .execution_options(populate_existing=True)
    )
    monolith_jobs = list((await session.scalars(jobs_stmt)).all())
    latest = monolith_jobs[0] if monolith_jobs else None
    published = await published_masks(session, latest)
    if published is not None and latest is not None:
        return _published_report(revision_id, rows[revision_id], latest, published)

    region_contexts = await load_revision_region_contexts(session, revision_id=revision_id)
    plan_region_pages = {p for p, ctx in region_contexts.items() if ctx.plan_regions_norm}
    convert_scaled_pages = await _confirmed_convert_scale_pages(
        session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
    )
    return _revision_report(
        revision_id, rows[revision_id], monolith_jobs, None, plan_region_pages, convert_scaled_pages
    )


def _published_report(
    revision_id: uuid.UUID, rows: list[CadMonolithSheet], latest: Job, published: Job
) -> CadMonolithRevisionRead:
    # Во время пересчёта и после его ошибки листы описывает действующая публикация.
    plan_region_pages = (
        {r.page_index for r in rows}
        if published.payload.get("stage_mode") == "mask_snapshot"
        else _int_pages(cad_service.current_result(published).get("region_axis_pages"))
    )
    jobs = [published] if latest.id == published.id else [latest, published]
    return _revision_report(revision_id, rows, jobs, published, plan_region_pages, set())


def _revision_report(
    revision_id: uuid.UUID,
    rows: list[CadMonolithSheet],
    monolith_jobs: list[Job],
    published: Job | None,
    plan_region_pages: set[int],
    convert_scaled_pages: set[int],
) -> CadMonolithRevisionRead:
    latest = monolith_jobs[0] if monolith_jobs else None
    shown_job = published or latest
    shown_mode = shown_job.payload.get("stage_mode") if shown_job is not None else None
    snapshot = shown_mode == "mask_snapshot"
    auto = shown_mode == "auto_masks"

    running_modes: set[str] = set()
    axes_pages_set: set[int] = set()
    monolith_scaled_pages: set[int] = set()
    ai_reviewed_pages_set: set[int] = set()
    active_profile: CadMonolithProfileSummaryRead | None = None
    seen_results: set[int] = set()
    seen_regions: set[int] = set()
    unverified_regions: set[int] = set()
    multi_grid_pages: set[int] = set()
    model_pages: set[int] = set()

    for mjob in monolith_jobs:
        raw_mode = mjob.payload.get("stage_mode")
        mode_str = (
            raw_mode
            if isinstance(raw_mode, str)
            else ("ai_review" if mjob.payload.get("run_ai_review") else "full")
        )
        if mjob.status in (JobStatus.QUEUED, JobStatus.RUNNING):
            running_modes.add(mode_str)
            continue
        if mjob.status is not JobStatus.SUCCEEDED:
            continue
        result = cad_service.current_result(mjob)
        axes = _int_pages(result.get("axes_pages"))
        scales = _int_pages(result.get("scaled_pages"))
        reviewed = _int_pages(result.get("ai_reviewed_pages"))
        processed = _int_pages(result.get("processed_pages"))
        if not processed:
            processed = _int_pages(result.get("page_indexes")) or (axes | scales | reviewed)
        current = processed - seen_results
        if mode_str == "auto_masks":
            model_pages |= _int_pages(result.get("model_pages")) & current
        axes_pages_set |= axes & current
        monolith_scaled_pages |= scales & current
        ai_reviewed_pages_set |= reviewed & current
        seen_results |= processed
        region_pages = _int_pages(result.get("region_axis_pages")) - seen_regions
        unverified_regions |= region_pages - _int_pages(result.get("region_supported_pages"))
        multi_grid_pages |= region_pages & _int_pages(result.get("region_multi_grid_pages"))
        seen_regions |= region_pages
        if active_profile is None:
            active_profile = _profile_summary_from_job(mjob)

    # Масштаб страницы не доказывает масштаб каждого независимого вида.
    scaled_pages_set = (convert_scaled_pages | monolith_scaled_pages) - multi_grid_pages
    all_axes_pages = axes_pages_set - unverified_regions

    ready_count = sum(1 for row in rows if row.mask_status == "ready")
    review_count = sum(1 for row in rows if row.mask_status == "needs_review")
    approved_count = sum(1 for row in rows if row.mask_status == "approved")
    failed_count = sum(1 for row in rows if row.mask_status == "failed")
    masked_pages = sum(1 for row in rows if _row_has_masks(row))

    recognition_plan_pages = len(plan_region_pages)
    target_pages = {row.page_index for row in rows} | plan_region_pages
    total_target = len(target_pages)
    scaled_for_target = (scaled_pages_set & target_pages) if target_pages else set()
    axes_for_target = (all_axes_pages & target_pages) if target_pages else set()
    scaled_count = len(scaled_for_target) if target_pages else len(scaled_pages_set)
    axes_count = len(axes_for_target) if target_pages else len(all_axes_pages)
    stage1_both = (
        len(axes_for_target & scaled_for_target)
        if target_pages
        else len(all_axes_pages & scaled_pages_set)
    )
    ai_reviewed_count = (
        len(ai_reviewed_pages_set & target_pages) if target_pages else len(ai_reviewed_pages_set)
    )
    reconciliation_unlocked = (
        bool(rows)
        and not snapshot
        and not auto
        and not running_modes
        and stage1_both == total_target
        and approved_count == total_target
        and masked_pages == total_target
    )
    reconciliation_frozen = not reconciliation_unlocked

    # Этап 1: Масштаб и оси (координатная база)
    stage1_done = stage1_both
    stage1_status: _StageStatus
    if running_modes & {"axes_only", "auto_masks"}:
        stage1_status = "running"
    elif total_target > 0 and stage1_both == total_target:
        stage1_status = "ready"
    elif axes_count > 0 or scaled_count > 0:
        stage1_status = "needs_review"
    else:
        stage1_status = "not_started"

    # Этап 2: Шаблон монолита (ИИ) и прогон
    stage2_status: _StageStatus
    if running_modes & {"calibrate_profile", "apply_profile", "full", "auto_masks"}:
        stage2_status = "running"
    elif (
        masked_pages > 0
        and failed_count == 0
        and review_count == 0
        and masked_pages >= total_target
    ):
        stage2_status = "ready"
    elif masked_pages > 0 or active_profile is not None:
        stage2_status = "needs_review"
    else:
        stage2_status = "not_started"

    # Этап 3: ИИ-проверка и доработка монолита
    stage3_status: _StageStatus
    if "ai_review" in running_modes:
        stage3_status = "running"
    elif rows and approved_count == total_target:
        stage3_status = "ready"
    elif ai_reviewed_count > 0 or approved_count > 0 or review_count > 0:
        stage3_status = "needs_review"
    else:
        stage3_status = "not_started"

    stage2_detail = (
        f"Профиль: {active_profile.name} ({active_profile.source}), "
        f"листов с контурами: {masked_pages}/{total_target}"
        if active_profile is not None
        else f"Профиль не откалиброван, листов с контурами: {masked_pages}/{total_target}"
    )

    pipeline_stages = CadMonolithPipelineStagesRead(
        recognition_plan_pages=recognition_plan_pages,
        scaled_pages=scaled_count,
        axes_pages=axes_count,
        masked_pages=masked_pages,
        ai_reviewed_pages=ai_reviewed_count,
        approved_pages=approved_count,
        reconciliation_frozen=reconciliation_frozen,
        reconciliation_unlocked=reconciliation_unlocked,
        stages=[
            CadMonolithStageStatusRead(
                stage=1,
                key="scale_axes",
                title="Масштаб и оси (координатная база)",
                status=stage1_status,
                done=stage1_done,
                total=total_target,
                detail=(
                    f"Масштаб: {scaled_count}, оси: {axes_count}, "
                    f"планов из распознавания: {recognition_plan_pages}"
                ),
            ),
            CadMonolithStageStatusRead(
                stage=2,
                key="template_run",
                title="Контуры по видам" if snapshot or auto else "Шаблон монолита (ИИ) и расчёт",
                status="ready"
                if snapshot and not running_modes and masked_pages == total_target
                else stage2_status,
                done=masked_pages,
                total=total_target,
                detail=f"Листов с контурами: {masked_pages}" if snapshot else stage2_detail,
            ),
            CadMonolithStageStatusRead(
                stage=3,
                key="ai_refine",
                title="Проверка по PDF" if snapshot or auto else "ИИ-проверка и доработка монолита",
                status=stage3_status,
                done=approved_count,
                total=total_target,
                detail=f"Принято: {approved_count}/{total_target}"
                if snapshot or auto
                else (
                    f"Проверено ИИ: {ai_reviewed_count}, "
                    f"принято инженером: {approved_count}/{total_target}"
                ),
            ),
            CadMonolithStageStatusRead(
                stage=4,
                key="reconciliation",
                title="Сверка разделов",
                status="ready" if reconciliation_unlocked else "frozen",
                done=approved_count,
                total=total_target,
                detail="Предварительная сборка не участвует в сверке"
                if snapshot or auto
                else (
                    "Сверка разделов доступна: все контуры монолита приняты"
                    if reconciliation_unlocked
                    else "Сверка откроется, когда приняты все контуры монолита"
                ),
            ),
        ],
    )

    edited = edited_pages(published, rows) if published else set()
    publication = cad_service.current_result(published) if published else {}
    marks = {row.page_index: _marks(publication, row, edited) for row in rows if published}
    return CadMonolithRevisionRead(
        revision_id=revision_id,
        total_sheets=len(rows),
        ready_count=ready_count,
        review_count=review_count,
        approved_count=approved_count,
        failed_count=failed_count,
        sheets=[
            sheet_to_read(
                row,
                has_axes=row.page_index in all_axes_pages,
                has_mask_3d=snapshot or row.page_index in model_pages,
                scale_confirmed=row.page_index in scaled_pages_set,
                has_plan_region=row.page_index in plan_region_pages,
                ai_reviewed=row.page_index in ai_reviewed_pages_set,
                marks=marks.get(row.page_index, []),
                snapshot_id=published.id if published else None,
            )
            for row in rows
        ],
        latest_job=None if latest is None else job_to_read(latest),
        published_job_id=published.id if published else None,
        active_profile=active_profile,
        pipeline_stages=pipeline_stages,
        published_stage_mode=str(shown_mode) if published else None,
        # Том с перенесёнными без пересчёта листами одной версией не описывается.
        generator_version=recorded_version(published.payload.get("generator_version"))
        if published and not _int_pages(publication.get("legacy_view_pages"))
        else None,
        masks_built_at=published.finished_at if published else None,
        edited_sheets=sum(
            row.page_index in edited and (_has_outlines(row) or bool(marks.get(row.page_index)))
            for row in rows
        ),
    )


async def get_sheet(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    for_update: bool = False,
) -> CadMonolithSheet | None:
    """Найти запись листа монолита по пространству, проекту, ревизии и номеру страницы (1-based)."""
    stmt = select(CadMonolithSheet).where(
        CadMonolithSheet.workspace_id == workspace_id,
        CadMonolithSheet.project_id == project_id,
        CadMonolithSheet.revision_id == revision_id,
        CadMonolithSheet.page_index == page_index,
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await session.scalars(stmt)).one_or_none()


async def _read_storage_bytes(storage: ObjectStorage, key: str) -> bytes:
    """Потоково прочитать JSON-артефакт масок с ограничением размера в памяти."""
    stat = await storage.stat(key)
    if stat.size > cad_service.MAX_JSON_ARTIFACT_BYTES:
        raise DomainError(
            ErrorCode.VALIDATION_FAILED, "Файл контуров листа превышает допустимый размер"
        )
    chunks: list[bytes] = []
    total = 0
    async for chunk in storage.iter_stream(key):
        total += len(chunk)
        if total > cad_service.MAX_JSON_ARTIFACT_BYTES:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, "Файл контуров листа превышает допустимый размер"
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _validated_depth_groups(
    page_index: int,
    rotation: int,
    page_size_pt: list[float],
    page: MonolithPageFile,
) -> tuple[list[MonolithDepthGroup], bool | None]:
    diag = page.diagnostics
    ev = diag.plan_evidence
    if (
        page.page != page_index
        or page.sheet.mode != "vector_hatch"
        or diag.rotation != rotation
        or diag.page_size_pt != page_size_pt
        or diag.rotation not in (0, 90)
        or len(page_size_pt) != 2
        or ev is None
        or not ev.depth_groups
        or ev.labels_pt != [group.bounds_pt for group in ev.depth_groups]
    ):
        return [], None
    width, height = page_size_pt
    for group in ev.depth_groups:
        boxes = [group.bounds_pt, *(row.bounds_pt for row in group.rows + group.nearby)]
        boxes.extend(box for row in group.rows for _, box in row.labels)
        if not all(0 <= x < u <= width and 0 <= y < v <= height for x, y, u, v in boxes):
            return [], None
    return list(ev.depth_groups), ev.conflict


async def _read_sheet_depth_groups(
    storage: ObjectStorage,
    *,
    sheet: CadMonolithSheet,
    publication: Job | None,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    rotation: int,
    page_size_pt: list[float],
) -> tuple[list[MonolithDepthGroup], bool | None]:
    if (
        sheet.extraction_mode != "vector_hatch"
        or publication is None
        or publication.payload.get("stage_mode") != "auto_masks"
    ):
        return [], None
    expected_mask_key = masks_storage_key(
        workspace_id, project_id, revision_id, publication.id, publication.attempt, page_index
    )
    if sheet.polygons_storage_key != expected_mask_key:
        return [], None
    artifact = cad_service.find_artifact(publication, MONOLITH_PAGES_JSON)
    expected_key = cad_service.artifact_storage_key(
        revision_id, publication.id, publication.attempt, MONOLITH_PAGES_JSON
    )
    expected_sha = artifact.get("sha256") if artifact else None
    if not artifact or artifact.get("key") != expected_key or not isinstance(expected_sha, str):
        return [], None
    try:
        data = await _read_storage_bytes(storage, expected_key)
        if hashlib.sha256(data).hexdigest() != expected_sha:
            return [], None
        document = await asyncio.to_thread(MonolithPagesFile.model_validate_json, data)
    except (DomainError, ObjectNotFoundError, ValidationError, ValueError):
        return [], None
    page = next((item for item in document.pages if item.page == page_index), None)
    if page is None:
        return [], None
    return _validated_depth_groups(page_index, rotation, page_size_pt, page)


def _masks_origin(
    publication: Job | None,
    *,
    sheet: CadMonolithSheet,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
) -> tuple[str | None, datetime | None]:
    """Версия и дата только той публикации, которая записала открытые контуры."""
    if publication is None or sheet.polygons_storage_key != masks_storage_key(
        workspace_id,
        project_id,
        sheet.revision_id,
        publication.id,
        publication.attempt,
        sheet.page_index,
    ):
        return None, None
    if sheet.page_index in _int_pages(
        cad_service.current_result(publication).get("legacy_view_pages")
    ):
        # Контуры перенесены из прежней публикации без пересчёта: её версия здесь неизвестна.
        return None, None
    return recorded_version(publication.payload.get("generator_version")), publication.finished_at


async def read_sheet_masks(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    expected_publication: uuid.UUID | None = None,
) -> CadMonolithSheetMasksRead:
    """Прочитать полигоны масок листа из объектного хранилища по ключу записи."""
    sheet = await get_sheet(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
    )
    if sheet is None or not sheet.polygons_storage_key:
        raise not_found("Лист с контурами КР")
    latest = await latest_job(
        session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
    )
    publication = await published_masks(session, latest)
    if expected_publication and (not publication or publication.id != expected_publication):
        raise DomainError(
            ErrorCode.CAD_RESULT_NOT_READY, "Контуры тома обновились. Обновите страницу"
        )
    result = cad_service.current_result(publication) if publication else {}
    binding = result.get("binding_sha256", {}).get(str(page_index))
    openings = result.get("opening_reviews_sha256", {}).get(str(page_index))
    review_hash = result.get("plan_reviews_sha256", {}).get(str(page_index))
    review = _PlanReview()
    candidates: list[MonolithOpeningReview] = []
    try:
        raw = await _read_storage_bytes(storage, sheet.polygons_storage_key)
        if (
            (expected_publication or binding or openings or review_hash)
            and publication
            and (
                sheet.polygons_storage_key
                != masks_storage_key(
                    workspace_id,
                    project_id,
                    revision_id,
                    publication.id,
                    publication.attempt,
                    page_index,
                )
                or hashlib.sha256(raw).hexdigest()
                != result.get("polygons_sha256", {}).get(str(page_index))
            )
        ):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Изменился исходный лист")
        if binding:
            raw = await _read_storage_bytes(storage, sheet.polygons_storage_key + ".binding.json")
            if hashlib.sha256(raw).hexdigest() != binding:
                raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Изменилась привязка листа")
        if review_hash:
            review_data = await _read_storage_bytes(
                storage, sheet.polygons_storage_key + ".review.json"
            )
            if hashlib.sha256(review_data).hexdigest() != review_hash:
                raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Изменился слой сверки")
            review = _PlanReview.model_validate_json(review_data)
        if len(review.stairs) != sheet.counts.get("stair_review", 0):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте число зон лестниц")
        if openings:
            overlay = await _read_storage_bytes(
                storage, sheet.polygons_storage_key + ".openings.json"
            )
            if hashlib.sha256(overlay).hexdigest() != openings:
                raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Изменились знаки проёмов")
            candidates = _OPENINGS.validate_json(overlay)
            if len(candidates) != sheet.counts.get("shaft_review"):
                raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте число проёмов")
    except ValidationError as exc:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте слой сверки листа") from exc
    except ObjectNotFoundError as exc:
        raise not_found("Лист с контурами КР") from exc
    try:
        payload = await asyncio.to_thread(_StoredMasksPayload.model_validate_json, raw)
    except ValidationError as exc:
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            "Файл контуров листа повреждён: постройте контуры тома заново",
        ) from exc
    # В ответе — слой проверки, а не новые элементы исходной маски или слагаемые площади.
    for zone in review.stairs:
        digest = hashlib.sha256(zone.model_dump_json().encode()).hexdigest()
        x, y, u, v = zone.bounds_pt
        payload.elements.append(
            CadMonolithMaskElementRead(
                id=f"stair-review-{digest[:16]}",
                element_class="stair_review",
                polygons_pt=[[[[x, y], [u, y], [u, v], [x, v], [x, y]]]],
                details={
                    "view": f"{page_index}.{zone.roi}",
                    "roi": zone.roi,
                    "source": "raster_break",
                    "accepted": False,
                },
            )
        )
    for candidate in candidates:
        # Уточнение причины проверки не меняет идентификатор прежней зоны.
        identity = candidate.model_dump_json(exclude={"stair_hold"})
        digest = hashlib.sha256(identity.encode()).hexdigest()
        payload.elements.append(
            CadMonolithMaskElementRead(
                id=f"opening-review-{digest[:16]}",
                element_class="shaft_review",
                polygons_pt=[[[list(p) for p in candidate.ring_pt]]],
                details={
                    "view": f"{page_index}.1",
                    "opening_review": candidate.kind,
                    **({"stair_hold": candidate.stair_hold} if candidate.stair_hold else {}),
                    "strong_sides": candidate.strong_sides,
                    "witnesses": candidate.witnesses,
                    "accepted": False,
                },
            )
        )
    depth_groups, depth_conflict = await _read_sheet_depth_groups(
        storage,
        sheet=sheet,
        publication=publication,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
        rotation=payload.rotation,
        page_size_pt=payload.page_size_pt,
    )
    generator_version, masks_built_at = _masks_origin(
        publication, sheet=sheet, workspace_id=workspace_id, project_id=project_id
    )
    return CadMonolithSheetMasksRead(
        revision_id=sheet.revision_id,
        page_index=sheet.page_index,
        sheet_kind=sheet.sheet_kind,
        mask_status=sheet.mask_status,
        page_size_pt=payload.page_size_pt,
        rotation=payload.rotation,
        window_pt=payload.window_pt,
        elements=payload.elements,
        axes=payload.axes,
        scale_confirmed=payload.scale_confirmed and len(payload.region_grids) <= 1,
        scale_source=payload.scale_source if len(payload.region_grids) <= 1 else None,
        mm_per_pt=payload.mm_per_pt if len(payload.region_grids) <= 1 else None,
        plan_regions_norm=list(payload.plan_regions_norm),
        region_grids=payload.region_grids,
        axis_spans=review.axes,
        depth_groups=depth_groups,
        depth_conflict=depth_conflict,
        generator_version=generator_version,
        masks_built_at=masks_built_at,
    )


async def update_sheet(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
    body: CadMonolithSheetUpdate,
) -> CadMonolithSheetRead:
    """Обновить статус проверки и замечания по листу монолита."""
    await session.get(DocumentRevision, revision_id, with_for_update=True)
    sheet = await get_sheet(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        page_index=page_index,
    )
    if sheet is None:
        raise not_found("Лист монолита")
    await session.refresh(sheet, with_for_update=True)
    if body.expected_updated_at is not None and body.expected_updated_at != sheet.updated_at:
        raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Контуры изменились. Обновите лист")
    if body.expected_updated_at is None:
        current = await latest_job(
            session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
        )
        if current and current.payload.get("stage_mode") in MASK_MODES:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Обновите лист перед проверкой")
    if body.mask_status == "approved" and not _row_has_masks(sheet):
        raise DomainError(
            ErrorCode.VALIDATION_FAILED,
            "Принять лист нельзя: контуров нет или распознавание завершилось ошибкой",
        )
    if answer := body.guide_answer:
        current = await latest_job(
            session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
        )
        published = await published_masks(session, current)
        if (
            current is None
            or current.status in (JobStatus.QUEUED, JobStatus.RUNNING)
            or published is None
            or published.id != answer.snapshot_id
            or not _row_has_masks(sheet)
            or sheet.mask_status == "approved"
            or (not body.add_frame and sheet.mask_status != body.mask_status)
        ):
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY, "Публикация изменилась. Обновите лист"
            )
        progress = (
            CadGuideProgress.model_validate(sheet.guide_progress)
            if sheet.guide_progress and sheet.guide_progress.get("snapshot_id") == str(published.id)
            else CadGuideProgress(snapshot_id=published.id, version=0, answers={})
        )
        if progress.version != answer.expected_version:
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Ответы изменились. Обновите лист")
        if len(progress.answers) >= 10000 and answer.question not in progress.answers:
            raise DomainError(ErrorCode.VALIDATION_FAILED, "Слишком много ответов на листе")
        progress.answers[answer.question] = len(sheet.review_frames) + 1 if body.add_frame else 0
        progress.version += 1
        sheet.guide_progress = progress.model_dump(mode="json")
    elif sheet.mask_status == "approved" and body.mask_status != "approved":
        sheet.guide_progress = None
    if body.clear_marks:
        current = await latest_job(
            session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
        )
        publication = await published_masks(session, current)
        if publication is None or _has_outlines(sheet):
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY, "Отметки снимаются только с листа, где нет контуров"
            )
        human = _human_notes(cad_service.current_result(publication), sheet)
        sheet.qa_notes = [note for note in sheet.qa_notes if note not in human]
        sheet.review_frames = [dict(f, resolved=True) for f in sheet.review_frames or []]
    if frame := body.add_frame:
        if not _row_has_masks(sheet) or sheet.mask_status == "approved":
            raise DomainError(
                ErrorCode.CAD_RESULT_NOT_READY, "Сначала откройте контуры листа на проверку"
            )
        if frame.snapshot_id:
            current = await latest_job(
                session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
            )
            publication = await published_masks(session, current)
            if publication is None or publication.id != frame.snapshot_id:
                raise DomainError(
                    ErrorCode.CAD_RESULT_NOT_READY, "Контуры тома обновились. Обновите страницу"
                )
        if any(not edge.startswith(f"{page_index}:") for edge in frame.edge_ids):
            raise DomainError(ErrorCode.VALIDATION_FAILED, "Рёбра относятся к другому листу")
        sheet.review_frames = [*sheet.review_frames, frame.model_dump(mode="json")]
    elif body.mask_status == "approved" and sheet.review_frames:
        sheet.review_frames = [dict(f, resolved=True) for f in sheet.review_frames]
    sheet.mask_status = body.mask_status
    if body.qa_notes is not None:
        sheet.qa_notes = list(body.qa_notes)
    if body.guide_answer and not body.add_frame:
        # updated_at участвует в edited_pages и переносе инженерных решений. Подавляем onupdate.
        flag_modified(sheet, "updated_at")
    else:
        sheet.updated_at = datetime.now(UTC)
    await session.flush()
    # PATCH и реестр должны одинаково учитывать неподтверждённые сетки отдельных видов.
    report = await list_revision_sheets(
        session, workspace_id=workspace_id, project_id=project_id, revision_id=revision_id
    )
    return next(row for row in report.sheets if row.page_index == page_index)
