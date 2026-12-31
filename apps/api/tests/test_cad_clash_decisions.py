"""Явные решения по коллизиям и привязка замечания к показанному виду АР (ADR-0080)."""

from __future__ import annotations

import asyncio
import json
import uuid
from array import array
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from alembic.script import ScriptDirectory
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.auth.dev import DEV_USER_ID
from app.contracts.cad_clashes import Box, ClashReportRead, ClashStatus, ClashType
from app.domain import DocumentKind, JobStatus, JobType, Role
from app.models import (
    CadClashDecision,
    CadRemark,
    CadRemarkEvent,
    CadRemarkThread,
    Document,
    DocumentRevision,
    Job,
    Project,
    Workspace,
)
from app.services import cad_clash_decisions, cad_clash_report, cad_remark_threads
from app.services.model_sheets import normalize_label
from app.services.monolith_compare import Concrete
from app.services.monolith_pairs import KrView
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_clash_detect import _items, _run, _views
from tests.test_cad_clash_reports import _clash, _report

_BOX: Box = (10, 20, 110, 120)
_DXF = "c" * 64
_FLAGS = "cad.export=true,cad.clashes=true"


def test_decisions_revision_follows_guide_progress() -> None:
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    revision = scripts.get_revision("0071_cad_clash_decisions")
    assert revision is not None
    assert revision.down_revision == "0070_cad_guide_progress"
    assert scripts.get_revision(revision.down_revision) is not None


def test_same_axis_on_two_kr_views_has_two_fingerprints() -> None:
    # Разные половины этажа на двух листах. Одна и та же ось смещена на 100 мм на обоих.
    (source,) = _views()
    assert source.flagged
    axes = dict(source.flagged)
    label = normalize_label("3.4")
    line, confirmed = axes[label]
    axes[label] = replace(line, d=line.d + 100), confirmed
    walls = tuple(c for c in source.concrete if c.element_class == "wall")
    slab = next(c for c in source.concrete if c.element_class == "slab")

    def half(page: int, x: float, u: float, parts: tuple[Concrete, ...]) -> KrView:
        ring = array("d", (x, 505, u, 505, u, 335, x, 335, x, 505))
        plate = replace(slab, polygons=((ring,),))
        return replace(
            source,
            key=f"{source.revision_id}:{page}",
            page=page,
            flagged=axes,
            concrete=(*parts, plate),
        )

    left = half(70, 495, 620, (walls[0], walls[2], walls[4]))
    right = half(71, 620, 745, (walls[1], walls[3], *walls[5:]))
    first, second = _items(_run(views=[right, left]), ClashType.AXIS_OFFSET)
    assert first.axes_label == second.axes_label == "3.4"
    assert (first.cx_mm, first.cy_mm) == (second.cx_mm, second.cy_mm)
    assert {first.kr_sheet_ref, second.kr_sheet_ref} == {left.key, right.key}
    assert first.clash_fingerprint != second.clash_fingerprint


@pytest.fixture
async def reviewer(build_api: Callable[..., AsyncClient]) -> AsyncIterator[AsyncClient]:
    settings = clean_settings(feature_flags=_FLAGS)
    async with build_api(make_context(Role.REVIEWER), settings=settings) as api:
        yield api


@pytest.fixture
async def report(
    db_session: AsyncSession, workspace_id: uuid.UUID, fake_storage: FakeObjectStorage
) -> ClashReportRead:
    project = Project(workspace_id=workspace_id, name="Сверка")
    document = Document(project=project, display_name="АР", document_kind=DocumentKind.PDF)
    revision = DocumentRevision(
        document=document,
        source_filename="plan.pdf",
        source_mime="application/pdf",
        source_size=100,
        source_sha256="a" * 64,
        storage_key="test/plan.pdf",
    )
    db_session.add(revision)
    await db_session.flush()
    job = Job(
        project_id=project.id,
        workspace_id=workspace_id,
        job_type=JobType.CAD_PDF_CONVERT,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={
            "revision_id": str(revision.id),
            "params": {"pages": [2]},
            "cad_result": {
                "attempt": 1,
                "pages": [{"index": 2, "views": [{"view": 4}]}],
                "artifacts": [{"name": "views/p003_v04/plan_candidates.dxf", "sha256": _DXF}],
            },
        },
    )
    db_session.add(job)
    await db_session.commit()
    clash = _clash(
        ar_sheet_ref=f"{revision.id}:3:4",
        ar_bbox_pt=_BOX,
        global_id_ar="0" + "A" * 21,
        global_id_kr="1" + "B" * 21,
    )
    result = _report(clash, computed_at=await cad_clash_report.current_moment(db_session))
    result.project_id = project.id
    result.inputs.ar_revision_ids = [revision.id]
    result.inputs.input_counts = await cad_clash_report.input_counts(db_session, project.id)
    await cad_clash_report.save(fake_storage, project, result)
    return result


def _url(report: ClashReportRead, action: str = "") -> str:
    path = f"/api/v1/projects/{report.project_id}/cad/clashes"
    return f"{path}/{report.clashes[0].clash_fingerprint}/{action}" if action else path


async def _assert_no_writes(session: AsyncSession) -> None:
    assert await session.scalar(select(CadRemark.id)) is None
    assert await session.scalar(select(CadRemarkThread.id)) is None
    assert await session.scalar(select(CadClashDecision.id)) is None


async def test_read_keeps_auto_clash_out_of_remarks(
    reviewer: AsyncClient, report: ClashReportRead, db_session: AsyncSession
) -> None:
    response = await reviewer.get(_url(report))
    assert response.status_code == 200
    assert response.json()["clashes"][0]["decision_state"] == "draft"
    await _assert_no_writes(db_session)


@pytest.mark.parametrize("box", [None, (1, 2, 1, 5), (1, 5, 3, 2), (-1, 2, 4, 6)])
async def test_promote_needs_valid_box(
    reviewer: AsyncClient,
    report: ClashReportRead,
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    box: Box | None,
) -> None:
    project = await db_session.get(Project, report.project_id)
    assert project is not None
    report.clashes[0].ar_bbox_pt = box
    await cad_clash_report.save(fake_storage, project, report)
    response = await reviewer.post(_url(report, "promote"))
    assert response.status_code == 422
    assert "рамк" in response.text
    await _assert_no_writes(db_session)


@pytest.mark.parametrize("status", [ClashStatus.HOLD, ClashStatus.SKIPPED_NO_INPUT])
async def test_promote_needs_confirmed_status(
    reviewer: AsyncClient,
    report: ClashReportRead,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    status: ClashStatus,
) -> None:
    # Контракт файла уже запрещает такие строки. Проверяем и независимый отказ сервиса.
    report.clashes[0] = report.clashes[0].model_copy(update={"status": status})
    monkeypatch.setattr(cad_clash_report, "view", AsyncMock(return_value=report))
    response = await reviewer.post(_url(report, "promote"))
    assert response.status_code == 422
    await _assert_no_writes(db_session)


async def test_promote_once_with_thread_and_dxf(
    reviewer: AsyncClient, report: ClashReportRead, db_session: AsyncSession
) -> None:
    url = _url(report, "promote")
    response = await reviewer.post(url)
    assert response.status_code == 200, response.text
    decision = response.json()
    assert decision["state"] == "promoted"
    assert decision["decided_by"] == str(DEV_USER_ID)
    assert decision["decided_at"]
    assert decision["remark_revision_id"] == str(report.inputs.ar_revision_ids[0])
    assert (await reviewer.post(url)).json() == decision
    assert (await reviewer.get(_url(report))).json()["clashes"][0]["decision_state"] == "promoted"

    row = (await db_session.scalars(select(CadRemark))).one()
    assert row.remark_key == decision["remark_key"]
    assert row.comment.startswith("[CL-0001] ")
    assert row.status == "open" and row.type == "monolith"
    assert (row.page_index, row.view, row.attempt, row.dxf_sha256) == (2, 4, 1, _DXF)
    assert (row.bbox_x0, row.bbox_y0, row.bbox_x1, row.bbox_y1) == _BOX
    thread = (await db_session.scalars(select(CadRemarkThread))).one()
    assert (thread.revision_id, thread.remark_key) == (row.revision_id, row.remark_key)
    event = (await db_session.scalars(select(CadRemarkEvent))).one()
    assert event.thread_id == thread.id and event.kind == "comment"
    assert event.author_id == DEV_USER_ID and event.text
    assert json.loads(event.text) == report.clashes[0].model_dump(
        include={"clash_fingerprint", "kr_sheet_ref", "global_id_ar", "global_id_kr"}
    )


async def test_thread_failure_rolls_back_remark_and_decision(
    report: ClashReportRead, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = AsyncMock(side_effect=RuntimeError("Ошибка записи в нить"))
    monkeypatch.setattr(cad_remark_threads, "apply_action", failure)
    with pytest.raises(RuntimeError, match="Ошибка записи в нить"):
        await cad_clash_decisions.promote_clash(
            db_session, project_id=report.project_id, clash=report.clashes[0], user_id=DEV_USER_ID
        )
    await _assert_no_writes(db_session)


async def test_concurrent_promotions_share_one_remark(
    report: ClashReportRead, db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)

    async def promote() -> uuid.UUID:
        async with factory.begin() as session:
            decision = await cad_clash_decisions.promote_clash(
                session,
                project_id=report.project_id,
                clash=report.clashes[0],
                user_id=DEV_USER_ID,
            )
            return decision.id

    first, second = await asyncio.gather(promote(), promote())
    assert first == second
    assert len((await db_session.scalars(select(CadRemark.id))).all()) == 1
    assert len((await db_session.scalars(select(CadRemarkEvent.id))).all()) == 1


async def test_dismiss_updates_reason_and_etag_without_remarks(
    reviewer: AsyncClient, report: ClashReportRead, db_session: AsyncSession
) -> None:
    original = await reviewer.get(_url(report))
    url = _url(report, "dismiss")
    for reason in ("   ", "а" * 4001, "а\x00б"):
        assert (await reviewer.post(url, json={"reason": reason})).status_code == 422
    await _assert_no_writes(db_session)
    response = await reviewer.post(url, json={"reason": "  Проверено  "})
    assert response.status_code == 200
    assert response.json()["state"] == "dismissed"
    assert response.json()["dismiss_reason"] == "Проверено"
    assert response.json()["remark_key"] is None
    headers = {"If-None-Match": original.headers["etag"]}
    updated = await reviewer.get(_url(report), headers=headers)
    assert updated.status_code == 200
    assert updated.headers["etag"] != original.headers["etag"]
    assert updated.json()["clashes"][0]["decision_state"] == "dismissed"
    again = await reviewer.post(url, json={"reason": "Уточнение"})
    assert again.json()["id"] == response.json()["id"]
    decision = (await db_session.scalars(select(CadClashDecision))).one()
    assert decision.dismiss_reason == "Уточнение"
    assert await db_session.scalar(select(CadRemark.id)) is None
    promoted = await reviewer.post(_url(report, "promote"))
    assert promoted.json()["state"] == "promoted"
    assert promoted.json()["dismiss_reason"] is None


@pytest.mark.parametrize("action", ["promote", "dismiss"])
async def test_decision_access_and_report_membership(
    action: str,
    report: ClashReportRead,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
    db_session: AsyncSession,
) -> None:
    url = _url(report, action)
    body = {"reason": "Проверено"} if action == "dismiss" else None
    on = clean_settings(feature_flags=_FLAGS)
    off = clean_settings(feature_flags="cad.export=true,cad.clashes=false")
    foreign = make_context(Role.REVIEWER, workspace_id=second_workspace.id)
    async with build_api(make_context(Role.VIEWER), settings=on) as api:
        assert (await api.post(url, json=body)).status_code == 403
    async with build_api(make_context(Role.REVIEWER), settings=off) as api:
        assert (await api.post(url, json=body)).status_code == 404
    async with build_api(foreign, settings=on) as api:
        assert (await api.post(url, json=body)).status_code == 404
    async with build_api(make_context(Role.REVIEWER), settings=on) as api:
        missing = f"{_url(report)}/{'f' * 24}/{action}"
        assert (await api.post(missing, json=body)).status_code == 404
    await _assert_no_writes(db_session)
