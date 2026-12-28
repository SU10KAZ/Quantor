"""Повторная обработка рамок в изолированном CAD-интерпретаторе."""

import hashlib
import tempfile
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker.handler import CadError, _download, _run_while_owned, _still_owned
from app.contracts.cad_frame_review import MAX_REPORT_BYTES, FrameReport
from app.core.config import Settings
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import cad, cad_frame_review, cad_monolith, feature_flags, jobs
from app.storage.base import ObjectStorage, StorageUnavailableError

_CLI = Path(__file__).resolve().parents[4] / "tools/cad_engine/frame_review/cli.py"


async def execute_frame_review(
    session: AsyncSession, job: Job, storage: ObjectStorage, settings: Settings
) -> Job:
    owner, attempt = job.worker_id, job.attempt
    await jobs.start(session, job=job, stage="monolith_frame_review")
    await session.commit()
    try:
        if not settings.cad_engine_python:
            raise CadError(ErrorCode.CAD_ENGINE_UNAVAILABLE, "Расчёт листов на сервере не настроен")
        project = await session.get(Project, job.project_id) if job.project_id else None
        if project is None or project.workspace_id != job.workspace_id:
            raise ValueError("Нет проекта")
        flags = await feature_flags.as_mapping(
            session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
        )
        if not flags["cad.export"]:
            raise CadError(
                ErrorCode.FEATURE_DISABLED, "Расчёт листов выключен для этого пространства"
            )
        revision = await cad.revision_in_project(
            session, project=project, revision_id=UUID(job.payload["revision_id"])
        )
        if not revision:
            raise ValueError("Файл не найден")
        item = await cad_frame_review.source(session, project, revision, job.payload["page_index"])
        if not item or not item.matches(job):
            raise ValueError("Изменился лист")
        masks = await cad_monolith.read_sheet_masks(
            session,
            storage,
            workspace_id=item.workspace,
            project_id=item.project,
            revision_id=item.revision,
            page_index=item.page,
            expected_publication=item.publication,
        )
        await session.commit()
        with tempfile.TemporaryDirectory(prefix="quantor-frame-") as directory:
            root = Path(directory)
            await _download(storage, revision, root / "input.pdf")
            data = item.cli_input(masks)
            (root / "input.json").write_bytes(data)
            if not await _still_owned(session, job, owner, attempt):
                return job
            outcome = await _run_while_owned(
                session,
                job,
                owner,
                attempt,
                [settings.cad_engine_python, "-I", str(_CLI), "--verify", directory],
                limit_seconds=120,
                poll_interval=settings.worker_heartbeat_interval_seconds,
                memory_limit_mb=settings.cad_max_memory_mb,
            )
            if outcome is None:
                return job
            if outcome[0] == 124:
                raise CadError(
                    ErrorCode.JOB_TIMEOUT,
                    "Повторное построение контуров не уложилось в отведённое время",
                )
            if outcome[0]:
                raise CadError(
                    ErrorCode.CAD_ENGINE_FAILED, "Не удалось построить контуры по замечаниям"
                )
            with (root / "review.json").open("rb") as stream:
                raw = stream.read(MAX_REPORT_BYTES + 1)
            if len(raw) > MAX_REPORT_BYTES:
                raise ValueError("Отчёт слишком велик")
            report = FrameReport.model_validate_json(raw)
            item.check(report, masks)
            checked_holes = None
            if report.has_holes():
                with (root / "review.sha256").open("rb") as stream:
                    checked_holes = stream.read(65).decode("ascii")
                if checked_holes != hashlib.sha256(raw).hexdigest():
                    raise ValueError("Нет сверки вырезов с исходным растром")
        if not await _still_owned(session, job, owner, attempt):
            return job
        stored = await storage.put_bytes(item.report_key(job), raw, content_type="application/json")
        if stored.sha256 != hashlib.sha256(raw).hexdigest():
            raise ValueError("Ошибка сохранения отчёта")
        current = await cad_frame_review.source(session, project, revision, item.page, lock=True)
        if not current or not current.matches(job):
            raise ValueError("Лист изменился во время проверки")
    except StorageUnavailableError:
        failure = CadError(ErrorCode.STORAGE_UNAVAILABLE, "Нет доступа к хранилищу")
    except CadError as exc:
        failure = exc
    except (OSError, ValueError, KeyError, TypeError, DomainError):
        failure = CadError(ErrorCode.CAD_RESULT_NOT_READY, "Проверьте версию листа и замечания")
    else:
        if await _still_owned(session, job, owner, attempt, lock=True):
            return await jobs.succeed(
                session,
                job=job,
                payload={
                    "report_attempt": attempt,
                    "report_sha256": stored.sha256,
                    "checked_holes_sha256": checked_holes,
                    "input_sha256": hashlib.sha256(data).hexdigest(),
                },
            )
        return job
    if await _still_owned(session, job, owner, attempt, lock=True):
        return await jobs.fail(
            session, job=job, error_code=failure.code.value, error_message=failure.message
        )
    return job
