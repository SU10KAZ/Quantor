"""Задание «Фасады», публикация и решения по видам (ADR-0048, ADR-0082).

Генератор запускает cad-worker. Сопоставление окон с планом и перенос в здание выполняют
cad_facade_windows.py и cad_building3d_windows.py.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_facades import FacadesFile, FacadeViewFile, FacadeViewRead
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode, not_found
from app.models import CadFacadeView, DocumentRevision, Job, Project
from app.services import cad as cad_service
from app.services import cad_facades_v2 as v2
from app.services import cad_pins
from app.services import jobs as jobs_service

FACADES_JSON: Final = "facades.json"
RUNNER_NAME: Final = "run_facades.py"
RESULT_READY: Final = "facades_ready"
# Привязка вида по отметкам, при которой вид можно принять.
ACCEPTABLE_SCALES: Final = ("fitted", "weak")


@dataclass(frozen=True, slots=True)
class FacadesParams:
    """Параметры генератора: путь к файлу, sha256 канонического JSON и версия генератора."""

    path: Path
    sha256: str
    generator_version: str


def runner_path(settings: Settings) -> Path | None:
    """Скрипт фасадов: `CAD_FACADES_RUNNER` или `<CAD_GENERATORS_ROOT>/cad_facades/`, иначе нет."""
    return cad_pins.generator_runner(
        settings,
        explicit=settings.cad_facades_runner,
        package="cad_facades",
        script=RUNNER_NAME,
    )


def load_params(settings: Settings) -> FacadesParams:
    """Версия и sha256 параметров - из `pins.json` (`generators.cad_facades`); нет пина - отказ.

    Файл параметров читает только исполнитель; если он настроен, его байты сверяются с пином.
    """
    try:
        pin = cad_pins.load_generator_pin(settings, "cad_facades")
    except DomainError as error:
        raise DomainError(
            ErrorCode.CAD_ENGINE_UNAVAILABLE,
            f"Расчёт фасадов на сервере не настроен: {error.detail}",
        ) from error
    path, configured = cad_pins.params_file(settings, settings.cad_facades_params, pin)
    if configured:
        cad_pins.verify_params_file(path, pin, "cad_facades")
    return FacadesParams(
        path=path, sha256=pin.params_canonical_sha256, generator_version=pin.generator_version
    )


def idempotency_key(
    revision_id: uuid.UUID,
    *,
    params_sha256: str,
    generator_version: str,
    page_indexes: list[int] | None,
) -> str:
    """Та же ревизия, параметры, версия генератора и набор страниц - то же задание."""
    pages = "all" if page_indexes is None else ",".join(str(i) for i in sorted(page_indexes))
    digest = hashlib.sha256(
        "|".join((str(revision_id), params_sha256, generator_version, pages)).encode()
    ).hexdigest()
    return f"cadfacades:{digest[:48]}"


def normalized_pages(page_indexes: list[int] | None) -> list[int] | None:
    """Страницы без повторов по возрастанию; пусто (`None`) - все страницы PDF."""
    if page_indexes is None:
        return None
    if len(set(page_indexes)) != len(page_indexes):
        raise DomainError(ErrorCode.CAD_PARAMS_INVALID, "page_indexes: индексы без повторов")
    return sorted(page_indexes)


async def schedule(
    session: AsyncSession,
    *,
    project: Project,
    revision: DocumentRevision,
    page_indexes: list[int] | None,
    settings: Settings,
) -> Job:
    """Задание `cad_facades` по исходному PDF ревизии; тот же ключ - то же задание."""
    if not cad_service.is_pdf(revision):
        raise DomainError(ErrorCode.CAD_INPUT_INVALID, "Файл не PDF: посчитать его нельзя")
    pages = normalized_pages(page_indexes)
    params = load_params(settings)
    return await jobs_service.enqueue(
        session,
        job_type=JobType.CAD_FACADES,
        workspace_id=project.workspace_id,
        project_id=project.id,
        idempotency_key=idempotency_key(
            revision.id,
            params_sha256=params.sha256,
            generator_version=params.generator_version,
            page_indexes=pages,
        ),
        payload={
            "revision_id": str(revision.id),
            "page_indexes": pages,
            "params_sha256": params.sha256,
            "generator_version": params.generator_version,
            "engine_version": params.generator_version,
        },
    )


async def latest_jobs(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID, revision_id: uuid.UUID
) -> tuple[Job | None, Job | None]:
    """Последнее задание ревизии и последнее выполненное; задания - только своего пространства."""
    base = select(Job).where(
        Job.job_type == JobType.CAD_FACADES,
        Job.workspace_id == workspace_id,
        Job.project_id == project_id,
        Job.payload["revision_id"].astext == str(revision_id),
    )
    latest = await session.scalar(
        base.order_by(Job.created_at.desc(), Job.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    if latest is None:
        return None, None
    if latest.status is JobStatus.SUCCEEDED:
        return latest, latest
    done = await session.scalar(
        base.where(Job.status == JobStatus.SUCCEEDED)
        .order_by(Job.created_at.desc(), Job.id)
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return latest, done


# ------------------------------------------------------------------ публикация и чтение видов

_DecisionKey = tuple[int, str, str | None, str | None, str]


def _decision_key(row: CadFacadeView) -> _DecisionKey:
    fingerprint = _fingerprint(
        row.scale_status,
        row.mm_per_pt,
        row.window_count,
        row.windows,
        row.marks,
        row.axes,
        row.elements_v2,
        row.issues_v2,
    )
    return row.page_index, row.title, row.axis_from, row.axis_to, fingerprint


def _rounded(values: object) -> list[float] | None:
    """Доли страницы до 1e-6: отпечаток не зависит от шума записи."""
    if not isinstance(values, list):
        return None
    return [round(v, 6) if isinstance(v, int | float) else 0.0 for v in values]


def _fingerprint(
    scale_status: str,
    mm_per_pt: float | None,
    window_count: int,
    windows: list[dict[str, object]],
    marks: list[dict[str, object]],
    axes: list[dict[str, object]],
    elements_v2: dict[str, object] | None = None,
    issues_v2: list[dict[str, object]] | None = None,
) -> str:
    """Отпечаток чисел вида: решение переносится, только если они не изменились.

    Привязка, масштаб (до 0,001), число окон, sha256 канонического JSON окон
    `(z_bottom_mm, z_top_mm, u0_mm, u1_mm, width_mm, bbox)`, отметок `(value_mm, used)` и осей
    вида `(label, label_full, x)`: окна `bbox` и оси - входы сопоставления с планом (ADR-0048).
    """
    scale = None if mm_per_pt is None else round(mm_per_pt, 3)
    payload: dict[str, object] = {
        "scale_status": scale_status,
        "mm_per_pt": scale,
        "window_count": window_count,
        "windows": [
            [
                *(w.get(k) for k in ("z_bottom_mm", "z_top_mm", "u0_mm", "u1_mm", "width_mm")),
                _rounded(w.get("bbox")),
            ]
            for w in windows
        ],
        "axes": [[a.get("label"), a.get("label_full"), _rounded([a.get("x")])] for a in axes],
        "marks": [[m.get("value_mm"), m.get("used")] for m in marks],
    }
    if elements_v2 is not None:
        payload["elements_v2"] = {k: v for k, v in elements_v2.items() if k != "overrides"}
        payload["issues_v2"] = issues_v2
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _new_view(
    view: FacadeViewFile,
    seq: int,
    job_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    document: FacadesFile,
) -> CadFacadeView:
    row = CadFacadeView(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        job_id=job_id,
        revision_id=revision_id,
        seq=seq,
        page_index=view.page_index,
        view_key=view.id,
        title=view.title,
        axis_from=view.axis_from,
        axis_to=view.axis_to,
        corps=view.corps,
        section=view.section,
        body=view.body,
        scale_status=view.scale.status,
        mm_per_pt=view.scale.mm_per_pt,
        residual_mm=view.scale.residual_mm,
        bbox=list(view.bbox),
        axes=[item.model_dump(mode="json") for item in view.axes],
        marks=[item.model_dump(mode="json") for item in view.marks],
        floors=[item.model_dump(mode="json") for item in view.floors],
        windows=[item.model_dump(mode="json") for item in view.windows],
        window_count=len(view.windows),
        status="candidate",
    )
    v2.populate_view(row, document, view)
    return row


def _carry_decisions(
    previous: list[CadFacadeView],
    new: list[CadFacadeView],
) -> dict[uuid.UUID, CadFacadeView]:
    """Только однозначная пара с неизменными входными данными в пределах ревизии."""
    old_keys = [_decision_key(row) for row in previous]
    new_keys = [_decision_key(row) for row in new]
    old_counts, new_counts = Counter(old_keys), Counter(new_keys)
    by_key = dict(zip(old_keys, previous, strict=True))
    matches: dict[uuid.UUID, CadFacadeView] = {}
    for key, row in zip(new_keys, new, strict=True):
        if old_counts[key] != 1 or new_counts[key] != 1:
            continue
        old = by_key[key]
        same_location = (old.corps, old.section, old.bbox, old.floors) == (
            row.corps,
            row.section,
            row.bbox,
            row.floors,
        )
        if same_location:
            matches[old.id] = row
        elif row.elements_v2 is not None:
            continue
        if old.elements_v2 and row.elements_v2 and old.elements_v2.get("overrides"):
            row.elements_v2["overrides"] = old.elements_v2["overrides"]
        if old.status == "accepted" and row.scale_status not in ACCEPTABLE_SCALES:
            continue
        if old.status != "candidate" and old.decided_by is not None and old.decided_at is not None:
            row.status, row.decided_by, row.decided_at = old.status, old.decided_by, old.decided_at
    return matches


async def publish_views(
    session: AsyncSession,
    *,
    job: Job,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    document: FacadesFile,
) -> int:
    """В транзакции успеха задания заменяем только запрошенные страницы под блокировкой."""
    pages = job.payload.get("page_indexes")
    query = select(CadFacadeView).where(
        CadFacadeView.workspace_id == workspace_id,
        CadFacadeView.project_id == project_id,
        CadFacadeView.revision_id == revision_id,
    )
    if pages:
        query = query.where(CadFacadeView.page_index.in_(pages))
    previous = list(
        await session.scalars(
            query.order_by(CadFacadeView.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    new = [
        _new_view(view, seq, job.id, workspace_id, project_id, revision_id, document)
        for seq, view in enumerate(document.views)
    ]
    matches = _carry_decisions(previous, new)
    bindings = await v2.carry_bindings(session, workspace_id, project_id, matches)
    for old in previous:
        await session.delete(old)
    await session.flush()
    await v2.publish_legend(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision_id,
        job_id=job.id,
        document=document,
        partial=bool(pages),
    )
    session.add_all(new)
    await session.flush()
    if bindings:
        session.add_all(bindings)
        await session.flush()
    return len(new)


async def list_views(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    workspace_id: uuid.UUID | None = None,
) -> list[CadFacadeView]:
    query = select(CadFacadeView).where(
        CadFacadeView.project_id == project_id, CadFacadeView.revision_id == revision_id
    )
    if workspace_id is not None:
        query = query.where(CadFacadeView.workspace_id == workspace_id)
    rows = await session.scalars(
        query.order_by(
            CadFacadeView.page_index, CadFacadeView.seq, CadFacadeView.id
        ).execution_options(populate_existing=True)
    )
    return list(rows.all())


def view_read(row: CadFacadeView, *, include_v2: bool = True) -> FacadeViewRead:
    """Строка -> ответ API; статус и вложенные данные проверяются моделью."""
    fields = {
        name: getattr(row, name)
        for name in FacadeViewRead.model_fields
        if name not in ("elements_v2", "issues_v2", "ground_line_points")
    }
    if include_v2:
        fields.update(v2.read_fields(row))
    return FacadeViewRead.model_validate(fields)


def _decidable(row: CadFacadeView) -> str | None:
    """Почему вид нельзя принять; `None` - можно."""
    if row.scale_status not in ACCEPTABLE_SCALES:
        return (
            "у вида нет привязки по отметкам "
            f"(статус привязки: {row.scale_status}); принять можно только fitted или weak"
        )
    return None


async def decide(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    view_ids: list[uuid.UUID],
    decision: str,
    user_id: uuid.UUID,
) -> list[CadFacadeView]:
    """Решение человека по видам: `accept`, `reject` или `reset` (обратно в кандидаты).

    Чужой проект или пространство - 404. Принять вид без привязки по отметкам (`fitted` или `weak`)
    нельзя: 422 с причиной, ничего не меняется.
    """
    unique = set(view_ids)
    rows = list(
        (
            await session.scalars(
                select(CadFacadeView)
                .where(
                    CadFacadeView.id.in_(unique),
                    CadFacadeView.project_id == project_id,
                    CadFacadeView.workspace_id == workspace_id,
                )
                .order_by(CadFacadeView.page_index, CadFacadeView.seq, CadFacadeView.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    if len(rows) != len(unique):
        raise not_found("Вид фасада")
    if decision == "accept":
        failed = [
            f"стр. {row.page_index + 1}, «{row.title}»: {why}"
            for row in rows
            if (why := _decidable(row))
        ]
        if failed:
            raise DomainError(
                ErrorCode.VALIDATION_FAILED, "Принять нельзя - " + "; ".join(failed[:5])
            )
    now = datetime.now(UTC)
    for row in rows:
        if decision == "reset":
            row.status, row.decided_by, row.decided_at = "candidate", None, None
        else:
            row.status = "accepted" if decision == "accept" else "rejected"
            row.decided_by, row.decided_at = user_id, now
    await session.flush()
    return rows
