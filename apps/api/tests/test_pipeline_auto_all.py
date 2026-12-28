"""Автозапуск расчёта листов у всех проектов (`PIPELINE_AUTO_SCOPE=all`, ADR-0075)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.domain import AUTO_START_KEY, GeometryStatus, JobStatus, JobType, OverrideScope
from app.models import DocumentRevision, FeatureFlagOverride, Job, Project, Workspace
from app.services import cad as cad_service
from app.services import jobs as jobs_service
from app.services import pipeline_auto, sheet_passports
from app.services.job_runner import execute_pdf_geometry_extract
from tests.conftest import DEV_WORKSPACE_ID, FakeObjectStorage, clean_settings, make_context
from tests.test_cad_summary import add_sheets
from tests.test_page_geometry import build_pdf
from tests.test_pipeline_auto import _converted, _count, _parent, _passport, _pdf, _project

SINCE = datetime(2026, 12, 1, tzinfo=UTC)


def all_settings(**fields: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "feature_flags": "cad.export=true",
        "pipeline_auto": "",
        "pipeline_auto_scope": "all",
        "pipeline_auto_since": SINCE,
        **fields,
    }
    return clean_settings(**values)


async def _volume(
    session: AsyncSession,
    project: Project,
    name: str,
    *,
    plans: int = 1,
    created_at: datetime | None = None,
) -> DocumentRevision:
    """Том: `plans` листов-планов и ещё один разрез последней страницей."""
    revision = await _pdf(session, project, name)
    revision.geometry_status = GeometryStatus.READY
    if created_at is not None:
        revision.created_at = created_at
    add_sheets(session, revision.id, [str(page + 1) for page in range(plans + 1)])
    for page in range(plans):
        await _passport(session, revision, page, "floor_plan")
    await _passport(session, revision, plans, "section")
    return revision


async def _passports_done(
    session: AsyncSession,
    project: Project,
    settings: Settings,
    *,
    started_at: datetime | None = None,
) -> None:
    job = await _parent(session, project, JobType.SHEET_PASSPORT_EXTRACT)
    job.status = JobStatus.SUCCEEDED
    job.started_at = started_at
    await pipeline_auto.after_passports(session, job, settings)
    await session.commit()


async def _converts(session: AsyncSession, project: Project) -> list[Job]:
    rows = await session.scalars(
        select(Job)
        .where(Job.project_id == project.id, Job.job_type == JobType.CAD_PDF_CONVERT)
        .order_by(Job.created_at)
    )
    return list(rows)


def test_settings_default_to_the_pilot_and_since_needs_a_timezone() -> None:
    default = clean_settings(environment="test")
    assert Settings.model_fields["pipeline_auto_scope"].default == "pilot"
    assert clean_settings(environment="test", pipeline_auto_since="").pipeline_auto_since is None
    assert default.pipeline_auto_max_sheets_per_project > 0
    with pytest.raises(ValidationError):
        clean_settings(environment="test", pipeline_auto_since="2026-12-01T00:00:00")


async def test_only_plans_of_new_ar_volumes_start(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    old = await _volume(
        db_session, project, "АР1 старый.pdf", created_at=SINCE - timedelta(seconds=1)
    )
    new = await _volume(db_session, project, "АР2 новый.pdf", plans=2)
    await _volume(db_session, project, "КР1.pdf")
    await _volume(db_session, project, "ИОС4.pdf")
    await _volume(db_session, project, "ПБ.pdf")

    await _passports_done(db_session, project, all_settings())

    assert await _converted(db_session, project) == [(str(new.id), 0), (str(new.id), 1)]
    assert old.created_at < SINCE
    jobs = await _converts(db_session, project)
    assert all(job.payload[AUTO_START_KEY] is True for job in jobs)
    assert jobs[0].payload["params"]["scales"] == {"0": {"auto": True}}
    # Вопросы к документации и всё остальное - не расчёт листов.
    types = set(await db_session.scalars(select(Job.job_type).where(Job.project_id == project.id)))
    assert types == {JobType.SHEET_PASSPORT_EXTRACT, JobType.CAD_PDF_CONVERT}


async def test_nothing_starts_by_default_or_without_since_or_flag(
    db_session: AsyncSession,
) -> None:
    project = await _project(db_session)
    revision = await _volume(db_session, project, "АР1.pdf")
    geometry = await _parent(db_session, project, JobType.PDF_GEOMETRY_EXTRACT)
    geometry.payload = {"revision_id": str(revision.id)}
    await db_session.commit()

    for settings in (
        all_settings(pipeline_auto_scope="pilot"),
        all_settings(pipeline_auto_since=None),
        all_settings(feature_flags=""),
    ):
        await pipeline_auto.after_revision_ready(db_session, geometry, settings)
        assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == 0
        assert await pipeline_auto.auto_since(db_session, project, settings) is None
    await _passports_done(db_session, project, all_settings(feature_flags=""))
    assert await _converts(db_session, project) == []


async def test_flag_of_the_workspace_decides(
    db_session: AsyncSession, second_workspace: Workspace
) -> None:
    ours = await _project(db_session)
    theirs = Project(workspace_id=second_workspace.id, name="Соседний")
    db_session.add_all(
        [
            theirs,
            FeatureFlagOverride(
                flag_key="cad.export",
                scope=OverrideScope.WORKSPACE,
                workspace_id=DEV_WORKSPACE_ID,
                enabled=True,
            ),
        ]
    )
    await db_session.commit()
    settings = all_settings(feature_flags="")

    assert await pipeline_auto.auto_since(db_session, ours, settings) == SINCE
    assert await pipeline_auto.auto_since(db_session, theirs, settings) is None


async def test_pilot_projects_keep_their_own_rules(db_session: AsyncSession) -> None:
    """Проект пилота ИИ сам не считается: за преобразованием там идут платные вызовы."""
    pilot, paid = await _project(db_session), await _project(db_session)
    settings = all_settings(
        pipeline_auto=json.dumps({"project_ids": [str(pilot.id)]}),
        cad_ai_loop=json.dumps({"project_id": str(paid.id), "sources": {"pz": "/data/pz.md"}}),
    )
    await _volume(db_session, paid, "АР1.pdf")
    await _passports_done(db_session, paid, settings)

    assert await pipeline_auto.auto_since(db_session, pilot, settings) is None
    assert await _converts(db_session, paid) == []


async def test_limits_of_project_and_workspace(db_session: AsyncSession) -> None:
    first, second = await _project(db_session), await _project(db_session)
    await _volume(db_session, first, "АР1.pdf", plans=5)
    await _volume(db_session, second, "АР1.pdf", plans=5)
    settings = all_settings(
        pipeline_auto_max_sheets_per_project=3, pipeline_auto_max_sheets_per_workspace=4
    )

    await _passports_done(db_session, first, settings)
    await _passports_done(db_session, second, settings)
    assert len(await _converts(db_session, first)) == 3
    assert len(await _converts(db_session, second)) == 1

    # Предел - на одновременные листы: место освободилось, следующий разбор ставит остаток.
    for job in await _converts(db_session, first):
        job.status = JobStatus.FAILED
    await db_session.commit()
    await _passports_done(db_session, first, settings)
    pages = [page for _revision, page in await _converted(db_session, first)]
    assert pages == [0, 1, 2, 3, 4]


async def test_repeat_does_not_duplicate_sheets(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    revision = await _volume(db_session, project, "АР1.pdf", plans=2)
    # Первый лист человек уже запускал и отменил: сам он не повторяется.
    manual = await cad_service.schedule_convert(
        db_session,
        project=project,
        revision=revision,
        pages=[0],
        settings=all_settings(),
        auto_scale=True,
    )
    manual.status = JobStatus.CANCELLED
    await db_session.commit()

    await _passports_done(db_session, project, all_settings())
    await _passports_done(db_session, project, all_settings())

    assert sorted(await _converted(db_session, project)) == [
        (str(revision.id), 0),
        (str(revision.id), 1),
    ]


async def test_same_file_uploaded_twice_starts_once(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    """Загрузка -> геометрия -> паспорта -> расчёт; повторная загрузка файла ничего не добавляет."""
    settings = all_settings(pipeline_auto_since=datetime.now(UTC) - timedelta(minutes=5))
    project = await _project(db_session)
    file = {"file": ("АР1.pdf", build_pdf([(595.0, 841.0, 0)] * 2), "application/pdf")}
    async with build_api(make_context(), settings=settings) as api:
        for duplicate in (False, True):
            response = await api.post(f"/api/v1/projects/{project.id}/uploads", files=file)
            assert response.status_code in (200, 201), response.text
            assert response.json()["is_duplicate"] is duplicate
            queued = await db_session.scalars(
                select(Job).where(
                    Job.project_id == project.id,
                    Job.job_type == JobType.PDF_GEOMETRY_EXTRACT,
                    Job.status == JobStatus.QUEUED,
                )
            )
            for job in list(queued):
                await execute_pdf_geometry_extract(
                    db_session, job, storage=fake_storage, settings=settings
                )
                revision = await db_session.get(
                    DocumentRevision, uuid.UUID(job.payload["revision_id"])
                )
                assert revision is not None
                await _passport(db_session, revision, 1, "floor_plan")
            await _passports_done(db_session, project, settings)

    assert await _count(db_session, project, JobType.PDF_GEOMETRY_EXTRACT) == 1
    assert len(await _converted(db_session, project)) == 1


async def test_new_file_queues_passports_of_new_files_only(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    old = await _volume(db_session, project, "АР1.pdf", created_at=SINCE - timedelta(days=1))
    new = await _volume(db_session, project, "АР2.pdf")
    for revision, expected in ((old, 0), (new, 1), (new, 1)):
        geometry = await _parent(db_session, project, JobType.PDF_GEOMETRY_EXTRACT)
        geometry.payload = {"revision_id": str(revision.id)}
        await pipeline_auto.after_revision_ready(db_session, geometry, all_settings())
        assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == expected

    limited = await db_session.scalar(
        select(Job).where(Job.job_type == JobType.SHEET_PASSPORT_EXTRACT)
    )
    assert limited is not None
    assert sheet_passports.created_since_of(limited.payload) == SINCE
    # Разбор по кнопке человека - весь проект: ограниченное задание его не подменяет.
    whole = await sheet_passports.schedule_extract(db_session, project=project)
    assert whole.id != limited.id
    assert (await sheet_passports.schedule_extract(db_session, project=project)).id == whole.id


async def test_limited_passports_do_not_read_old_files(
    db_session: AsyncSession, fake_storage: FakeObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _project(db_session)
    old = await _pdf(db_session, project, "АР1.pdf")
    old.created_at = SINCE - timedelta(days=1)
    new = await _pdf(db_session, project, "АР2.pdf")
    await db_session.commit()
    read: list[uuid.UUID] = []

    async def parse(*_args: object, revision_id: uuid.UUID, **_kwargs: object) -> object:
        read.append(revision_id)
        raise sheet_passports.PassportParseError("test")

    monkeypatch.setattr(sheet_passports, "_download_and_parse", parse)
    job = await sheet_passports.schedule_extract(db_session, project=project, created_since=SINCE)
    done = await sheet_passports.execute_sheet_passport_extract(
        db_session, job, storage=fake_storage, settings=all_settings()
    )

    assert done.status is JobStatus.SUCCEEDED
    assert read == [new.id]


async def test_file_ready_during_the_parse_is_not_lost(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    revision = await _pdf(db_session, project, "АР1.pdf")
    revision.geometry_status = GeometryStatus.READY
    geometry = await _parent(db_session, project, JobType.PDF_GEOMETRY_EXTRACT)
    geometry.payload = {"revision_id": str(revision.id)}
    geometry.status = JobStatus.SUCCEEDED
    geometry.finished_at = datetime.now(UTC)
    await db_session.commit()

    # Геометрия закончилась до разбора: файл в него вошёл, второго разбора не нужно.
    await _passports_done(
        db_session, project, all_settings(), started_at=geometry.finished_at + timedelta(minutes=1)
    )
    assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == 1
    await _passports_done(
        db_session, project, all_settings(), started_at=geometry.finished_at - timedelta(minutes=1)
    )
    assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == 3


async def test_manual_launch_takes_over_the_waiting_sheet(db_session: AsyncSession) -> None:
    """Лист ждёт в автозапуске, человек нажал «Посчитать»: задание одно и уже не последнее."""
    project = await _project(db_session)
    revision = await _volume(db_session, project, "АР1.pdf", plans=2)
    await _passports_done(db_session, project, all_settings())
    waiting, other = await _converts(db_session, project)

    taken = await cad_service.schedule_convert(
        db_session,
        project=project,
        revision=revision,
        pages=[0],
        settings=all_settings(),
        auto_scale=True,
    )
    await db_session.commit()

    assert taken.id == waiting.id
    assert not jobs_service.is_auto_start(taken)
    assert jobs_service.is_auto_start(other)


async def test_retry_by_a_human_takes_over_too(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    await _volume(db_session, project, "АР1.pdf")
    await _passports_done(db_session, project, all_settings())
    (job,) = await _converts(db_session, project)
    job.status, job.error_code = JobStatus.FAILED, "JOB_TIMEOUT"
    await db_session.commit()

    assert not jobs_service.is_auto_start(await jobs_service.retry(db_session, job=job))
