"""Первая сборка КР по событию геометрии. PDF и выход движка синтетические."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.cad_worker import monolith_ai_calibrate, monolith_ai_review, monolith_handler
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.core.config import Settings
from app.domain import GeometryStatus, JobStatus, JobType
from app.models import Document, DocumentRevision, Job, Project
from app.services import cad_building_prebuild as prebuild
from app.services import cad_monolith, cad_queue, cad_sheet_building, jobs, pipeline_auto
from app.services.job_runner import execute_pdf_geometry_extract
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_monolith_refresh import _settings
from tests.test_cad_monolith_worker import STUB, _run_worker, monolith_tools
from tests.test_cad_qa import _upload
from tests.test_cad_sheet_building import _reference
from tests.test_page_geometry import build_pdf
from tests.test_pipeline_auto import _converted, _count, _parent, _pdf, _pilot_json, _project
from tests.test_pipeline_auto_all import SINCE, _passports_done, _volume, all_settings

__all__ = ["monolith_tools"]


async def _ready(
    session: AsyncSession, project: Project, revision: DocumentRevision, settings: Settings
) -> Job:
    job = await _parent(session, project, JobType.PDF_GEOMETRY_EXTRACT)
    job.status = JobStatus.SUCCEEDED
    job.payload = {"revision_id": str(revision.id)}
    await pipeline_auto.after_revision_ready(session, job, settings)
    await session.commit()
    return job


async def _models(session: AsyncSession, project: Project) -> list[Job]:
    return list(
        await session.scalars(
            select(Job)
            .where(Job.project_id == project.id, Job.job_type == JobType.CAD_MONOLITH)
            .order_by(Job.created_at)
        )
    )


async def test_upload_to_published_3d_cache_without_overview(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monolith_tools, tmp_path).model_copy(
        update={"pipeline_auto_scope": "all", "pipeline_auto_since": SINCE}
    )
    # Изолированный CLI возвращает вид с подтверждённым масштабом, плитой и колонной.
    page = _reference()
    page["totals"] = {"slab": {"n": 1}, "column": {"n": 1}}
    page["diagnostics"]["page_size_pt"] = [595.0, 841.0]
    page["scale"] = dict(page["scale"], source="axis_grid", engine_status="dimension_checks_passed")
    (monolith_tools / "run_monolith.py").write_text(
        STUB + f'\ndoc["pages"] = [{page!r}]\n'
        '(out_dir / "monolith_pages.json").write_text(json.dumps(doc))\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(monolith_ai_calibrate, "run_monolith_ai_calibrate", None)
    monkeypatch.setattr(monolith_ai_review, "run_monolith_ai_review", None)
    monkeypatch.setattr(monolith_handler, "_axis_scale_script_path", lambda: None)
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "test")
    monkeypatch.setattr(prebuild, "get_engine", lambda: db_engine)
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(prebuild, "get_session_factory", lambda: factory)
    monkeypatch.setattr(prebuild, "get_object_storage", lambda: fake_storage)
    async with build_api(make_context(), settings=settings) as api:
        pid, rid = await _upload(api, build_pdf([(595.0, 841.0, 0)]), "Дом-П-КР2.ГЧ.К1.pdf")
    project = await db_session.get(Project, uuid.UUID(pid))
    assert project is not None
    geometry = await db_session.scalar(
        select(Job).where(
            Job.project_id == project.id, Job.job_type == JobType.PDF_GEOMETRY_EXTRACT
        )
    )
    assert geometry is not None
    done = await execute_pdf_geometry_extract(
        db_session, geometry, storage=fake_storage, settings=settings
    )
    assert done.status == JobStatus.SUCCEEDED
    await pipeline_auto.after_revision_ready(db_session, done, settings)
    await db_session.commit()
    (model,) = await _models(db_session, project)
    assert jobs.is_auto_start(model) and model.payload["revision_id"] == rid
    assert model.payload["stage_mode"] == "auto_masks" and model.payload["page_indexes"] is None
    assert model.payload["run_ai_review"] is False and "previous_job_id" not in model.payload
    subscribed, warmed = asyncio.Event(), asyncio.Event()
    publications = prebuild._publications
    prepare = prebuild._prepare_publication

    @asynccontextmanager
    async def listen() -> AsyncIterator[asyncio.Queue[uuid.UUID]]:
        async with publications() as pending:
            subscribed.set()
            yield pending

    async def observe(job_id: uuid.UUID, config: Settings) -> None:
        await prepare(job_id, config)
        warmed.set()

    monkeypatch.setattr(prebuild, "_publications", listen)
    monkeypatch.setattr(prebuild, "_prepare_publication", observe)
    prebuild.start(settings)
    try:
        async with asyncio.timeout(5):
            await subscribed.wait()
        published = await _run_worker(db_session, fake_storage, settings, str(model.id))
        assert published.status == JobStatus.SUCCEEDED, published.error_message
        async with asyncio.timeout(5):
            await warmed.wait()
    finally:
        await prebuild.stop()
    monkeypatch.setattr(cad_sheet_building, "_model", AsyncMock(side_effect=AssertionError))
    data, _ = await cad_sheet_building.read_json(db_session, fake_storage, project, uuid.UUID(rid))
    building = CadSheetBuildingRead.model_validate_json(data)
    assert building.job_id == published.id
    assert building.floors and building.shapes_m, building.excluded
    await pipeline_auto.after_revision_ready(db_session, done, settings)
    assert await _models(db_session, project) == [published]


async def test_batch_shares_both_limits_and_queue_puts_manual_first(
    db_session: AsyncSession,
) -> None:
    project, other = await _project(db_session), await _project(db_session)
    settings = all_settings(
        pipeline_auto_max_sheets_per_project=3, pipeline_auto_max_sheets_per_workspace=3
    )
    ar = await _volume(db_session, project, "АР.pdf", plans=2)
    await _volume(db_session, project, "КР старый.pdf")
    first = await _volume(db_session, project, "КР1.pdf")
    second = await _volume(db_session, project, "КЖ2.pdf")
    await _parent(db_session, project, JobType.PDF_GEOMETRY_EXTRACT)
    for revision in (first, second):
        await _ready(db_session, project, revision, settings)
    assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == 1
    await _passports_done(db_session, project, settings)
    assert await _converted(db_session, project) == [(str(ar.id), 0)]
    assert [j.payload["revision_id"] for j in await _models(db_session, project)] == [
        str(first.id),
        str(second.id),
    ]
    await _ready(db_session, other, await _volume(db_session, other, "КР3.pdf"), settings)
    assert not await _models(db_session, other)
    manual = await _parent(db_session, project, JobType.CAD_PDF_CONVERT)
    queue = await cad_queue.build_queue(
        db_session, workspace_id=project.workspace_id, project_id=project.id
    )
    assert queue.items[0].job_id == manual.id
    assert [item.job_type for item in queue.items[1:]] == [
        JobType.CAD_MONOLITH,
        JobType.CAD_MONOLITH,
        JobType.CAD_PDF_CONVERT,
    ]
    assert [item.ahead for item in queue.items] == [0, 1, 2, 3]
    for item in queue.items:
        claimed = await jobs.claim(
            db_session,
            worker_id="test",
            lease_seconds=60,
            job_types=[JobType.CAD_MONOLITH.value, JobType.CAD_PDF_CONVERT.value],
        )
        assert claimed is not None and claimed.id == item.job_id


async def test_policy_and_unusable_or_superseded_volumes(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    revision = await _volume(db_session, project, "КР1.pdf")
    paid = json.dumps({"project_id": str(project.id), "sources": {"pz": "/data/pz.md"}})
    for settings in (
        all_settings(pipeline_auto_scope="pilot"),
        all_settings(pipeline_auto_since=None),
        all_settings(pipeline_auto_since=revision.created_at + timedelta(seconds=1)),
        all_settings(feature_flags=""),
        all_settings(cad_ai_loop=paid),
        all_settings(pipeline_auto_max_sheets_per_project=0),
        all_settings(pipeline_auto_max_sheets_per_workspace=0),
        all_settings(pipeline_auto=_pilot_json(project.id, limit=0)),
        all_settings(pipeline_auto=_pilot_json(project.id), feature_flags=""),
    ):
        await _ready(db_session, project, revision, settings)
    for name in (
        "АР.pdf",
        "ИОС1.pdf",
        "Схема.pdf",
        "КМ.pdf",
        "КР-АР.pdf",
        "ВОР КР.pdf",
        "КР2.РР.pdf",
        "КР1-К1.pdf",
        "КЖ2 Узлы и детали.pdf",
        "КР Пояснительная записка.pdf",
    ):
        await _ready(db_session, project, await _volume(db_session, project, name), all_settings())
    document = await db_session.get(Document, revision.document_id)
    assert document is not None
    document.include_in_calc_override = False
    await _ready(db_session, project, revision, all_settings())
    document.include_in_calc_override = None
    newer = await _pdf(db_session, project, "КР2.pdf")
    newer.document_id = document.id
    newer.geometry_status = GeometryStatus.PENDING
    await _ready(db_session, project, revision, all_settings())
    newer.geometry_status = GeometryStatus.READY
    await _ready(db_session, project, newer, all_settings())
    assert not await _models(db_session, project)


async def test_pilot_only_new_volumes_and_no_retry_after_failure(db_session: AsyncSession) -> None:
    project = await _project(db_session)
    settings = all_settings(
        pipeline_auto_scope="pilot",
        pipeline_auto_since=None,
        pipeline_auto=_pilot_json(project.id, limit=1),
    )
    await _volume(db_session, project, "КР старый.pdf")
    first = await _volume(db_session, project, "КР1.pdf")
    await _parent(db_session, project, JobType.LEGACY_IMPORT)
    event = await _ready(db_session, project, first, settings)
    (job,) = await _models(db_session, project)
    assert job.payload["revision_id"] == str(first.id)
    await jobs.fail(db_session, job=job, error_code="CAD_ENGINE_FAILED")
    await pipeline_auto.after_revision_ready(db_session, event, all_settings())
    await _ready(db_session, project, await _volume(db_session, project, "КР2.pdf"), settings)
    await _passports_done(db_session, project, settings)
    assert await _models(db_session, project) == [job]
    assert not await _converted(db_session, project)
    retry = await cad_monolith.schedule(
        db_session,
        project=project,
        revision=first,
        page_indexes=None,
        force=False,
        settings=settings,
        stage_mode="auto_masks",
    )
    assert retry.id != job.id and not jobs.is_auto_start(retry)


async def test_enqueue_error_rolls_back_only_the_model(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = await _project(db_session)
    revision = await _volume(db_session, project, "КР1.pdf")

    async def broken(session: AsyncSession, **kwargs: object) -> Job:
        await jobs.enqueue(
            session,
            workspace_id=project.workspace_id,
            project_id=project.id,
            job_type=JobType.CAD_MONOLITH,
        )
        raise RuntimeError("сбой после вставки")

    monkeypatch.setattr(cad_monolith, "schedule", broken)
    event = await _ready(db_session, project, revision, all_settings())
    await db_session.refresh(event)
    assert event.status == JobStatus.SUCCEEDED
    assert await _count(db_session, project, JobType.SHEET_PASSPORT_EXTRACT) == 1
    assert not await _models(db_session, project)


async def test_disabled_while_queued_skips_engine_and_does_not_restart(
    db_session: AsyncSession, fake_storage: FakeObjectStorage
) -> None:
    project = await _project(db_session)
    revision = await _volume(db_session, project, "КР.pdf")
    event = await _ready(db_session, project, revision, all_settings())
    (model,) = await _models(db_session, project)
    done = await _run_worker(
        db_session, fake_storage, all_settings(feature_flags=""), str(model.id)
    )
    assert done.status == JobStatus.CANCELLED
    await pipeline_auto.after_revision_ready(db_session, event, all_settings())
    assert await _models(db_session, project) == [done]


async def test_new_kr_can_share_global_capacity_even_for_limited_pilot(
    db_session: AsyncSession,
) -> None:
    project = await _project(db_session)
    settings = all_settings(
        pipeline_auto_kr_all=True, pipeline_auto=_pilot_json(project.id, limit=1)
    )
    for name in ("КЖ1.pdf", "КР2.pdf"):
        rev = await _volume(db_session, project, name)
        await _ready(db_session, project, rev, settings)
    models = await _models(db_session, project)
    assert len(models) == 2
    assert await pipeline_auto.volume_project(db_session, models[-1], rev, settings) == project
    blocked = settings.model_copy(
        update={"pipeline_auto_since": rev.created_at + timedelta(days=1)}
    )
    assert await pipeline_auto.volume_project(db_session, models[-1], rev, blocked) is None
