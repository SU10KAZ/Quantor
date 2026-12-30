"""Профиль черновой выгрузки тома: файл другого профиля не выдаётся за запрошенный."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import JobStatus, JobType
from app.models import Job, Project
from app.services import cad_mask_ifc_job
from app.services.cad_model_ifc_job import VIEW_COORDINATION, VIEW_REFERENCE_12
from tests.conftest import clean_settings, make_context

EPOCH = datetime(2026, 12, 1, tzinfo=UTC)
REVISION = uuid.UUID(int=7)
FLAGS = "cad.export=true,cad.ifc_export=true"


@pytest.fixture
async def project(db_session: AsyncSession) -> Project:
    item = Project(workspace_id=DEV_WORKSPACE_ID, name="Профиль IFC")
    db_session.add(item)
    await db_session.commit()
    return item


async def _job(
    session: AsyncSession, project: Project, minutes: int, status: JobStatus, view: str | None
) -> Job:
    """Задание выгрузки; `view=None` - поставлено до появления профиля, ключа в payload нет."""
    payload: dict[str, object] = {
        "project_id": str(project.id),
        "revision_id": str(REVISION),
        "frame": "volume",
    }
    if view is not None:
        payload["view_definition"] = view
    if status is JobStatus.SUCCEEDED:
        payload["report"] = {
            "revision_id": str(REVISION),
            "masks_job_id": str(uuid.UUID(int=8)),
            "filename": "КР3.pdf",
            "generator_version": "test",
            "frame": "volume",
            "views_total": 1,
            "views_exported": 1,
            "storeys": 1,
            "elements": {"floor_slab": 1},
            "slabs_m3": 1.0,
            "verticals_m3": 0.0,
            "size": 1,
            "sha256": "a" * 64,
            **({} if view is None else {"view_definition": view}),
        }
    job = Job(
        workspace_id=project.workspace_id,
        project_id=project.id,
        job_type=JobType.CAD_MASK_IFC,
        status=status,
        created_at=EPOCH + timedelta(minutes=minutes),
        payload=payload,
    )
    session.add(job)
    await session.commit()
    return job


async def _latest_id(
    session: AsyncSession,
    project: Project,
    view: str | None,
    status: JobStatus | None = None,
) -> uuid.UUID | None:
    job = await cad_mask_ifc_job.latest(
        session, project, REVISION, "volume", status=status, view_definition=view
    )
    return None if job is None else job.id


@pytest.mark.parametrize(
    ("ready_view", "failed_view"),
    [(VIEW_REFERENCE_12, VIEW_COORDINATION), (VIEW_COORDINATION, VIEW_REFERENCE_12)],
)
async def test_failed_export_does_not_return_a_file_of_another_profile(
    db_session: AsyncSession, project: Project, ready_view: str, failed_view: str
) -> None:
    ready = await _job(db_session, project, 0, JobStatus.SUCCEEDED, ready_view)
    assert await _latest_id(db_session, project, failed_view) is None

    failed = await _job(db_session, project, 1, JobStatus.FAILED, failed_view)
    assert await _latest_id(db_session, project, failed_view) == failed.id
    assert await _latest_id(db_session, project, failed_view, JobStatus.SUCCEEDED) is None
    assert await _latest_id(db_session, project, ready_view) == ready.id

    state = await cad_mask_ifc_job.read(db_session, project, failed, REVISION, "volume")
    assert (state.job_id, state.status, state.file) == (failed.id, JobStatus.FAILED, None)


async def test_failed_retry_keeps_the_file_of_its_own_profile(
    db_session: AsyncSession, project: Project
) -> None:
    own = await _job(db_session, project, 0, JobStatus.SUCCEEDED, VIEW_COORDINATION)
    await _job(db_session, project, 1, JobStatus.SUCCEEDED, VIEW_REFERENCE_12)
    failed = await _job(db_session, project, 2, JobStatus.FAILED, VIEW_COORDINATION)

    state = await cad_mask_ifc_job.read(db_session, project, failed, REVISION, "volume")
    assert state.job_id == failed.id
    assert state.file is not None and state.file.job_id == own.id
    assert state.file.report.view_definition == VIEW_COORDINATION


async def test_job_without_a_profile_is_coordination_view(
    db_session: AsyncSession, project: Project
) -> None:
    old = await _job(db_session, project, 0, JobStatus.SUCCEEDED, None)
    assert "view_definition" not in old.payload
    assert await _latest_id(db_session, project, VIEW_COORDINATION) == old.id
    assert await _latest_id(db_session, project, VIEW_REFERENCE_12) is None

    state = await cad_mask_ifc_job.read(db_session, project, old, REVISION, "volume")
    assert state.file is not None and state.file.job_id == old.id


async def test_latest_without_a_profile_sees_every_job(
    db_session: AsyncSession, project: Project
) -> None:
    await _job(db_session, project, 0, JobStatus.SUCCEEDED, None)
    ready = await _job(db_session, project, 1, JobStatus.SUCCEEDED, VIEW_REFERENCE_12)
    failed = await _job(db_session, project, 2, JobStatus.FAILED, VIEW_COORDINATION)

    # Прежний вызов: профиль не передан вовсе.
    newest = await cad_mask_ifc_job.latest(db_session, project, REVISION, "volume")
    assert newest is not None and newest.id == failed.id
    assert await _latest_id(db_session, project, None) == failed.id
    assert await _latest_id(db_session, project, None, JobStatus.SUCCEEDED) == ready.id


async def test_route_reads_the_active_profile_of_the_workspace(
    db_session: AsyncSession,
    project: Project,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ревизия здесь не предмет проверки: документ и распознанный том не нужны.
    monkeypatch.setattr("app.api.v1.cad_mask_ifc._check_revision", AsyncMock())
    ready = await _job(db_session, project, 0, JobStatus.SUCCEEDED, VIEW_REFERENCE_12)
    url = f"/api/v1/projects/{project.id}/cad/building3d/masks/ifc"
    params = {"revision_id": str(REVISION), "frame": "volume"}
    plain = clean_settings(feature_flags=FLAGS)
    reference = clean_settings(feature_flags=f"{FLAGS},cad.ifc_reference_view=true")
    async with (
        build_api(make_context(), settings=plain) as api,
        build_api(make_context(), settings=reference) as rv_api,
    ):
        hidden = await api.get(url, params=params)
        assert hidden.status_code == 200, hidden.text
        assert hidden.json() is None

        failed = await _job(db_session, project, 1, JobStatus.FAILED, VIEW_COORDINATION)
        state = (await api.get(url, params=params)).json()
        assert (state["job_id"], state["file"]) == (str(failed.id), None)

        shown = (await rv_api.get(url, params=params)).json()
        assert (shown["job_id"], shown["file"]["job_id"]) == (str(ready.id), str(ready.id))
        assert shown["file"]["report"]["view_definition"] == VIEW_REFERENCE_12
