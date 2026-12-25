"""«Объёмы» на главной проекта (ADR-0067): свод по видам, хранение итога и устаревание."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.contracts.cad_vor import CadVorItemRead, CadVorLinkRead
from app.contracts.project_volumes import VolumeKind
from app.contracts.vor_fill import VorObjectRead
from app.core.config import Settings
from app.domain import JobStatus, JobType, Role
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import jobs as jobs_service
from app.services import project_volumes, vor_fill
from app.services import projects as projects_service
from app.worker import heartbeat, registry, runner
from app.worker import project_volumes as volumes_worker
from tests.conftest import DEV_WORKSPACE_ID, FakeObjectStorage, make_context
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_vor_api import _upload, vor_settings, walls_tools  # noqa: F401
from tests.test_cad_vor_import import workbook_bytes

REVISION = uuid.uuid4()
SOURCE = vor_fill.SheetSource("План 1 · лист 1", uuid.uuid4(), 0, 1, revision_id=REVISION)
VOR_ROW = "Кладка стен заказчика из газобетона"


def _object(key: str, kind: str, incomplete: bool = False, **quantities: float) -> VorObjectRead:
    return VorObjectRead.model_validate(
        {
            "group_key": key,
            "kind": kind,
            "title": key,
            "quantities": [{"unit": unit, "value": value} for unit, value in quantities.items()],
            "incomplete": incomplete,
            "sources": [SOURCE.read()],
        }
    )


def test_groups_sum_only_equal_quantities_and_never_show_zero() -> None:
    read = project_volumes.build_volumes(
        computed_at=datetime.now(UTC),
        objects=[
            _object("monolith_wall|200|", "construction", m3=2.0, m2=10.0, m=5.0),
            _object("floor_slab|200|", "construction", m3=3.0, m2=15.0, m=0.0),
            _object("masonry|200|", "construction", m3=1.0, m2=5.0, m=2.5),
            _object("masonry|100|", "construction", incomplete=True),
            _object("finish|walls|0123456789", "finish", m2=40.0),
        ],
        sheets=[],
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
    )
    groups = {group.kind: group for group in read.groups}
    assert [group.kind for group in read.groups] == list(project_volumes.KIND_TITLES)

    def totals(kind: VolumeKind) -> dict[str, float]:
        return {q.unit: q.value for q in groups[kind].quantities}

    assert totals("concrete") == {"m3": 5.0}
    assert totals("masonry") == {"m3": 1.0, "m2": 5.0, "m": 2.5}
    assert groups["masonry"].incomplete and groups["masonry"].incomplete_reason
    assert totals("finish") == {} and groups["finish"].unavailable is None
    slab = next(o for o in groups["concrete"].objects if o.group_key == "floor_slab|200|")
    assert {q.unit for q in slab.quantities} == {"m3", "m2"}
    assert groups["door"].unavailable and groups["door"].quantities == []
    assert groups["roof"].unavailable == "участков кровли на листах нет"
    assert read.sheets_counted == 1


def test_position_sources_keep_revision_and_have_no_repeats() -> None:
    item = CadVorItemRead.model_validate(
        {
            "id": uuid.uuid4(),
            "document_id": uuid.uuid4(),
            "sheet": "Расчет",
            "row_no": 3,
            "code": None,
            "name": "Кладка",
            "unit": "м2",
            "quantity": 5.0,
            "section": None,
            "kind_hint": None,
            "thickness_hint_mm": None,
        }
    )
    objects = {key: _object(key, "construction", m2=1.0) for key in ("a", "b")}
    links = [
        CadVorLinkRead(id=uuid.uuid4(), group_key=key, item=item, created_at=datetime.now(UTC))
        for key in objects
    ]
    (row,) = vor_fill.compare(links, objects)
    assert [(s.revision_id, s.label) for s in row.sources] == [(REVISION, SOURCE.label)]


async def _run_volumes_job(
    session: AsyncSession, storage: FakeObjectStorage, settings: Settings
) -> Job:
    """Один цикл основного исполнителя: захват своего типа, затем обработчик из реестра."""
    job = await jobs_service.claim(
        session,
        worker_id="volumes-test",
        job_types=[JobType.PROJECT_VOLUMES.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None
    handler = registry.handler_for(job.job_type)
    assert handler is not None
    job = await handler(session, job, storage, settings)
    await session.commit()
    return job


async def _jobs_count(session: AsyncSession) -> int:
    query = select(func.count()).select_from(Job).where(Job.job_type == JobType.PROJECT_VOLUMES)
    return int((await session.execute(query)).scalar_one())


def test_volumes_job_belongs_to_main_worker_only() -> None:
    assert JobType.PROJECT_VOLUMES.value in registry.supported_types()
    assert JobType.PROJECT_VOLUMES not in CAD_HANDLERS
    assert JobType.PROJECT_VOLUMES not in project_volumes.VOLUME_JOB_TYPES


async def test_volumes_are_stored_and_become_stale(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, walls_id = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        url = f"/api/v1/projects/{project_id}/volumes"
        empty = (await api.get(url)).json()
        assert empty["computed_at"] is None and empty["groups"] == [] and empty["stale"] is False
        assert empty["job"] is None

        vor = workbook_bytes(
            {
                "Расчет": [
                    ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
                    [1, VOR_ROW, "м2", 7],
                ]
            }
        )
        assert (await _upload(api, project_id, data=vor)).status_code in (200, 201)

        await db_session.commit()
        queued = await api.post(url)
        assert queued.status_code == 202, queued.text
        first = queued.json()["job"]
        assert first["status"] == "queued" and first["error_message"] is None
        assert queued.json()["computed_at"] is None
        # Активное задание одно: второй запрос его возвращает.
        again = await api.post(url)
        assert again.status_code == 202 and again.json()["job"] == first
        assert await _jobs_count(db_session) == 1

        await db_session.commit()
        job = await _run_volumes_job(db_session, fake_storage, settings)
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
        assert str(job.id) == first["job_id"] and job.workspace_id == DEV_WORKSPACE_ID
        assert job.payload["sheets_counted"] == 1

        computed = await api.get(url)
        body = computed.json()
        assert body["job"] is None
        assert body["computed_at"] and body["stale"] is False and body["sheets_counted"] == 1
        masonry = next(g for g in body["groups"] if g["kind"] == "masonry")
        assert masonry["objects"] and masonry["quantities"]
        assert masonry["objects"][0]["sources"][0]["revision_id"] == revision_id
        assert VOR_ROW not in computed.text and "customer" not in computed.text
        assert (await api.get(url)).json() == body

        # Решение человека после расчёта.
        await db_session.commit()
        base = f"/api/v1/projects/{project_id}/cad/{job_id}/views/0/1"
        put = await api.put(f"{base}/levels", json={"floor_height_mm": 3300})
        assert put.status_code == 200, put.text
        assert (await api.get(url)).json()["stale"] is True

        # После завершения ставится новое задание; прежний итог во время расчёта отдаётся.
        await db_session.commit()
        pending = (await api.post(url)).json()
        assert pending["job"]["job_id"] != first["job_id"]
        assert pending["computed_at"] == body["computed_at"] and pending["stale"] is True
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        assert (await api.get(url)).json()["stale"] is False

        # Успешно завершившееся задание CAD после расчёта.
        await db_session.commit()
        await db_session.execute(
            update(Job).where(Job.id == uuid.UUID(walls_id)).values(finished_at=func.now())
        )
        await db_session.commit()
        assert (await api.get(url)).json()["stale"] is True

        # Битый и чужой версии JSON - как «ещё не считали».
        project = await db_session.get(Project, uuid.UUID(project_id))
        assert project is not None
        key = project_volumes.storage_key(project)
        for data in (b"{", json.dumps({"version": 0, "volumes": body}).encode()):
            await fake_storage.put_bytes(key, data, content_type="application/json")
            assert (await api.get(url)).json()["computed_at"] is None

        # Сохранённый итог прежней формы (без `job`) читается; новый пишется такой же формы.
        old = {name: value for name, value in body.items() if name != "job"}
        data = json.dumps({"version": 1, "volumes": old}).encode()
        await fake_storage.put_bytes(key, data, content_type="application/json")
        read = (await api.get(url)).json()
        assert read["groups"] == body["groups"] and read["job"] is None
        await db_session.commit()
        await api.post(url)
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        stored = b"".join([chunk async for chunk in fake_storage.iter_stream(key)])
        assert "job" not in json.loads(stored)["volumes"]

    async with build_api(make_context(workspace_id=uuid.uuid4()), settings=settings) as api:
        assert (await api.get(url)).status_code == 404
        assert (await api.post(url)).status_code == 404


async def test_failed_volumes_job_keeps_previous_result(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = vor_settings()
    async with build_api(make_context(), settings=settings) as api:
        created = await api.post("/api/v1/projects", json={"name": "Объёмы"})
        url = f"/api/v1/projects/{created.json()['id']}/volumes"
        await db_session.commit()
        assert (await api.post(url)).status_code == 202
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        previous = (await api.get(url)).json()
        assert previous["computed_at"] and previous["job"] is None

        errors: list[tuple[Exception, str, str]] = [
            (
                DomainError(ErrorCode.STORAGE_UNAVAILABLE),
                "STORAGE_UNAVAILABLE",
                "Хранилище файлов недоступно",
            ),
            # Текст неожиданного сбоя наружу не уходит.
            (
                RuntimeError("внутренняя подробность"),
                "PROJECT_VOLUMES_FAILED",
                "Посчитать объёмы проекта не удалось",
            ),
        ]
        for error, code, message in errors:

            async def broken(*_args: object, raised: Exception = error) -> NoReturn:
                raise raised

            monkeypatch.setattr(volumes_worker, "build_project_objects", broken)
            await db_session.commit()
            assert (await api.post(url)).status_code == 202
            await db_session.commit()
            job = await _run_volumes_job(db_session, fake_storage, settings)
            assert job.status is JobStatus.FAILED
            assert (job.error_code, job.error_message) == (code, message)
            body = (await api.get(url)).json()
            assert body["job"] == {
                "job_id": str(job.id),
                "status": "failed",
                "error_message": message,
            }
            assert body["computed_at"] == previous["computed_at"]
            assert body["groups"] == previous["groups"]

        # Отмена показывается так же, отказ старше сохранённого итога - уже нет.
        await db_session.commit()
        queued = (await api.post(url)).json()["job"]
        cancelled = await db_session.get(Job, uuid.UUID(queued["job_id"]))
        assert cancelled is not None
        await jobs_service.cancel(db_session, job=cancelled)
        await db_session.commit()
        assert (await api.get(url)).json()["job"]["status"] == "cancelled"
        before = datetime.fromisoformat(previous["computed_at"]) - timedelta(hours=1)
        await db_session.execute(
            update(Job).where(Job.job_type == JobType.PROJECT_VOLUMES).values(created_at=before)
        )
        await db_session.commit()
        assert (await api.get(url)).json()["job"] is None


async def test_volumes_job_without_project_fails_clearly(
    db_session: AsyncSession, fake_storage: FakeObjectStorage
) -> None:
    await jobs_service.enqueue(
        db_session, job_type=JobType.PROJECT_VOLUMES, workspace_id=DEV_WORKSPACE_ID
    )
    await db_session.commit()
    job = await _run_volumes_job(db_session, fake_storage, vor_settings())
    assert job.status is JobStatus.FAILED
    assert job.error_message == "Проект удалён или не найден"


async def test_main_worker_runs_volumes_job(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Настоящий цикл `worker/runner.py`: захват, обработчик своей сессией, сохранённый итог."""
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(runner, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(heartbeat, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(runner, "get_object_storage", lambda: fake_storage)
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Объёмы исполнителя"
    )
    job = await project_volumes.schedule(db_session, project=project)
    await db_session.commit()

    assert await runner.Worker(vor_settings())._claim_and_run() is True

    await db_session.refresh(job)
    assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
    volumes = await project_volumes.load(fake_storage, project)
    assert volumes is not None and volumes.computed_at is not None


async def test_concurrent_requests_schedule_one_job(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    """Второй запрос ждёт блокировку проекта и получает задание первого, а не ставит своё."""
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Гонка"
    )
    await db_session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    async with factory() as first, factory() as second:
        job = await project_volumes.schedule(first, project=project)
        waiting = asyncio.create_task(project_volumes.schedule(second, project=project))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await first.commit()
        assert (await waiting).id == job.id
        await second.commit()
    assert await _jobs_count(db_session) == 1


async def test_viewer_may_schedule_volumes(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    """Права прежние: расчёт ставит и читатель - как раньше считал."""
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Читатель"
    )
    await db_session.commit()
    url = f"/api/v1/projects/{project.id}/volumes"
    async with build_api(make_context(role=Role.VIEWER), settings=vor_settings()) as api:
        response = await api.post(url)
        assert response.status_code == 202, response.text
        assert response.json()["job"]["status"] == "queued"
        assert (await api.get(url)).status_code == 200
    async with build_api() as api:
        assert (await api.post(url)).status_code == 401


async def test_job_state_is_read_by_viewer_without_storage(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Читатель без права на задания видит весь ход расчёта; сохранённый итог не читается."""

    def forbidden(*_args: object, **_kwargs: object) -> NoReturn:
        raise AssertionError("состояние задания читать хранилище не должно")

    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Ход расчёта"
    )
    await db_session.commit()
    url = f"/api/v1/projects/{project.id}/volumes/job"
    viewer = make_context(role=Role.VIEWER)
    async with build_api(viewer, settings=vor_settings()) as api:

        async def state() -> dict[str, str | None] | None:
            with monkeypatch.context() as patch:
                patch.setattr(fake_storage, "iter_stream", forbidden)
                response = await api.get(url)
            assert response.status_code == 200, response.text
            body: dict[str, str | None] | None = response.json()
            return body

        assert await state() is None
        job = await project_volumes.schedule(db_session, project=project)
        await db_session.commit()
        expected = {"job_id": str(job.id), "status": "queued", "error_message": None}
        assert await state() == expected
        await jobs_service.start(db_session, job=job)
        await db_session.commit()
        assert await state() == {**expected, "status": "running"}
        await jobs_service.succeed(db_session, job=job)
        await db_session.commit()
        assert await state() == {**expected, "status": "succeeded"}

        failed = await project_volumes.schedule(db_session, project=project)
        await jobs_service.fail(
            db_session, job=failed, error_code="PROJECT_VOLUMES_FAILED", error_message="сбой"
        )
        await db_session.commit()
        assert await state() == {
            "job_id": str(failed.id),
            "status": "failed",
            "error_message": "сбой",
        }

    async with build_api(make_context(workspace_id=uuid.uuid4()), settings=vor_settings()) as api:
        assert (await api.get(url)).status_code == 404
    async with build_api() as api:
        assert (await api.get(url)).status_code == 401


async def test_volume_routes_are_closed_without_flag(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    url = f"/api/v1/projects/{uuid.uuid4()}/volumes"
    async with build_api(make_context(), settings=vor_settings(flag=False)) as api:
        for method, path in (("get", url), ("post", url), ("get", f"{url}/job")):
            response = await api.request(method, path)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
