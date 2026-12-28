"""Отчёт «АР и КР» заданием: постановка, исполнение, хранение, отказ и устаревание (ADR-0074)."""

from __future__ import annotations

import asyncio
import gzip
import json
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.contracts.cad_constructions import CadSheetLevelsRead
from app.domain import JobStatus, JobType, Role, job_claim_rank
from app.errors import DomainError, ErrorCode
from app.models import (
    CadMonolithSheet,
    DocumentRevision,
    Job,
    Project,
    RevisionPageText,
    SheetPassport,
    Workspace,
)
from app.models.cad_project_levels import CadProjectLevels
from app.models.cad_site_pin import CadSitePin
from app.models.document import Document
from app.services import cad_building3d as b3d
from app.services import jobs as jobs_service
from app.services import (
    monolith_report,
    monolith_source,
    monolith_source_load,
    project_volumes,
)
from app.services import projects as projects_service
from app.services.consistency.page_texts import PAGE_TEXT_FORMAT
from app.storage.base import StorageUnavailableError
from app.worker import heartbeat, registry, runner
from tests.conftest import (
    DEV_USER_ID,
    DEV_WORKSPACE_ID,
    FakeObjectStorage,
    clean_settings,
    make_context,
)
from tests.monolith_source_fixtures import kr_page
from tests.test_cad_constructions_api import _parent, _ready_sheet, walls_settings
from tests.test_monolith_source_api import (
    LEVEL,
    _publish,
    _url,
    compute_report,
    job_status,
    run_report_job,
    walls_tools,
)

__all__ = ["walls_tools"]

FLAG_ON = clean_settings(feature_flags="cad.export=true")


async def _project(session: AsyncSession, name: str) -> Project:
    project = await projects_service.create_project(
        session, workspace_id=DEV_WORKSPACE_ID, name=name
    )
    await session.commit()
    return project


async def _jobs_count(session: AsyncSession) -> int:
    query = select(func.count()).select_from(Job)
    return int(
        (
            await session.execute(query.where(Job.job_type == JobType.CAD_MONOLITH_SOURCE))
        ).scalar_one()
    )


def test_job_belongs_to_the_main_worker_only() -> None:
    kind = JobType.CAD_MONOLITH_SOURCE
    assert kind.value in registry.supported_types() and kind not in CAD_HANDLERS
    assert job_claim_rank(kind) == job_claim_rank(JobType.PROJECT_VOLUMES)
    # Отчёт сам себя и объёмы не старит.
    assert kind not in monolith_report.SOURCE_JOB_TYPES
    assert kind not in project_volumes.VOLUME_JOB_TYPES


async def test_worker_calculates_and_the_api_only_reads(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сквозной путь: POST, настоящий цикл исполнителя своей сессией, файл, GET.

    Том КР опубликован, поэтому сверка доходит до места, где соединение отпускается, а статус
    читается из базы: отвязанное задание «успешно» только в памяти.
    """
    settings = walls_settings(walls_tools, tmp_path)
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(runner, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(heartbeat, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(runner, "get_object_storage", lambda: fake_storage)
    real, calls = monolith_source_load.read, 0

    async def counted(*args: Any) -> Any:
        nonlocal calls
        calls += 1
        return await real(*args)

    monkeypatch.setattr(monolith_source_load, "read", counted)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        url = _url(project_id)
        empty = (await api.get(url)).json()
        assert empty == {
            "matched": 0,
            "diverged": 0,
            "unknown": 0,
            "floors": [],
            "sheets": [],
            "notes": [],
            "computed_at": None,
            "stale": False,
            "job": None,
        }
        assert (await api.get(f"{url}/job")).json() is None
        assert await _jobs_count(db_session) == 0

        queued = await api.post(url)
        assert queued.status_code == 202, queued.text
        first = queued.json()["job"]
        assert first["status"] == "queued" and queued.json()["computed_at"] is None
        # Второй запрос получает то же задание.
        assert (await api.post(url)).json()["job"] == first
        assert await _jobs_count(db_session) == 1 and calls == 0
        await db_session.commit()

        # У чтений и постановок счёта нет - он только в исполнителе.
        kind = JobType.CAD_MONOLITH_SOURCE
        worker = runner.Worker(settings, {kind: registry.HANDLERS[kind]})
        assert await worker._claim_and_run() is True
        assert calls == 1
        job_id = uuid.UUID(first["job_id"])
        assert await job_status(db_session, job_id) == (JobStatus.SUCCEEDED, None)

        project = await db_session.get(Project, uuid.UUID(project_id))
        assert project is not None
        key = monolith_report.storage_key(project)
        stored = json.loads(b"".join([part async for part in fake_storage.iter_stream(key)]))
        assert stored["report"]["matched"] == 1 and "job" not in stored["report"]
        job = await db_session.get(Job, job_id, populate_existing=True)
        assert job is not None
        # В задании - только счёт этажей, сам отчёт в хранилище.
        assert set(job.payload) == {"project_id", "matched", "diverged", "unknown"}

        body = (await api.get(url)).json()
        assert (body["matched"], body["stale"], body["job"]) == (1, False, None)
        assert datetime.fromisoformat(body["computed_at"])
        assert (await api.get(url)).json() == body and calls == 1
        assert (await api.get(f"{url}/job")).json()["status"] == "succeeded"

        # Битый файл и чужая версия - как «ещё не сравнивали».
        for data in (b"{", json.dumps(stored | {"version": 0}).encode()):
            await fake_storage.put_bytes(key, data, content_type="application/json")
            assert (await api.get(url)).json()["computed_at"] is None


async def test_failure_keeps_the_previous_report(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сбой - уже после освобождения соединения, там, где задание могло бы отвязаться."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        previous = await compute_report(api, db_session, fake_storage, settings, project_id)
        errors: list[tuple[Exception, str, str]] = [
            (
                DomainError(ErrorCode.STORAGE_UNAVAILABLE),
                "STORAGE_UNAVAILABLE",
                "Хранилище файлов недоступно",
            ),
            # Текст неожиданного сбоя наружу не уходит.
            (
                RuntimeError("внутренняя подробность"),
                "CAD_MONOLITH_SOURCE_FAILED",
                "Сравнить монолит АР и КР не удалось",
            ),
        ]
        for error, code, message in errors:

            def broken(*_args: object, raised: Exception = error) -> NoReturn:
                raise raised

            with monkeypatch.context() as patch:
                patch.setattr(monolith_source, "resolve", broken)
                assert (await api.post(_url(project_id))).status_code == 202
                job = await run_report_job(db_session, fake_storage, settings)
            assert await job_status(db_session, job.id) == (JobStatus.FAILED, code)
            body = (await api.get(_url(project_id))).json()
            assert body["job"] == {
                "job_id": str(job.id),
                "status": "failed",
                "error_message": message,
            }
            assert body | {"job": None} == previous
        # Повтор удался - отказ больше не показывается.
        again = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert again["floors"] == previous["floors"]


async def _page_text(session: AsyncSession, storage: FakeObjectStorage, project_id: str) -> None:
    """Текст страниц ревизии АР: из него берётся дата листа."""
    revision_id = await session.scalar(
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == uuid.UUID(project_id))
        .limit(1)
    )
    key = f"consistency/page-text/{project_id}/v1.jsonl.gz"
    lines: list[dict[str, Any]] = [
        {"format": PAGE_TEXT_FORMAT, "parser": "test"},
        {"page_index": 0, "label": None, "text": "11.2026"},
        {"end": True, "pages": 1},
    ]
    data = gzip.compress("\n".join(map(json.dumps, lines)).encode())
    await storage.put_bytes(key, data, content_type="application/gzip")
    session.add(
        RevisionPageText(
            revision_id=revision_id,
            project_id=uuid.UUID(project_id),
            storage_key=key,
            format=PAGE_TEXT_FORMAT,
            parser_version="test",
            pages=1,
            empty_pages=0,
            size_bytes=len(data),
            sha256="a" * 64,
        )
    )
    await session.commit()


@pytest.mark.parametrize(
    "name", ["walls.json", "scale.json", "cad_checks.json", "monolith_pages.json", "v1.jsonl.gz"]
)
async def test_storage_outage_fails_the_job_and_keeps_the_report(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    """Разовый сбой чтения - отказ задания, а не отчёт без листа, осей, масок или дат."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        await _page_text(db_session, fake_storage, project_id)
        previous = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert previous["matched"] == 1
        # Этаж листа помнит процесс исполнителя: сбой виден только на непрочитанном листе.
        b3d.floor_cache.clear()
        real, refused = fake_storage.iter_stream, 0

        def unavailable(key: str, *, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
            nonlocal refused
            if key.endswith(name):
                refused += 1
                raise StorageUnavailableError("сеть")
            return real(key, chunk_size=chunk_size)

        assert (await api.post(_url(project_id))).status_code == 202
        with monkeypatch.context() as patch:
            patch.setattr(fake_storage, "iter_stream", unavailable)
            job = await run_report_job(db_session, fake_storage, settings)
        assert refused
        assert await job_status(db_session, job.id) == (JobStatus.FAILED, "STORAGE_UNAVAILABLE")
        body = (await api.get(_url(project_id))).json()
        assert body["job"]["error_message"] == "Хранилище файлов недоступно"
        assert body | {"job": None} == previous
        # Хранилище вернулось: сбой нигде не запомнен.
        again = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert (again["floors"], again["notes"]) == (previous["floors"], previous["notes"])


async def test_outage_on_a_kr_sheet_axes_is_not_hidden(
    fake_storage: FakeObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без осей листа КР место не доказать: сбой их чтения не должен стать «не сравнить»."""
    revision = uuid.uuid4()
    ref = b3d.SheetRef(
        job_id=uuid.uuid4(),
        revision_id=revision,
        document_id=uuid.uuid4(),
        page_index=0,
        view=1,
        label="КР",
        order=(0.0, 0.0, 0, 1),
        overrides=CadSheetLevelsRead(
            floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None
        ),
        walls_key="walls.json",
    )
    # Файла нет - осей просто нет; хранилище не отвечает - отказ.
    assert await monolith_source_load._kr_lines(fake_storage, [ref], {revision}) == {}

    async def unavailable(_key: str) -> NoReturn:
        raise StorageUnavailableError("сеть")

    monkeypatch.setattr(fake_storage, "stat", unavailable)
    with pytest.raises(StorageUnavailableError):
        await monolith_source_load._kr_lines(fake_storage, [ref], {revision})


@pytest.mark.parametrize(
    ("name", "data", "note"),
    [
        ("walls.json", b"{", "walls.json не читается"),
        ("walls.json", b"{}", "walls.json вне контракта"),
        ("scale.json", b"{", "масштаб или проверки вида не читаются"),
        ("monolith_pages.json", b"{", "контуры тома не читаются"),
    ],
)
async def test_broken_file_is_a_report_with_a_note(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    name: str,
    data: bytes,
    note: str,
) -> None:
    """Битый файл сам не починится: отчёт сохраняется и называет его; план АР при этом есть."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        keys = [key for key in fake_storage.objects if key.endswith(name)]
        assert keys
        fake_storage.objects.update(dict.fromkeys(keys, data))
        b3d.floor_cache.clear()
        report = await compute_report(api, db_session, fake_storage, settings, project_id)
    b3d.floor_cache.clear()
    assert report["matched"] == 0
    assert [text for text in report["notes"] if note in text], report["notes"]
    assert not [text for text in report["notes"] if "нет планов АР" in text]


async def test_ar_plan_without_constructions_is_not_a_missing_plan(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    """План АР прошёл «PDF → CAD», а конструкции ещё не посчитаны: план есть, сравнивать рано."""
    async with build_api(make_context(), settings=FLAG_ON) as api:
        project_id, *_ = await _parent(api, db_session, fake_storage)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        report = await compute_report(api, db_session, fake_storage, FLAG_ON, project_id)
    assert report["floors"] == []
    assert any("Конструкции планов АР не посчитаны" in note for note in report["notes"])
    assert not any("нет планов АР" in note for note in report["notes"])


async def test_cancelled_or_taken_job_writes_nothing(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Пока шёл счёт, задание отменили или отдали другому: ни отчёт, ни статус не затираются."""
    project = await _project(db_session, "Отмена на ходу")
    other = async_sessionmaker(db_engine, expire_on_commit=False)
    real = monolith_source_load.read
    changes: list[dict[str, Any]] = [
        {"status": JobStatus.CANCELLED, "finished_at": datetime.now(UTC)},
        {"worker_id": "другой", "attempt": 2},
    ]
    for change in changes:
        for fails in (False, True):

            async def interrupted(
                *args: Any, values: dict[str, Any] = change, broken: bool = fails
            ) -> Any:
                report = await real(*args)
                async with other() as session:
                    await session.execute(
                        update(Job)
                        .where(Job.job_type == JobType.CAD_MONOLITH_SOURCE)
                        .values(**values)
                    )
                    await session.commit()
                if broken:
                    raise RuntimeError("сбой")
                return report

            job = await monolith_report.schedule(db_session, project=project)
            await db_session.commit()
            with monkeypatch.context() as patch:
                patch.setattr(monolith_source_load, "read", interrupted)
                await run_report_job(db_session, fake_storage, FLAG_ON)
            expected = change.get("status", JobStatus.RUNNING)
            assert await job_status(db_session, job.id) == (expected, None)
            await db_session.refresh(project)
            assert await monolith_report.load(fake_storage, project) is None
            await db_session.execute(delete(Job))
            await db_session.commit()


async def test_changes_make_the_report_stale(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, ar_revision, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        kr_revision = await _publish(
            db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)), status="ready"
        )
        key = uuid.UUID(project_id)
        ar_id = uuid.UUID(ar_revision)

        async def changed(what: str) -> dict[str, Any]:
            """Устарело ровно от этой правки; новая сверка снимает отметку."""
            await db_session.commit()
            assert (await api.get(_url(project_id))).json()["stale"] is True, what
            return await compute_report(api, db_session, fake_storage, settings, project_id)

        async def finished(kind: JobType, **payload: Any) -> None:
            job = Job(job_type=kind, workspace_id=DEV_WORKSPACE_ID, project_id=key, payload=payload)
            db_session.add(job)
            await db_session.flush()
            await db_session.execute(
                update(Job)
                .where(Job.id == job.id)
                .values(status=JobStatus.SUCCEEDED, finished_at=func.now())
            )

        report = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert report["sheets"][0]["accepted"] is False

        # Приёмка листа КР человеком - настоящим маршрутом.
        sheet = f"/api/v1/projects/{project_id}/revisions/{kr_revision}/cad/monolith/sheets/3"
        seen = await db_session.scalar(select(CadMonolithSheet.updated_at))
        assert seen is not None
        await db_session.commit()
        accepted = await api.patch(
            sheet, json={"mask_status": "approved", "expected_updated_at": seen.isoformat()}
        )
        assert accepted.status_code == 200, accepted.text
        report = await changed("приёмка листа КР")
        assert report["sheets"][0]["accepted"] is True

        levels = f"/api/v1/projects/{project_id}/cad/{job_id}/views/0/1/levels"
        assert (await api.put(levels, json={"slab_thickness_mm": 250})).status_code == 200
        await changed("высоты листа АР")

        await db_session.execute(
            update(Job)
            .where(Job.job_type == JobType.CAD_WALLS, Job.project_id == key)
            .values(finished_at=func.now())
        )
        await changed("новые конструкции АР")
        for kind in (JobType.CAD_MONOLITH, JobType.CAD_PDF_CONVERT, JobType.LEGACY_IMPORT):
            await finished(kind)
            await changed(kind.value)
        await finished(JobType.CAD_AI_REVIEW, role="coordination")
        await changed("совмещение осей ИИ")

        db_session.add(
            SheetPassport(
                project_id=key,
                revision_id=ar_id,
                page_index=0,
                file_name="АР.pdf",
                evidence={},
                versions={},
            )
        )
        await changed("паспорт листа")
        db_session.add(
            RevisionPageText(
                revision_id=ar_id,
                project_id=key,
                storage_key="нет такого файла",
                format="test",
                parser_version="1",
                pages=1,
                empty_pages=1,
                size_bytes=1,
                sha256="a" * 64,
            )
        )
        await changed("текст страниц")
        db_session.add(
            CadProjectLevels(
                workspace_id=DEV_WORKSPACE_ID,
                project_id=key,
                slab_thickness_mm=200,
                slab_source_ref="Разрез",
            )
        )
        await changed("толщина плиты проекта")

        pin = CadSitePin(
            workspace_id=DEV_WORKSPACE_ID,
            project_id=key,
            source_revision_id=ar_id,
            source_page_index=0,
            source_view=1,
            target_revision_id=kr_revision,
            target_page_index=2,
            target_view=1,
            **{
                f"{side}_{axis}{end}_mm": float(end) * 1000
                for side in ("source", "target")
                for axis in "xy"
                for end in (1, 2)
            },
            rotation_deg=0,
            offset_x_mm=0,
            offset_y_mm=0,
            baseline_mm=1000,
            residual_mm=0,
            created_by=DEV_USER_ID,
        )
        db_session.add(pin)
        await changed("привязка здания")
        # Отзыв строку не удаляет и числа привязок не меняет.
        await db_session.execute(
            update(CadSitePin).values(revoked_at=func.now(), revoked_by=DEV_USER_ID)
        )
        await changed("отзыв привязки")

        # Удаление отметки времени не оставляет, а отчёт без листов КР - не ошибка задания.
        document = select(DocumentRevision.document_id).where(DocumentRevision.id == kr_revision)
        moment = (await api.get(_url(project_id))).json()["computed_at"]
        await db_session.execute(delete(Document).where(Document.id.in_(document)))
        await db_session.commit()
        db_session.expire_all()
        assert not await monolith_report.changed_after(
            db_session, key, datetime.fromisoformat(moment)
        )
        report = await changed("удаление документа")
        assert report["floors"] == [] and "сравнивать не с чем" in report["notes"][-1]


async def test_unrelated_changes_do_not_make_the_report_stale(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    """Сами сверка и объёмы, проверка листа ИИ, отказ задания и чужой проект отчёт не старят."""
    project = await _project(db_session, "Свой")
    neighbour = await _project(db_session, "Чужой")
    async with build_api(make_context(), settings=FLAG_ON) as api:
        await compute_report(api, db_session, fake_storage, FLAG_ON, str(project.id))
        rows = [
            (project, JobType.CAD_MONOLITH_SOURCE, JobStatus.SUCCEEDED, {}),
            (project, JobType.PROJECT_VOLUMES, JobStatus.SUCCEEDED, {}),
            (project, JobType.CAD_AI_REVIEW, JobStatus.SUCCEEDED, {"role": "reviewer"}),
            (project, JobType.CAD_WALLS, JobStatus.FAILED, {}),
            (neighbour, JobType.CAD_WALLS, JobStatus.SUCCEEDED, {}),
        ]
        for owner, kind, status, payload in rows:
            db_session.add(
                Job(
                    job_type=kind,
                    workspace_id=DEV_WORKSPACE_ID,
                    project_id=owner.id,
                    status=status,
                    finished_at=datetime.now(UTC),
                    payload=payload,
                )
            )
        db_session.add(Document(project_id=neighbour.id, display_name="КР", document_kind="pdf"))
        await db_session.commit()
        assert (await api.get(_url(str(project.id)))).json()["stale"] is False


async def test_floors_gone_is_a_report_with_a_reason(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    """Есть том КР, а планов АР нет: отчёт сохраняется и говорит почему."""
    project_id = str((await _project(db_session, "Только КР")).id)
    await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
    async with build_api(make_context(), settings=FLAG_ON) as api:
        report = await compute_report(api, db_session, fake_storage, FLAG_ON, project_id)
    assert report["floors"] == [] and len(report["sheets"]) == 1
    assert any("нет планов АР" in note for note in report["notes"])


async def test_job_without_a_project_fails_clearly(
    db_session: AsyncSession, fake_storage: FakeObjectStorage
) -> None:
    await jobs_service.enqueue(
        db_session, job_type=JobType.CAD_MONOLITH_SOURCE, workspace_id=DEV_WORKSPACE_ID
    )
    await db_session.commit()
    job = await run_report_job(db_session, fake_storage, FLAG_ON)
    assert await job_status(db_session, job.id) == (JobStatus.FAILED, "NOT_FOUND")
    assert job.error_message == "Проект удалён или не найден"


async def test_concurrent_requests_schedule_one_job(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    """Второй запрос ждёт блокировку проекта и получает задание первого, а не ставит своё."""
    project = await _project(db_session, "Гонка")
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    async with factory() as first, factory() as second:
        job = await monolith_report.schedule(first, project=project)
        # Объёмы - другое задание: сверка их не занимает.
        waiting = asyncio.create_task(monolith_report.schedule(second, project=project))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await first.commit()
        assert (await waiting).id == job.id
        volumes = await project_volumes.schedule(second, project=project)
        assert volumes.id != job.id
        await second.commit()
    assert await _jobs_count(db_session) == 1


async def test_rights_and_borders(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    """Права - как у чтения и у объёмов; чужое пространство не видит ничего, аноним - 401."""
    project = await _project(db_session, "Читатель")
    url, second_id = _url(str(project.id)), second_workspace.id
    calls = (("get", url), ("get", f"{url}/job"), ("post", url))
    viewer = make_context(Role.VIEWER, platform_admin=False)
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=FLAG_ON) as api:
        assert [(await api.request(*call)).status_code for call in calls] == [404] * 3
    assert await _jobs_count(db_session) == 0
    async with build_api(viewer, settings=FLAG_ON) as api:
        assert [(await api.request(*call)).status_code for call in calls] == [200, 200, 202]
    async with build_api() as api:
        assert [(await api.request(*call)).status_code for call in calls] == [401] * 3


async def test_sheet_deleted_from_the_volume_is_noticed(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project_id = str((await _project(db_session, "Удалённый лист")).id)
    pages = [kr_page(3, levels=(LEVEL,)), kr_page(4, levels=(90000,))]
    await _publish(db_session, fake_storage, project_id, *pages)
    async with build_api(make_context(), settings=FLAG_ON) as api:
        await compute_report(api, db_session, fake_storage, FLAG_ON, project_id)
        await db_session.execute(delete(CadMonolithSheet).where(CadMonolithSheet.page_index == 4))
        await db_session.commit()
        assert (await api.get(_url(project_id))).json()["stale"] is True


async def test_lease_is_prolonged_while_the_report_is_calculated(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сверка дольше аренды: пульс её продлевает, и сборщик задание не отбирает."""
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(runner, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(heartbeat, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(runner, "get_object_storage", lambda: fake_storage)
    real = monolith_source_load.read
    released: list[int] = []

    async def slow(*args: Any) -> Any:
        report = await real(*args)
        await asyncio.sleep(4.5)
        async with factory() as session:
            released.append(
                await jobs_service.release_expired(session, base_seconds=1, max_seconds=1)
            )
            await session.commit()
        return report

    monkeypatch.setattr(monolith_source_load, "read", slow)
    project = await _project(db_session, "Долгая сверка")
    job = await monolith_report.schedule(db_session, project=project)
    await db_session.commit()
    kind = JobType.CAD_MONOLITH_SOURCE
    # Пульс - раз в секунду, пауза в полтора срока аренды.
    settings = FLAG_ON.model_copy(update={"worker_lease_seconds": 3})
    assert await runner.Worker(settings, {kind: registry.HANDLERS[kind]})._claim_and_run() is True
    assert released == [0]
    assert await job_status(db_session, job.id) == (JobStatus.SUCCEEDED, None)
