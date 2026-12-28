"""Тело задания `cad_zones`: DXF вида -> CLI cad_mep/run_zones.py -> зоны листа.

CLI не импортируется: он работает подпроцессом интерпретатора движка (`-I`, пустое окружение,
новая группа процессов, пределы времени и памяти) по контракту, общему с генератором трасс:

    <python> -I run_zones.py --pdf --page-index --view-dxf --scale --preview --params --out
        [--cad-checks]

`--out` - файл `zones.json`. Вход берётся у родителя `cad_pdf_convert` (PDF ревизии, DXF, scale.json
и preview.json вида) и сверяется по sha256 до запуска. `--cad-checks` (cad_checks.json вида, если он
есть у родителя) даёт генератору точное начало DXF на листе: без него привязка PDF -> DXF ищется
голосованием и на листах с повторяющейся графикой срывается (cad_mep v16.13). Код выхода 2 -
ошибка входа, причина - одной строкой JSON `{"code", "message"}` в stderr. Общие части (аренда,
загрузка, отказ задания) - из `handler`.

Разметка человека неприкосновенна: если на листе есть зоны (до запуска или перед записью), зоны не
создаются, задание завершается успешно со статусом `zones_skipped_existing`. Исключение - ручной
запуск (`recreate_auto`) на листе, где все зоны созданы авторазметкой и человеком не тронуты: они
удаляются и вставляются заново одной транзакцией под блокировкой страницы. Зоны пишутся через
общий сервис зон: площадь и периметр считает сервер по калибровке листа, как у ручных зон.

Каждая зона-помещение получает происхождение `auto`, версию генератора и итог сверки с
экспликацией (`cad_quality`): отклонённая сверкой зона сохраняется, но в плиту, перегородки и
отделку не идёт, пока её не примет человек.

Задание, поставленное до смены пина генератора, не отказывает: исполнитель ставит его заново с
действующими параметрами (`cad_requeue`), один раз.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Final

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker.handler import (
    CadError,
    _discard,
    _download,
    _fail,
    _run,
    _run_while_owned,
    _sha256,
    _still_owned,
    _upload,
)
from app.cad_worker.mep_handler import _download_artifact, _generator_failure, _read_json_file
from app.contracts.cad_zones import MAX_TEXT, CadZoneCreate
from app.contracts.cad_zones_auto import PARKING_TYPE_LABELS, ZonesFile
from app.core.config import Settings
from app.core.logging import get_logger
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import DocumentRevision, Job
from app.services import cad as cad_service
from app.services import cad_mep as cad_mep_service
from app.services import cad_progress, cad_walls
from app.services import cad_requeue as requeue
from app.services import cad_zones as cad_zones_service
from app.services import cad_zones_auto as auto
from app.services import cad_zones_review as review
from app.services import jobs as jobs_service
from app.storage.base import ObjectStorage

log = get_logger(__name__)
CAD_CHECKS_JSON: Final = "cad_checks.json"


_MARK_AUDIT_SCHEMA = "quantor.cad_zones.mark_audit.v1"


def _audit_script() -> Path | None:
    """Путь к скрипту проверки лишних номеров помещений (`zones_mark_audit.py`)."""
    here = Path(__file__).resolve()
    for root in here.parents:
        candidate = root / "tools/cad_engine/zones_mark_audit.py"
        if candidate.is_file():
            return candidate
    return None


def _parse_extra_marks(payload: object, zone_count: int) -> dict[int, list[str]] | None:
    """Разбирает отчёт `quantor.cad_zones.mark_audit.v1` в карту `индекс -> лишние марки`."""
    if not isinstance(payload, dict) or payload.get("schema") != _MARK_AUDIT_SCHEMA:
        return None
    raw_map = payload.get("extra_marks_by_index")
    if not isinstance(raw_map, dict):
        return None
    parsed: dict[int, list[str]] = {}
    for raw_key, raw_marks in raw_map.items():
        if not isinstance(raw_key, str) or not raw_key.isdigit() or not isinstance(raw_marks, list):
            continue
        index = int(raw_key)
        if not 0 <= index < zone_count:
            continue
        marks = [
            cleaned for item in raw_marks if isinstance(item, str) and (cleaned := item.strip())
        ]
        if marks:
            parsed[index] = marks
    return parsed


def _audit_argv(
    settings: Settings,
    *,
    pdf: Path,
    zones_file: Path,
    page_index: int,
    audit_out: Path,
) -> list[str] | None:
    python, script = settings.cad_engine_python.strip(), _audit_script()
    if not python or script is None or not (Path(python).is_file() and script.is_file()):
        return None
    return [
        python,
        "-I",
        "-B",
        str(script),
        "--pdf",
        str(pdf),
        "--page-index",
        str(page_index),
        "--zones",
        str(zones_file),
        "--out",
        str(audit_out),
    ]


def _read_audit_marks(
    audit_out: Path, zone_count: int
) -> tuple[dict[int, list[str]] | None, str | None]:
    if not audit_out.is_file():
        return None, "missing_output"
    try:
        payload = json.loads(audit_out.read_bytes())
    except (OSError, ValueError):
        return None, "invalid_json"
    parsed = _parse_extra_marks(payload, zone_count)
    if parsed is None:
        return None, "invalid_schema"
    return parsed, None


async def _audit_zone_marks(
    session: AsyncSession,
    *,
    job: Job,
    owner: str | None,
    attempt: int,
    settings: Settings,
    pdf: Path,
    zones_file: Path,
    page_index: int,
    zone_count: int,
    audit_out: Path,
) -> dict[int, list[str]] | None:
    """Ищет на исходном PDF чужие номера помещений внутри авто-зон; при сбое не валит задание."""
    if zone_count <= 0:
        return {}
    argv = await asyncio.to_thread(
        _audit_argv,
        settings,
        pdf=pdf,
        zones_file=zones_file,
        page_index=page_index,
        audit_out=audit_out,
    )
    if argv is None:
        return {}
    try:
        code, output = await _run(
            argv,
            limit_seconds=min(float(settings.cad_total_timeout_seconds), 60.0),
            memory_limit_mb=settings.cad_max_memory_mb,
        )
    except CadError as error:
        if not await _still_owned(session, job, owner, attempt):
            return None
        log.warning("cad_zones_mark_audit_skipped", job_id=str(job.id), reason=error.code)
        return {}
    if not await _still_owned(session, job, owner, attempt):
        return None
    if code != 0:
        log.warning(
            "cad_zones_mark_audit_skipped",
            job_id=str(job.id),
            exit_code=code,
            detail=output.decode("utf-8", errors="replace")[-300:],
        )
        return {}
    parsed, reason = await asyncio.to_thread(_read_audit_marks, audit_out, zone_count)
    if parsed is None:
        log.warning("cad_zones_mark_audit_skipped", job_id=str(job.id), reason=reason)
        return {}
    return parsed


class _NothingCreatedError(Exception):
    """Пересоздание не дало ни одной зоны: прежние авто-зоны листа остаются на месте."""


class _Input:
    """Проверенный вход задания: родитель и каталог вида."""

    def __init__(
        self,
        parent: Job,
        folder: str,
        page_index: int,
        view: int,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> None:
        self.parent, self.folder = parent, folder
        self.page_index, self.view = page_index, view
        self.workspace_id, self.project_id = workspace_id, project_id


def _argv(
    settings: Settings,
    *,
    source: Path,
    parent_files: dict[str, Path],
    params: Path,
    out: Path,
    page_index: int,
    cad_checks: bool,
) -> list[str]:
    python, runner = settings.cad_engine_python.strip(), auto.runner_path(settings)
    if not python or runner is None or not (Path(python).is_file() and runner.is_file()):
        raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, "разметка зон не настроена")
    argv = [
        python,
        "-I",
        str(runner),
        "--pdf",
        str(source),
        "--page-index",
        str(page_index),
        "--view-dxf",
        str(parent_files["plan_candidates.dxf"]),
        "--scale",
        str(parent_files["scale.json"]),
        "--preview",
        str(parent_files["preview.json"]),
        "--params",
        str(params),
        "--out",
        str(out),
    ]
    # Генератор без признака в пине отвергнет незнакомый ключ, поэтому ему он не передаётся.
    if cad_checks and CAD_CHECKS_JSON in parent_files:
        argv += ["--cad-checks", str(parent_files[CAD_CHECKS_JSON])]
    return argv


async def _checked_input(session: AsyncSession, job: Job) -> _Input:
    payload = job.payload
    try:
        parent_id = uuid.UUID(str(payload.get("parent_job_id")))
    except ValueError as error:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "задание зон заполнено неверно") from error
    page_index = cad_mep_service.payload_int(job, "page_index")
    view = cad_mep_service.payload_int(job, "view")
    parent_attempt = cad_mep_service.payload_int(job, "parent_attempt")
    if page_index is None or view is None or parent_attempt is None:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "задание зон заполнено не полностью")
    parent = await session.get(Job, parent_id)
    if (
        parent is None
        or parent.workspace_id is None
        or parent.project_id is None
        or parent.job_type is not JobType.CAD_PDF_CONVERT
        or parent.workspace_id != job.workspace_id
        or parent.project_id != job.project_id
        or parent.payload.get("revision_id") != payload.get("revision_id")
        or parent.status is not JobStatus.SUCCEEDED
        or cad_service.result_of(parent).get("attempt") != parent_attempt
    ):
        raise CadError(ErrorCode.CAD_INPUT_INVALID, "результат родителя недоступен для зон")
    try:
        folder = cad_service.view_folder(page_index, view)
    except ValueError as error:
        raise CadError(ErrorCode.CAD_PARAMS_INVALID, "вид задан неверно") from error
    dxf = cad_service.find_artifact(parent, f"{folder}/plan_candidates.dxf")
    if dxf is None or dxf.get("sha256") != payload.get("view_dxf_sha256"):
        raise CadError(ErrorCode.CAD_INPUT_INVALID, "DXF вида не совпал с заданием")
    return _Input(parent, folder, page_index, view, parent.workspace_id, parent.project_id)


def _verified_output(out: Path, source: _Input) -> tuple[list[dict[str, Any]], ZonesFile]:
    """В out/ строго один файл вида; схема и страница совпадают с заданием."""
    name = f"{source.folder}/{auto.ZONES_JSON}"
    present = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    if present != {name}:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "расчёт вернул не тот набор файлов")
    path = out / name
    if path.is_symlink() or not path.resolve().is_relative_to(out.resolve()):
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "расчёт вернул лишний файл")
    if path.stat().st_size > cad_service.MAX_JSON_ARTIFACT_BYTES:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "zones.json больше допустимого размера")
    raw = _read_json_file(path)
    if raw.get("schema") != auto.ZONES_SCHEMA:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "zones.json вне контракта")
    try:
        document = ZonesFile.model_validate(raw)
    except ValidationError as error:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "zones.json вне контракта") from error
    if document.page_index != source.page_index:
        raise CadError(ErrorCode.CAD_ENGINE_FAILED, "zones.json не относится к этому заданию")
    return [{"name": name, "sha256": _sha256(path), "size": path.stat().st_size}], document


async def _insert_zones(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision: DocumentRevision,
    document: ZonesFile,
    generator_version: str | None,
    extra_marks_by_index: dict[int, list[str]] | None = None,
) -> tuple[int, int, int, dict[str, int]]:
    """Зоны и машино-места файла -> зоны листа через сервис зон.

    Невалидная для сервера зона пропускается. Возвращает: создано всего, отклонено, из созданных -
    помещений квартир и МОП, пригодных для расчётов (машино-места и зоны, отклонённые сверкой, на
    стены и конструкции не влияют), и число созданных помещений по итогу сверки.
    """
    created = rejected = rooms = 0
    quality = {"ok": 0, "review": 0, "failed": 0}
    bodies: list[tuple[CadZoneCreate, cad_zones_service.ZoneOrigin]] = []
    parking_origin = cad_zones_service.ZoneOrigin(
        source="auto", generator_version=generator_version
    )
    for zone, origin in zip(
        document.zones,
        review.auto_origins(document, generator_version, extra_marks_by_index=extra_marks_by_index),
        strict=True,
    ):
        try:
            bodies.append(
                (
                    CadZoneCreate(
                        revision_id=revision.id,
                        page_index=document.page_index,
                        kind=zone.kind,
                        apartment_no=(
                            None
                            if zone.kind == "room_mop" or zone.apartment_no is None
                            else zone.apartment_no[:MAX_TEXT]
                        ),
                        room_mark=None if zone.room_mark is None else zone.room_mark[:MAX_TEXT],
                        name=None if zone.name is None else zone.name[:MAX_TEXT],
                        points=zone.points,
                    ),
                    origin,
                )
            )
        except ValidationError:
            rejected += 1
    for space in document.parking_spaces:
        label = None if space.label is None else space.label.strip()[:MAX_TEXT]
        try:
            bodies.append(
                (
                    CadZoneCreate(
                        revision_id=revision.id,
                        page_index=document.page_index,
                        kind="parking_space",
                        name=label or PARKING_TYPE_LABELS[space.parking_type],
                        parking_type=space.parking_type,
                        points=space.points,
                    ),
                    parking_origin,
                )
            )
        except ValidationError:
            rejected += 1
    for body, origin in bodies:
        try:
            await cad_zones_service.create_zone(
                session,
                workspace_id=workspace_id,
                project_id=project_id,
                body=body,
                user_id=None,
                origin=origin,
            )
        except DomainError:
            rejected += 1
            continue
        created += 1
        if body.kind in ("room_apartment", "room_mop"):
            quality[origin.quality_status] += 1
            if origin.quality_status != review.QUALITY_FAILED:
                rooms += 1
    return created, rejected, rooms, quality


async def execute_cad_zones(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    revision_id = job.payload.get("revision_id")
    revision = (
        await session.get(DocumentRevision, uuid.UUID(revision_id))
        if isinstance(revision_id, str)
        else None
    )
    if revision is None:
        return await _fail(
            session, job, CadError(ErrorCode.CAD_PARAMS_INVALID, "файл задания не найден")
        )

    owner, attempt = job.worker_id, job.attempt
    # Ручное пересоздание листа, где все зоны созданы авторазметкой.
    recreate = job.payload.get(auto.RECREATE_AUTO) is True
    await jobs_service.start(session, job=job, stage="cad_zones")
    job.payload = cad_progress.begin_attempt(job.payload, attempt, cad_progress.now())
    await session.commit()

    attempt_dir: Path | None = None
    try:
        source = await _checked_input(session, job)
        # Зоны уже есть - генератор не запускается совсем; исключение - ручное пересоздание
        # листа, где все зоны созданы авторазметкой.
        sources = await review.page_sources(
            session, revision_id=revision.id, page_index=source.page_index
        )
        if sources and not (recreate and review.only_auto(sources)):
            if not await _still_owned(session, job, owner, attempt, lock=True):
                return job
            return await _finish(session, job, revision, source, attempt, skipped=True)
        work_root = Path(settings.cad_work_root or Path(tempfile.gettempdir()) / "quantor-cad")
        await asyncio.to_thread(work_root.mkdir, parents=True, exist_ok=True, mode=0o700)
        attempt_dir = Path(tempfile.mkdtemp(prefix=f"{job.id}-attempt-{attempt}-", dir=work_root))
        for sub in ("in", "out"):
            (attempt_dir / sub).mkdir(parents=True, mode=0o700)
        job.payload = cad_progress.phase_event(
            job.payload,
            attempt,
            "download",
            "Исходный PDF и контуры вида: чтение из хранилища и проверка",
            cad_progress.now(),
        )
        await session.commit()
        pdf = attempt_dir / "in" / "source.pdf"
        await _download(storage, revision, pdf)
        parent_files: dict[str, Path] = {}
        names = ["plan_candidates.dxf", "scale.json", "preview.json"]
        if cad_service.find_artifact(source.parent, f"{source.folder}/{CAD_CHECKS_JSON}"):
            names.append(CAD_CHECKS_JSON)
        for name in names:
            target = attempt_dir / "in" / name
            await _download_artifact(
                storage,
                source.parent,
                revision.id,
                f"{source.folder}/{name}",
                str(job.payload["view_dxf_sha256"]) if name == "plan_candidates.dxf" else None,
                target,
            )
            parent_files[name] = target

        params = cad_mep_service.load_params(settings)
        raw_params = params.path.read_bytes()
        if cad_service.params_sha256(json.loads(raw_params)) != params.sha256:
            raise CadError(ErrorCode.CAD_PARAMS_INVALID, "файл параметров не совпал с закреплением")
        if params.sha256 != job.payload.get(
            "params_sha256"
        ) or params.generator_version != job.payload.get("generator_version"):
            # Пин сменился после постановки: то же задание ставится с действующими параметрами.
            if not requeue.can_requeue(job):
                raise CadError(
                    ErrorCode.CAD_PARAMS_INVALID,
                    "правила расчёта обновились: запустите расчёт заново",
                )
            if not await _still_owned(session, job, owner, attempt, lock=True):
                return job
            replacement = await auto.requeue_with_current_params(
                session, job=job, parent=source.parent, params=params
            )
            return await requeue.supersede(session, job, replacement, attempt)
        params_file = attempt_dir / "in" / "params.json"
        params_file.write_bytes(raw_params)

        out = attempt_dir / "out"
        zones_file = out / source.folder / auto.ZONES_JSON
        zones_file.parent.mkdir(parents=True, mode=0o700)
        job.payload = cad_progress.phase_event(
            job.payload, attempt, "worker", "Разметка зон по DXF вида", cad_progress.now()
        )
        await session.commit()
        outcome = await _run_while_owned(
            session,
            job,
            owner,
            attempt,
            _argv(
                settings,
                source=pdf,
                parent_files=parent_files,
                params=params_file,
                out=zones_file,
                page_index=source.page_index,
                cad_checks=params.supports_cad_checks,
            ),
            limit_seconds=float(settings.cad_total_timeout_seconds),
            poll_interval=settings.worker_heartbeat_interval_seconds,
            memory_limit_mb=settings.cad_max_memory_mb,
        )
        if outcome is None:
            log.warning("cad_lease_lost", job_id=str(job.id))
            return job
        code, output = outcome
        if code != 0:
            raise _generator_failure(code, output)
        files, document = _verified_output(out, source)
        if not await _still_owned(session, job, owner, attempt):
            log.warning("cad_lease_lost", job_id=str(job.id))
            return job
        extra_marks_by_index = await _audit_zone_marks(
            session,
            job=job,
            owner=owner,
            attempt=attempt,
            settings=settings,
            pdf=pdf,
            zones_file=zones_file,
            page_index=source.page_index,
            zone_count=len(document.zones),
            audit_out=attempt_dir / "zones_mark_audit.json",
        )
        if extra_marks_by_index is None:
            log.warning("cad_lease_lost", job_id=str(job.id))
            return job
        job.payload = cad_progress.phase_event(
            job.payload, attempt, "publish", "zones.json сверен, загрузка", cad_progress.now()
        )
        await session.commit()
        artifacts = await _upload(storage, job, revision.id, attempt, out, files)
        if not await _still_owned(session, job, owner, attempt, lock=True):
            await _discard(storage, artifacts)
            log.warning("cad_lease_lost_before_publish", job_id=str(job.id))
            return job
    except CadError as failure:
        if not await _still_owned(session, job, owner, attempt, lock=True):
            return job
        return await _fail(session, job, failure)
    finally:
        if attempt_dir is not None:
            shutil.rmtree(attempt_dir, ignore_errors=True)

    # Строка задания под блокировкой. Зоны могли появиться, пока работал CLI (в том числе у другого
    # вида той же страницы): блокировка страницы, повторная проверка и вставка - одна транзакция.
    await cad_zones_service.lock_page_zones(
        session, revision_id=revision.id, page_index=source.page_index
    )
    sources = await review.page_sources(
        session, revision_id=revision.id, page_index=source.page_index
    )
    replace = bool(sources) and recreate and review.only_auto(sources)
    skipped = bool(sources) and not replace
    replaced = created = rejected = rooms = 0
    quality = {"ok": 0, "review": 0, "failed": 0}
    if not skipped:
        generator_version = job.payload.get("generator_version")
        try:
            # Все зоны листа - авто: удаление и вставка новых идут одной транзакцией. Если новая
            # разметка не дала ни одной зоны, точка сохранения откатывается и прежние остаются.
            async with session.begin_nested():
                if replace:
                    replaced = await review.delete_page_zones(
                        session,
                        revision_id=revision.id,
                        page_index=source.page_index,
                        scope="auto",
                    )
                created, rejected, rooms, quality = await _insert_zones(
                    session,
                    workspace_id=source.workspace_id,
                    project_id=source.project_id,
                    revision=revision,
                    document=document,
                    generator_version=(
                        generator_version if isinstance(generator_version, str) else None
                    ),
                    extra_marks_by_index=extra_marks_by_index,
                )
                if replace and created == 0:
                    raise _NothingCreatedError
        except _NothingCreatedError:
            skipped, replaced, rooms = True, 0, 0
            quality = {"ok": 0, "review": 0, "failed": 0}
    # После пересоздания пересчёт нужен и без пригодных зон: плита была посчитана по удалённым.
    if rooms or replaced:
        await _recompute_walls(session, storage, source, settings)
    return await _finish(
        session,
        job,
        revision,
        source,
        attempt,
        skipped=skipped,
        files=files,
        counts={
            "in_file": len(document.zones) + len(document.parking_spaces),
            "created": created,
            "rejected": rejected,
        },
        artifacts=artifacts,
        replaced=replaced,
        quality=quality,
        unmatched_marks=[mark.model_dump(mode="json") for mark in document.unmatched_marks],
    )


async def _recompute_walls(
    session: AsyncSession, storage: ObjectStorage, source: _Input, settings: Settings
) -> None:
    """Появились зоны листа: конструкции вида пересчитываются с зонами (контур плиты).

    Постановка идёт в транзакции записи успеха; сбой её не рушит, разметка остаётся.
    """
    try:
        async with session.begin_nested():
            await cad_walls.schedule_after_auto_zones(
                session,
                storage,
                parent=source.parent,
                page_index=source.page_index,
                view=source.view,
                settings=settings,
            )
    except (DomainError, HTTPException, SQLAlchemyError):
        log.warning(
            "cad_walls_recompute_after_zones_failed",
            job_id=str(source.parent.id),
            page_index=source.page_index,
            view=source.view,
        )


async def _finish(
    session: AsyncSession,
    job: Job,
    revision: DocumentRevision,
    source: _Input,
    attempt: int,
    *,
    skipped: bool,
    files: list[dict[str, Any]] | None = None,
    counts: dict[str, int] | None = None,
    artifacts: list[dict[str, Any]] | None = None,
    replaced: int = 0,
    quality: dict[str, int] | None = None,
    unmatched_marks: list[dict[str, Any]] | None = None,
) -> Job:
    """Итог попытки: `zones_ready` либо `zones_skipped_existing` (на листе уже есть зоны)."""
    status = auto.RESULT_SKIPPED_EXISTING if skipped else auto.RESULT_READY
    result = {
        "result_status": status,
        "attempt": attempt,
        "generator_version": job.payload.get("generator_version"),
        "params_sha256": job.payload.get("params_sha256"),
        "dxf_sha256": job.payload.get("view_dxf_sha256"),
        "zones_sha256": files[0]["sha256"] if files else None,
        "input_sha256": revision.source_sha256,
        "parent_job_id": str(source.parent.id),
        "page_index": source.page_index,
        "view": source.view,
        "counts": counts or {"in_file": 0, "created": 0, "rejected": 0},
        # Сколько прежних авто-зон листа удалено при ручном пересоздании.
        "replaced": replaced,
        # Итог сверки созданных помещений с экспликацией и марки экспликации без зоны.
        "quality": quality or {"ok": 0, "review": 0, "failed": 0},
        "unmatched_marks": unmatched_marks or [],
        "artifacts": artifacts or [],
    }
    log.info("cad_zones_finished", job_id=str(job.id), result_status=status)
    job.payload = cad_progress.finish_attempt(
        job.payload, attempt, cad_progress.now(), outcome="succeeded", result_status=status
    )
    return await jobs_service.succeed(session, job=job, payload={"cad_result": result})
