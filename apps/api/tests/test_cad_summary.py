"""Сводка распознавания CAD проекта: листы последних открываемых ревизий по состоянию конвейера."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import DocumentKind, GeometryStatus, JobStatus, JobType
from app.models import Document, DocumentRevision, Job, Project, Sheet, Workspace
from app.models.cad_decision import DECISION_VIEW_APPROVAL, CadDecision
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad_pipeline
from tests.conftest import DEV_USER_ID, FakeObjectStorage, make_context
from tests.doc_questions_support import add_pdf, make_project
from tests.test_cad_queue import BASE, add_job, queue_settings


def summary_url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/summary"


def add_sheets(session: AsyncSession, revision_id: uuid.UUID, labels: list[str]) -> None:
    for index, label in enumerate(labels):
        session.add(Sheet(revision_id=revision_id, page_index=index, page_label=label, rotation=0))


def convert_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    pages: list[int],
    status: JobStatus,
    minutes: int = 0,
) -> Job:
    """Конвертация страниц: у успешной в итоге по одному виду с DXF на страницу."""
    payload: dict[str, Any] = {"revision_id": str(revision_id), "params": {"pages": pages}}
    if status is JobStatus.SUCCEEDED:
        payload["cad_result"] = {
            "attempt": 1,
            "pages": [{"index": page, "views": [{"view": 0}]} for page in pages],
            "artifacts": [
                {"name": f"views/p{page + 1:03d}_v00/plan_candidates.dxf"} for page in pages
            ],
        }
    return add_job(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        status=status,
        minutes=minutes,
        job_type=JobType.CAD_PDF_CONVERT,
        payload=payload,
        attempt=1,
    )


def child_job(
    session: AsyncSession,
    *,
    parent: Job,
    job_type: JobType,
    page_index: int,
    status: JobStatus,
    minutes: int = 1,
) -> Job:
    assert parent.workspace_id is not None
    return add_job(
        session,
        workspace_id=parent.workspace_id,
        project_id=parent.project_id,
        status=status,
        minutes=minutes,
        job_type=job_type,
        payload={
            "revision_id": parent.payload["revision_id"],
            "parent_job_id": str(parent.id),
            "page_index": page_index,
            "view": 0,
            "cad_result": {"attempt": 1},
        },
        attempt=1,
    )


async def test_summary_is_closed_when_the_flag_is_off(
    build_api: Callable[..., AsyncClient],
) -> None:
    async with build_api(make_context(), settings=queue_settings(flag=False)) as api:
        response = await api.get(summary_url(str(uuid.uuid4())))
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_summary_of_a_missing_project_is_404(build_api: Callable[..., AsyncClient]) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        assert (await api.get(summary_url(str(uuid.uuid4())))).status_code == 404


async def test_summary_of_another_workspace_project_is_404(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    stranger = Project(workspace_id=second_workspace.id, name="Чужой")
    db_session.add(stranger)
    await db_session.commit()
    async with build_api(make_context(), settings=queue_settings()) as api:
        assert (await api.get(summary_url(str(stranger.id)))).status_code == 404


async def test_empty_project_summary_is_zeros(build_api: Callable[..., AsyncClient]) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        assert (await api.get(summary_url(project_id))).json() == {
            "sheets_total": 0,
            "sheets_done": 0,
            "sheets_review": 0,
            "sheets_running": 0,
            "sheets_failed": 0,
            "sheets_idle": 0,
            "documents_total": 0,
            "documents": [],
        }


async def test_summary_counts_sheets_of_the_latest_openable_revisions(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        # Старая ревизия документа и её работа в сводку не входят.
        old = await add_pdf(db_session, fake_storage, project_id, "АР План.pdf")
        # Явная дата: иначе ревизия «сейчас» оказывается новее ревизии BASE + 1 день.
        old.created_at = BASE
        add_sheets(db_session, old.id, ["План 1 этажа"])
        convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=old.id,
            pages=[0],
            status=JobStatus.FAILED,
        )
        payload = b"%PDF-1.7 second"
        latest = DocumentRevision(
            document_id=old.document_id,
            source_filename="АР План.pdf",
            source_mime="application/pdf",
            source_size=len(payload),
            source_sha256=hashlib.sha256(payload).hexdigest(),
            storage_key=f"test/{uuid.uuid4()}",
            created_at=BASE + timedelta(days=1),
        )
        db_session.add(latest)
        await db_session.flush()
        # План без работы (idle) и пять листов в разных состояниях.
        add_sheets(
            db_session, latest.id, ["Лист 1", "Лист 2", "Лист 3", "Лист 4", "План 5", "Лист 6"]
        )
        jobs = {
            index: convert_job(
                db_session,
                workspace_id=workspace_id,
                project_id=pid,
                revision_id=latest.id,
                pages=[index],
                status=status,
            )
            for index, status in (
                (0, JobStatus.SUCCEEDED),
                (1, JobStatus.SUCCEEDED),
                (2, JobStatus.SUCCEEDED),
                (3, JobStatus.QUEUED),
                (5, JobStatus.FAILED),
            )
        }
        # Идентификаторы заданий-родителей появляются при записи.
        await db_session.flush()
        child_job(
            db_session,
            parent=jobs[0],
            job_type=JobType.CAD_WALLS,
            page_index=0,
            status=JobStatus.SUCCEEDED,
        )
        child_job(
            db_session,
            parent=jobs[0],
            job_type=JobType.CAD_ZONES,
            page_index=0,
            status=JobStatus.SUCCEEDED,
        )
        approval = CadDecision(
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=latest.id,
            kind=DECISION_VIEW_APPROVAL,
            job_id=jobs[0].id,
            attempt=1,
            page_index=0,
            view=0,
            artifact_sha256="a" * 64,
            decided_by=DEV_USER_ID,
        )
        db_session.add(approval)
        # Необязательный 3D DXF с отказом листа не портит.
        child_job(
            db_session,
            parent=jobs[0],
            job_type=JobType.CAD_FLOOR3D_DXF,
            page_index=0,
            status=JobStatus.FAILED,
        )
        child_job(
            db_session,
            parent=jobs[1],
            job_type=JobType.CAD_WALLS,
            page_index=1,
            status=JobStatus.RUNNING,
        )
        child_job(
            db_session,
            parent=jobs[2],
            job_type=JobType.CAD_WALLS,
            page_index=2,
            status=JobStatus.FAILED,
        )
        # Второй документ: один план без работы. Третий: геометрия не готова. Четвёртый: не PDF.
        other = await add_pdf(db_session, fake_storage, project_id, "КР План.pdf")
        add_sheets(db_session, other.id, ["План подвала"])
        broken = await add_pdf(db_session, fake_storage, project_id, "ОВ План.pdf")
        add_sheets(db_session, broken.id, ["План 1"])
        broken.geometry_status = GeometryStatus.FAILED
        package = await add_pdf(db_session, fake_storage, project_id, "Пакет.zip")
        add_sheets(db_session, package.id, ["План 2"])
        package_document = await db_session.get(Document, package.document_id)
        assert package_document is not None
        package_document.document_kind = DocumentKind.RECOGNIZED_PACKAGE
        await db_session.commit()

        body = (await api.get(summary_url(project_id))).json()
        assert body == {
            "sheets_total": 7,
            "sheets_done": 1,
            "sheets_review": 0,
            "sheets_running": 2,
            "sheets_failed": 2,
            "sheets_idle": 2,
            "documents_total": 2,
            "documents": [
                {
                    "document_id": str(old.document_id),
                    "sheets_total": 6,
                    "sheets_done": 1,
                    "sheets_review": 0,
                    "sheets_running": 2,
                    "sheets_failed": 2,
                    "sheets_idle": 1,
                },
                {
                    "document_id": str(other.document_id),
                    "sheets_total": 1,
                    "sheets_done": 0,
                    "sheets_review": 0,
                    "sheets_running": 0,
                    "sheets_failed": 0,
                    "sheets_idle": 1,
                },
            ],
        }
        assert body["sheets_total"] == sum(
            body[key] for key in ("sheets_done", "sheets_running", "sheets_failed", "sheets_idle")
        )
        await _assert_summary_matches_pipelines(api, project_id, [latest.id, other.id])

        # Без одобрения человеком лист не готов: и в конвейере, и в сводке он «на проверку».
        approval.revoked_at = BASE
        approval.revoked_by = DEV_USER_ID
        await db_session.commit()
        body = (await api.get(summary_url(project_id))).json()
        assert (body["sheets_done"], body["sheets_review"]) == (0, 1)
        await _assert_summary_matches_pipelines(api, project_id, [latest.id, other.id])


async def _assert_summary_matches_pipelines(
    api: AsyncClient, project_id: str, revision_ids: list[uuid.UUID]
) -> None:
    """Счётчики сводки - это подсчёт `state` листов тех же ревизий."""
    states: list[str] = []
    for revision_id in revision_ids:
        response = await api.get(
            f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad/pipeline"
        )
        assert response.status_code == 200, response.text
        states.extend(sheet["state"] for sheet in response.json()["sheets"])
    body = (await api.get(summary_url(project_id))).json()
    assert body["sheets_total"] == len(states)
    for state in ("done", "review", "running", "failed", "idle"):
        assert body[f"sheets_{state}"] == states.count(state), state


async def _pipeline_sheet(
    api: AsyncClient, project_id: str, revision_id: uuid.UUID
) -> dict[str, Any]:
    response = await api.get(f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad/pipeline")
    assert response.status_code == 200, response.text
    (sheet,) = response.json()["sheets"]
    assert isinstance(sheet, dict)
    return sheet


async def test_pipeline_keeps_the_ready_run_while_a_newer_one_is_not_ready(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    """Показывается самое новое готовое задание, более новое, но не готовое — `update`."""
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        revision = await add_pdf(db_session, fake_storage, project_id, "АР План.pdf")
        add_sheets(db_session, revision.id, ["План 1 этажа"])
        ready = convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=revision.id,
            pages=[0],
            status=JobStatus.SUCCEEDED,
        )
        await db_session.flush()
        child_job(
            db_session,
            parent=ready,
            job_type=JobType.CAD_WALLS,
            page_index=0,
            status=JobStatus.SUCCEEDED,
        )
        newer = convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=revision.id,
            pages=[0],
            status=JobStatus.QUEUED,
            minutes=10,
        )
        await db_session.commit()

        for status in (JobStatus.QUEUED, JobStatus.FAILED, JobStatus.CANCELLED):
            newer.status = status
            await db_session.commit()
            sheet = await _pipeline_sheet(api, project_id, revision.id)
            assert sheet["convert"]["job_id"] == str(ready.id)
            assert sheet["update"]["job_id"] == str(newer.id)
            assert sheet["update"]["status"] == status.value
            (view,) = sheet["views"]
            assert view["walls"]["status"] == "succeeded"

        # Обновление завершилось с видами: оно и показывается, обновления нет.
        newer.status = JobStatus.SUCCEEDED
        newer.payload = {
            **newer.payload,
            "cad_result": {"attempt": 1, "pages": [{"index": 0, "views": [{"view": 0}]}]},
        }
        await db_session.commit()
        sheet = await _pipeline_sheet(api, project_id, revision.id)
        assert sheet["convert"]["job_id"] == str(newer.id)
        assert sheet["update"] is None
        assert sheet["views"][0]["walls"] is None


async def test_pipeline_shows_the_only_queued_run_without_update(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        revision = await add_pdf(db_session, fake_storage, project_id, "АР План.pdf")
        add_sheets(db_session, revision.id, ["План 1 этажа"])
        only = convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=uuid.UUID(project_id),
            revision_id=revision.id,
            pages=[0],
            status=JobStatus.QUEUED,
        )
        await db_session.commit()
        sheet = await _pipeline_sheet(api, project_id, revision.id)
        assert sheet["convert"]["job_id"] == str(only.id)
        assert sheet["update"] is None
        assert sheet["views"] == []


async def test_summary_excludes_non_calc_and_respects_manual_override(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pz = await add_pdf(db_session, fake_storage, project_id, "Дом-П-ПЗ.pdf")
        # Включение тома вручную не превращает текстовые страницы в планы CAD.
        add_sheets(db_session, pz.id, ["ПЗ лист 1", "План участка"])
        ar = await add_pdf(db_session, fake_storage, project_id, "Дом-П-АР1.pdf")
        add_sheets(db_session, ar.id, ["План 1 этажа", "План 2 этажа"])
        await db_session.commit()

        # По умолчанию в сводку попадает только АР (2 листа); ПЗ не попадает.
        body = (await api.get(summary_url(project_id))).json()
        assert body["documents_total"] == 1
        assert body["sheets_total"] == 2

        # Включаем ПЗ вручную — теперь 2 документа, 3 листа.
        assert (
            await api.patch(f"/api/v1/documents/{pz.document_id}", json={"include_in_calc": True})
        ).status_code == 200
        body = (await api.get(summary_url(project_id))).json()
        assert body["documents_total"] == 2
        assert body["sheets_total"] == 3

        # Убираем АР из расчёта — остаётся только ПЗ (1 документ, 1 лист).
        assert (
            await api.patch(f"/api/v1/documents/{ar.document_id}", json={"include_in_calc": False})
        ).status_code == 200
        body = (await api.get(summary_url(project_id))).json()
        assert body["documents_total"] == 1
        assert body["sheets_total"] == 1


async def test_summary_includes_kr_monolith_sheets_per_document(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        kr = await add_pdf(db_session, fake_storage, project_id, "Дом-П-КР1.pdf")
        add_sheets(db_session, kr.id, ["Схема 1", "Схема 2", "Схема 3"])
        db_session.add_all(
            [
                CadMonolithSheet(
                    workspace_id=workspace_id,
                    project_id=pid,
                    revision_id=kr.id,
                    page_index=1,
                    sheet_kind="vertical",
                    extraction_mode="vector_hatch",
                    mask_status="ready",
                    polygons_storage_key="test/masks.json",
                    counts={"walls": 1},
                ),
                CadMonolithSheet(
                    workspace_id=workspace_id,
                    project_id=pid,
                    revision_id=kr.id,
                    page_index=2,
                    sheet_kind="horizontal",
                    extraction_mode="vector_fill",
                    mask_status="approved",
                    polygons_storage_key="test/masks.json",
                    counts={"walls": 1},
                ),
                CadMonolithSheet(
                    workspace_id=workspace_id,
                    project_id=pid,
                    revision_id=kr.id,
                    page_index=3,
                    sheet_kind="vertical",
                    extraction_mode="vector_hatch",
                    mask_status="needs_review",
                    polygons_storage_key="test/masks.json",
                    counts={"walls": 1},
                ),
            ]
        )
        await db_session.commit()

        body = (await api.get(summary_url(project_id))).json()
        assert body["sheets_total"] == 3
        # Маски без замечаний движка (`ready`) ждут человека наравне с `needs_review`.
        assert body["sheets_done"] == 1
        assert body["sheets_review"] == 2
        assert body["documents"] == [
            {
                "document_id": str(kr.document_id),
                "sheets_total": 3,
                "sheets_done": 1,
                "sheets_review": 2,
                "sheets_running": 0,
                "sheets_failed": 0,
                "sheets_idle": 0,
            }
        ]


async def test_pipeline_reads_jobs_without_attempt_history(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    """История попыток состоянию листа не нужна: копии для чтения её не несут, в базе она цела."""
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        ar = await add_pdf(db_session, fake_storage, project_id, "Дом-П-АР1.pdf")
        add_sheets(db_session, ar.id, ["План 1 этажа"])
        job = convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=ar.id,
            pages=[0],
            status=JobStatus.SUCCEEDED,
        )
        job.payload = {**job.payload, "cad_attempts": [{"events": ["шаг"]}], "cad_results": [{}]}
        await db_session.commit()

        loaded = await cad_pipeline.load_jobs(
            db_session, workspace_id=workspace_id, project_id=pid, revision_ids=[ar.id]
        )
        [copy] = loaded[str(ar.id)]
        assert copy is not job
        assert copy not in db_session
        assert copy.id == job.id
        assert set(copy.payload) == {"revision_id", "params", "cad_result"}
        assert "cad_attempts" in job.payload

        body = (await api.get(summary_url(project_id))).json()
        # Конструкций ещё нет - `idle`; без итога конвертации лист был бы `failed`.
        assert (body["sheets_total"], body["sheets_idle"]) == (1, 1)


def _kr_sheet(
    revision: DocumentRevision,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    page_index: int,
    mask_status: str,
    masks: bool,
) -> CadMonolithSheet:
    """Строка КР (страницы с 1); `masks` - опубликованы ли контуры."""
    return CadMonolithSheet(
        workspace_id=workspace_id,
        project_id=project_id,
        revision_id=revision.id,
        page_index=page_index,
        sheet_kind="vertical",
        extraction_mode="vector_hatch",
        mask_status=mask_status,
        polygons_storage_key="test/masks.json",
        counts={"walls": 1 if masks else 0},
    )


async def test_kr_row_without_masks_does_not_hide_the_ready_cad(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        revision = await add_pdf(db_session, fake_storage, project_id, "Дом-П-КР1.pdf")
        add_sheets(db_session, revision.id, ["План 1", "Схема 2"])
        convert = convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=revision.id,
            pages=[0],
            status=JobStatus.SUCCEEDED,
        )
        await db_session.flush()
        for job_type in (JobType.CAD_WALLS, JobType.CAD_ZONES):
            child_job(
                db_session,
                parent=convert,
                job_type=job_type,
                page_index=0,
                status=JobStatus.SUCCEEDED,
            )
        db_session.add(
            CadDecision(
                workspace_id=workspace_id,
                project_id=pid,
                revision_id=revision.id,
                kind=DECISION_VIEW_APPROVAL,
                job_id=convert.id,
                attempt=1,
                page_index=0,
                view=0,
                artifact_sha256="a" * 64,
                decided_by=DEV_USER_ID,
            )
        )
        first = _kr_sheet(
            revision,
            workspace_id=workspace_id,
            project_id=pid,
            page_index=1,
            mask_status="ready",
            masks=False,
        )
        second = _kr_sheet(
            revision,
            workspace_id=workspace_id,
            project_id=pid,
            page_index=2,
            mask_status="ready",
            masks=True,
        )
        db_session.add_all([first, second])
        await db_session.commit()

        body = (await api.get(summary_url(project_id))).json()
        assert (body["sheets_total"], body["sheets_done"], body["sheets_review"]) == (2, 1, 1)

        # Появились контуры - тот же лист ждёт проверки, CAD его готовым не делает.
        first.counts = {"walls": 1}
        await db_session.commit()
        body = (await api.get(summary_url(project_id))).json()
        assert (body["sheets_total"], body["sheets_done"], body["sheets_review"]) == (2, 0, 2)


async def test_running_kr_volume_marks_only_its_sheets_without_masks(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        # У первого тома задание в очереди, у второго - уже завершено.
        active = await add_pdf(db_session, fake_storage, project_id, "Дом-П-КР1.pdf")
        add_sheets(db_session, active.id, ["Схема 1", "Схема 2", "Схема 3", "План 4"])
        finished = await add_pdf(db_session, fake_storage, project_id, "Дом-П-КР2.pdf")
        add_sheets(db_session, finished.id, ["Схема 1"])
        for revision, page_index, mask_status, masks in (
            (active, 1, "ready", True),
            (active, 2, "pending", False),
            (active, 3, "failed", False),
            (finished, 1, "pending", False),
        ):
            db_session.add(
                _kr_sheet(
                    revision,
                    workspace_id=workspace_id,
                    project_id=pid,
                    page_index=page_index,
                    mask_status=mask_status,
                    masks=masks,
                )
            )
        jobs = [
            add_job(
                db_session,
                workspace_id=workspace_id,
                project_id=pid,
                status=status,
                job_type=JobType.CAD_MONOLITH,
                payload={"revision_id": str(revision.id)},
            )
            for revision, status in (
                (active, JobStatus.QUEUED),
                (finished, JobStatus.SUCCEEDED),
            )
        ]
        await db_session.commit()

        keys = ("total", "done", "review", "running", "failed", "idle")
        for status in (JobStatus.QUEUED, JobStatus.RUNNING):
            jobs[0].status = status
            await db_session.commit()
            body = (await api.get(summary_url(project_id))).json()
            by_document = {
                item["document_id"]: tuple(item[f"sheets_{key}"] for key in keys)
                for item in body["documents"]
            }
            assert by_document == {
                str(active.document_id): (4, 0, 1, 1, 1, 1),
                str(finished.document_id): (1, 0, 0, 0, 0, 1),
            }
