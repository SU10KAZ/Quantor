"""Проверка готовой выгрузки IFC в отдельном процессе. Замечания входят в отчёт."""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import uuid
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker.handler import CadError, _fail, _file_chunks, _run_while_owned, _still_owned
from app.contracts.cad_mask_ifc import CadMaskIfcReport
from app.contracts.cad_model_ifc import CadModelIfcReport
from app.core.config import REPO_ROOT, Settings
from app.domain import JobType
from app.errors import ErrorCode
from app.models import Job
from app.services import cad_mask_ifc_job as mask_export_service
from app.services import cad_model_ifc_job as export_service
from app.services import cad_progress
from app.services import jobs as jobs_service
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError
from app.storage.keys import (
    cad_mask_ifc_key,
    cad_mask_ifc_report_key,
    model_ifc_key,
    model_ifc_report_key,
)

_MAX_DIAGNOSTIC_BYTES: Final = 64 * 1024
_TRUNCATED: Final = "diagnostics_truncated"


class _WorkerReport(BaseModel):
    """Поля JSON, нужные порталу. Библиотеки проверки остаются в подпроцессе."""

    schema_version: Literal[1]
    ifc_sha256: str
    moscow_content_verified: bool
    moscow_reference_view_ok: bool
    moscow_entities_ok: bool
    moscow_disallowed_entities: list[str]
    moscow_schema_issues: list[str]
    issues: list[str]
    submission_ready: Literal[False] = False
    model_inventory: list[
        tuple[
            Annotated[str, Field(strict=True, max_length=128)],
            Annotated[int, Field(strict=True, ge=0)],
        ]
    ] = Field(default_factory=list, max_length=64)
    assumption_count: Annotated[int, Field(strict=True, ge=0)] = 0


def _argv(settings: Settings, source: Path, sha256: str, html: Path) -> list[str]:
    python = (settings.cad_model_python or settings.cad_engine_python).strip()
    runner = Path(
        settings.cad_ifc_verify_runner.strip()
        or REPO_ROOT / "tools" / "ifc_bridge" / "run_verify_worker.py"
    )
    if not python or not Path(python).is_file() or not runner.is_file():
        raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, "Проверка IFC на сервере не настроена")
    return [
        python,
        "-I",
        str(runner),
        "--ifc",
        str(source),
        "--sha256",
        sha256,
        "--html-out",
        str(html),
        "--title",
        "Отчёт проверки IFC Quantor",
    ]


async def _source(session: AsyncSession, job: Job) -> tuple[str, str, str]:
    """Ключи и хеш берём от успешной выгрузки того же проекта и той же попытки."""
    export = await session.get(Job, uuid.UUID(str(job.payload.get("export_job_id"))))
    if (
        job.project_id is None
        or job.workspace_id is None
        or export is None
        or export.job_type not in (JobType.CAD_MODEL_IFC, JobType.CAD_MASK_IFC)
        or export.workspace_id != job.workspace_id
        or export.project_id != job.project_id
        or export.attempt != job.payload.get("export_attempt")
    ):
        raise CadError(ErrorCode.CAD_INPUT_INVALID, "Выгрузка IFC недоступна")
    report: CadModelIfcReport | CadMaskIfcReport | None
    if export.job_type is JobType.CAD_MASK_IFC:
        report = mask_export_service.report_of(export)
        key = cad_mask_ifc_key(job.project_id, export.id, export.attempt)
        report_key = cad_mask_ifc_report_key(job.project_id, export.id, export.attempt)
    else:
        report = export_service.report_of(export)
        key = model_ifc_key(job.project_id, export.id, export.attempt)
        report_key = model_ifc_report_key(job.project_id, export.id, export.attempt)
    if (
        report is None
        or job.payload.get("ifc_key") != key
        or job.payload.get("ifc_sha256") != report.sha256
    ):
        raise CadError(ErrorCode.CAD_INPUT_INVALID, "Файл IFC не совпадает с выгрузкой")
    return key, report.sha256, report_key


async def _download(storage: ObjectStorage, key: str, sha256: str, target: Path) -> None:
    """У выгрузки IFC свой ключ в хранилище, ревизии документа у неё нет."""
    digest = hashlib.sha256()
    with target.open("xb") as sink:
        async for chunk in storage.iter_stream(key):
            digest.update(chunk)
            sink.write(chunk)
    if digest.hexdigest() != sha256:
        raise CadError(ErrorCode.CAD_INPUT_INVALID, "Контрольная сумма файла IFC не совпала")


def _summary(code: int, output: bytes, sha256: str, html: Path) -> dict[str, object]:
    # Код 1 означает замечания к файлу, в том числе при штатной выгрузке CoordinationView.
    if code not in (0, 1):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Не удалось проверить файл IFC")
    try:
        report = _WorkerReport.model_validate_json(output, strict=True)
    except ValidationError as error:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Неверный результат проверки IFC") from error
    if report.ifc_sha256 != sha256:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Отчёт относится к другому файлу IFC")
    if html.is_symlink() or not html.is_file() or not html.stat().st_size:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "Проверка IFC не вернула отчёт HTML")

    # Старый исполнитель мог вернуть произвольно длинные списки. Оставляем 1 КиБ
    # на ключи, флаги и маркеры всех трёх списков в jobs.payload.
    remaining = _MAX_DIAGNOSTIC_BYTES - 1024

    def limit(messages: list[str], max_length: int = 512) -> list[str]:
        nonlocal remaining
        result: list[str] = []
        truncated = False
        for message in messages:
            if len(message) > max_length:
                message = message[: max_length - 3] + "..."
                truncated = True
            size = len(json.dumps(message)) + 2
            if size > remaining:
                truncated = True
                break
            remaining -= size
            result.append(message)
        if truncated:
            result.append(_TRUNCATED)
        return result

    schema_issues = limit(report.moscow_schema_issues)
    disallowed = limit(report.moscow_disallowed_entities, 128)
    issues = limit(report.issues)
    return {
        "moscow_content_verified": (
            report.moscow_content_verified
            and not schema_issues
            and not disallowed
            and _TRUNCATED not in issues
        ),
        "moscow_reference_view_ok": report.moscow_reference_view_ok,
        "moscow_entities_ok": report.moscow_entities_ok,
        "moscow_schema_ok": not report.moscow_schema_issues,
        "submission_ready": False,
        "issues": issues,
        "disallowed_entities": disallowed,
        "schema_issues": schema_issues,
        "report_ready": True,
    }


async def execute_cad_ifc_verify(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    owner, attempt = job.worker_id, job.attempt
    await jobs_service.start(session, job=job, stage="ifc_verify")
    job.payload = cad_progress.begin_attempt(job.payload, attempt, cad_progress.now())
    await session.commit()
    try:
        key, sha256, report_key = await _source(session, job)
        root = Path(settings.cad_work_root or Path(tempfile.gettempdir()) / "quantor-cad")
        await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix=f"{job.id}-attempt-{attempt}-", dir=root) as work:
            source = Path(work) / "model.ifc"
            html = Path(work) / "verification-report.html"
            await _download(storage, key, sha256, source)
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                _argv(settings, source, sha256, html),
                limit_seconds=float(settings.cad_total_timeout_seconds),
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_model_max_memory_mb,
            )
            if outcome is None:
                return job
            code, output = outcome
            summary = _summary(code, output, sha256, html)
            # Все попытки проверки пишут по одному ключу. Блокируем строку до публикации.
            if not await _still_owned(session, job, owner, attempt, lock=True):
                return job
            await storage.put_stream(
                report_key,
                _file_chunks(html),
                content_type=export_service.REPORT_MEDIA_TYPE,
                metadata={"job-id": str(job.id), "ifc-sha256": sha256},
            )
    except (CadError, ObjectNotFoundError, StorageUnavailableError, OSError, ValueError) as error:
        if not await _still_owned(session, job, owner, attempt, lock=True):
            return job
        if isinstance(error, CadError) and error.code is ErrorCode.JOB_TIMEOUT:
            failure = CadError(ErrorCode.JOB_TIMEOUT, "Время проверки IFC истекло")
        elif isinstance(error, CadError):
            failure = error
        elif isinstance(error, ObjectNotFoundError):
            failure = CadError(ErrorCode.CAD_INPUT_INVALID, "Файл IFC не найден в хранилище")
        elif isinstance(error, StorageUnavailableError):
            failure = CadError(ErrorCode.STORAGE_UNAVAILABLE, "Хранилище недоступно")
        else:
            failure = CadError(ErrorCode.CAD_ENGINE_FAILED, "Ошибка при проверке файла IFC")
        return await _fail(session, job, failure)

    if not await _still_owned(session, job, owner, attempt, lock=True):
        return job
    job.payload = cad_progress.finish_attempt(
        job.payload, attempt, cad_progress.now(), outcome="succeeded"
    )
    return await jobs_service.succeed(session, job=job, payload=summary)
