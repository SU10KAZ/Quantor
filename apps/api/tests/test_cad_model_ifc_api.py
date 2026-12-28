"""Выгрузка «Здания» в IFC (ADR-0071): флаги, доступ, одобрение вида, файл и отчёт."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.models import Job, Workspace
from app.services import jobs as jobs_service
from app.storage.base import StoredObject
from app.worker import registry
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_building3d_api import floor_tools  # noqa: F401
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_mep import APPROVAL


def _settings(tools: Path, tmp_path: Path) -> Settings:
    settings = walls_settings(tools, tmp_path)
    return settings.model_copy(update={"feature_flags": "cad.export=true,cad.ifc_export=true"})


def _url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/ifc"


async def _run(session: AsyncSession, storage: FakeObjectStorage, settings: Settings) -> Job:
    await session.commit()
    job = await jobs_service.claim(
        session,
        worker_id="ifc-test",
        job_types=[JobType.CAD_MODEL_IFC.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None
    handler = registry.handler_for(job.job_type)
    assert handler is not None
    return await handler(session, job, storage, settings)


def test_job_belongs_to_main_worker_only() -> None:
    assert JobType.CAD_MODEL_IFC.value in registry.supported_types()
    assert JobType.CAD_MODEL_IFC not in CAD_HANDLERS


async def test_own_flag_closes_the_route(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    floor_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    async with build_api(make_context(), settings=walls_settings(floor_tools, tmp_path)) as api:
        response = await api.post(_url(str(uuid.uuid4())))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_only_approved_view_reaches_the_file(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    floor_tools: Path,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(floor_tools, tmp_path)
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        url = _url(project_id)
        assert (await api.get(url)).json() is None

        queued = await api.post(url)
        assert queued.status_code == 202, queued.text
        assert (await api.post(url)).json()["job_id"] == queued.json()["job_id"]
        empty = await _run(db_session, fake_storage, settings)
        assert empty.status is JobStatus.FAILED
        assert empty.error_code == "CAD_MODEL_IFC_EMPTY"
        failed_file = await api.get(f"{url}/{queued.json()['job_id']}/file")
        assert failed_file.status_code == 404

        base = f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad"
        approved = await api.post(f"{base}/{job_id}/views/0/1/approval", json=APPROVAL)
        assert approved.status_code == 201, approved.text
        await db_session.commit()
        ready_id = (await api.post(url)).json()["job_id"]
        job = await _run(db_session, fake_storage, settings)
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)

        state = (await api.get(url)).json()
        assert state["job_id"] == ready_id and state["status"] == "succeeded"
        assert state["file"]["job_id"] == ready_id
        report = state["file"]["report"]
        assert report["floors_exported"] == 1 and sum(report["elements"].values()) > 0
        file = await api.get(f"{url}/{ready_id}/file")
        assert file.status_code == 200
        assert file.content.startswith(b"ISO-10303-21;") and len(file.content) == report["size"]
        assert file.content.count(b"=IFCEXTRUDEDAREASOLID(") == sum(report["elements"].values())

        # Отменённая на ходу выгрузка успехом не становится и прежний файл не прячет.
        lost_id = (await api.post(url)).json()["job_id"]
        put_stream = fake_storage.put_stream

        async def cancel_meanwhile(*args: Any, **kwargs: Any) -> StoredObject:
            stored = await put_stream(*args, **kwargs)
            await db_session.execute(
                update(Job)
                .where(Job.id == uuid.UUID(lost_id))
                .values(status=JobStatus.CANCELLED)
                .execution_options(synchronize_session=False)
            )
            await db_session.commit()
            return stored

        monkeypatch.setattr(fake_storage, "put_stream", cancel_meanwhile)
        lost = await _run(db_session, fake_storage, settings)
        assert lost.status is JobStatus.CANCELLED
        state = (await api.get(url)).json()
        assert state["status"] == "cancelled" and state["file"]["job_id"] == ready_id

        # Пропавший файл - понятная ошибка до начала ответа, а не оборванное тело.
        fake_storage.objects.clear()
        assert (await api.get(f"{url}/{ready_id}/file")).status_code != 200
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as foreign:
        assert (await foreign.get(f"{url}/{ready_id}/file")).status_code == 404
