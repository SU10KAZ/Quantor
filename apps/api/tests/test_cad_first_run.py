"""Экран «Считаем листы»: GET /projects/{id}/cad/first-run."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.domain import GeometryStatus, JobStatus, JobType
from app.errors import ErrorCode
from app.models import DocumentRevision, Project, Workspace
from tests.conftest import FakeObjectStorage, make_context
from tests.doc_questions_support import add_pdf, make_project
from tests.test_cad_floor_states import passport
from tests.test_cad_queue import add_job, queue_settings
from tests.test_cad_summary import add_sheets, child_job, convert_job, summary_url
from tests.test_performance import count_queries
from tests.test_pipeline_auto_all import all_settings


def url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/first-run"


async def _volume(
    session: AsyncSession,
    storage: FakeObjectStorage,
    project_id: str,
    name: str,
    *,
    plans: int,
    others: int = 1,
) -> DocumentRevision:
    revision = await add_pdf(session, storage, project_id, name)
    revision.geometry_status = GeometryStatus.READY
    add_sheets(session, revision.id, [str(page + 1) for page in range(plans + others)])
    for page in range(plans + others):
        kind = "floor_plan" if page < plans else "section"
        session.add(passport(revision.id, project_id, page, sheet_kind=kind))
    await session.commit()
    return revision


def _built(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: str,
    revision_id: uuid.UUID,
    page: int,
) -> None:
    """Контуры листа построены и ждут человека."""
    parent = convert_job(
        session,
        workspace_id=workspace_id,
        project_id=uuid.UUID(project_id),
        revision_id=revision_id,
        pages=[page],
        status=JobStatus.SUCCEEDED,
    )
    parent.id = uuid.uuid4()
    row = parent.payload["cad_result"]["pages"][0]["views"][0]
    row["scale_status"] = "passed"
    for kind in (JobType.CAD_WALLS, JobType.CAD_ZONES):
        child_job(
            session, parent=parent, job_type=kind, page_index=page, status=JobStatus.SUCCEEDED
        )


async def test_first_run_access(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    stranger = Project(workspace_id=second_workspace.id, name="Чужой")
    db_session.add(stranger)
    await db_session.commit()
    async with build_api(make_context(), settings=queue_settings(flag=False)) as api:
        response = await api.get(url(str(stranger.id)))
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
    async with build_api(make_context(), settings=queue_settings()) as api:
        assert (await api.get(url(str(stranger.id)))).status_code == 404
        empty = (await api.get(url(await make_project(api)))).json()
        assert (empty["step"], empty["documents"], empty["auto_start"]) == ("files", [], False)


async def test_first_run_follows_the_documents(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        ar1 = await _volume(db_session, fake_storage, project_id, "АР1.pdf", plans=2, others=3)
        ar2 = await _volume(db_session, fake_storage, project_id, "АР2 кровля.pdf", plans=1)
        ar3 = await _volume(db_session, fake_storage, project_id, "АР3.pdf", plans=3)
        await _volume(db_session, fake_storage, project_id, "КР2.pdf", plans=1)
        await _volume(db_session, fake_storage, project_id, "КР3.pdf", plans=0)
        await _volume(db_session, fake_storage, project_id, "ПБ.pdf", plans=4)
        for page in (0, 1):
            _built(db_session, workspace_id, project_id, ar1.id, page)
        _built(db_session, workspace_id, project_id, ar3.id, 0)
        convert_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            revision_id=ar3.id,
            pages=[1],
            status=JobStatus.QUEUED,
        )
        add_job(
            db_session,
            workspace_id=workspace_id,
            project_id=pid,
            status=JobStatus.FAILED,
            payload={"revision_id": str(ar2.id), "params": {"pages": [0]}},
            attempt=1,
            error_code=ErrorCode.CAD_AUTO_SCALE_UNCONFIRMED.value,
        )
        await db_session.commit()

        body = (await api.get(url(project_id))).json()
        rows = {row["name"]: row for row in body["documents"]}
        assert {name: (row["state"], row["state_label"]) for name, row in rows.items()} == {
            "АР1.pdf": ("review", "Проверить 2"),
            "АР2 кровля.pdf": ("needs_scale", "Нужен масштаб"),
            "АР3.pdf": ("running", "Считается, 1 из 3"),
            "КР2.pdf": ("idle", "Не посчитан"),
            "КР3.pdf": ("no_plans", "Планов нет"),
            "ПБ.pdf": ("excluded", "Не участвует в расчёте"),
        }
        assert rows["АР2 кровля.pdf"]["scale_sheet"]["page_index"] == 0
        assert rows["АР1.pdf"]["scale_sheet"] is None
        # ПБ в общие числа не входит; «построено» - контуры готовы, а не приняты человеком.
        assert (body["documents_total"], body["documents_ready"]) == (5, 5)
        assert (body["pages_total"], body["plans_total"], body["plans_built"]) == (14, 7, 3)
        assert (body["plans_done"], body["plans_scale_needed"], body["step"]) == (0, 1, "contours")
        # Листы те же, что в сводке проекта.
        summary = (await api.get(summary_url(project_id))).json()
        assert body["plans_total"] == summary["sheets_total"]
        assert body["plans_review"] == summary["sheets_review"]


async def test_first_run_while_files_are_read_and_plans_are_searched(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        reading = await add_pdf(db_session, fake_storage, project_id, "АР1.pdf")
        reading.geometry_status = GeometryStatus.PENDING
        broken = await add_pdf(db_session, fake_storage, project_id, "АР2.pdf")
        broken.geometry_status = GeometryStatus.FAILED
        unread = await add_pdf(db_session, fake_storage, project_id, "АР3.pdf")
        unread.geometry_status = GeometryStatus.READY
        add_sheets(db_session, unread.id, ["1"])
        await db_session.commit()

        async def states() -> tuple[str, list[str]]:
            body: dict[str, Any] = (await api.get(url(project_id))).json()
            return body["step"], [row["state"] for row in body["documents"]]

        assert await states() == ("files", ["reading", "file_failed", "plans_unknown"])
        reading.geometry_status = GeometryStatus.READY
        add_job(
            db_session,
            workspace_id=workspace_id,
            project_id=uuid.UUID(project_id),
            status=JobStatus.QUEUED,
            job_type=JobType.SHEET_PASSPORT_EXTRACT,
        )
        await db_session.commit()
        assert await states() == ("plans", ["finding_plans", "file_failed", "finding_plans"])


async def test_first_run_names_sheets_left_by_the_limit(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], fake_storage: FakeObjectStorage
) -> None:
    settings = all_settings(pipeline_auto_since=datetime.now(UTC) - timedelta(minutes=5))
    async with build_api(make_context(), settings=settings) as api:
        project_id = await make_project(api)
        await _volume(db_session, fake_storage, project_id, "АР1.pdf", plans=2)
        await _volume(db_session, fake_storage, project_id, "КР1.pdf", plans=2)
        body = (await api.get(url(project_id))).json()
        assert body["auto_start"] is True
        assert [row["plans_over_limit"] for row in body["documents"]] == [2, 0]


async def test_first_run_query_count_is_constant(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        small, large = await make_project(api), await make_project(api)
        for project_id, volumes in ((small, 1), (large, 6)):
            for number in range(volumes):
                revision = await _volume(
                    db_session, fake_storage, project_id, f"АР{number + 1}.pdf", plans=volumes
                )
                for page in range(volumes):
                    _built(db_session, workspace_id, project_id, revision.id, page)
        await db_session.commit()

        async def measure(project_id: str) -> int:
            await api.get(url(project_id))  # прогрев кэша флагов
            with count_queries(db_engine) as statements:
                assert (await api.get(url(project_id))).status_code == 200
            return len(statements)

        one, many = await measure(small), await measure(large)
        assert one == many, (one, many)
        assert many <= 26
