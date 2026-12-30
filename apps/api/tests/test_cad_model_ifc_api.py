"""Выгрузка «Здания» в IFC (ADR-0071): флаги, доступ, одобрение вида, файл и отчёт."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.core.config import Settings
from app.domain import HEAVY_JOB_TYPES, JobStatus, JobType
from app.models import Job, Workspace
from app.services import cad_model_ifc_job as export_service
from app.services import jobs as jobs_service
from app.services.cad_queue import QUEUE_JOB_TYPES
from app.storage.base import StoredObject
from app.storage.keys import model_ifc_key, model_ifc_report_key
from app.worker import registry
from tests import test_cad_building3d_api
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_mep import APPROVAL

floor_tools = test_cad_building3d_api.floor_tools

_FAKE_RUNNER = """
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--ifc", type=Path, required=True)
parser.add_argument("--sha256", required=True)
parser.add_argument("--html-out", type=Path, required=True)
parser.add_argument("--title", required=True)
args = parser.parse_args()
data = args.ifc.read_bytes()
assert sys.flags.isolated and args.title
assert hashlib.sha256(data).hexdigest() == args.sha256
if mode == "exit2":
    print("internal runner diagnostics", file=sys.stderr)
    sys.exit(2)
if mode == "timeout":
    time.sleep(30)
if mode != "no_html":
    args.html_out.write_text("<html>Проверка IFC</html>", encoding="utf-8")
if mode == "bad_json":
    print("{")
    sys.exit(0)
reference = b"ViewDefinition [ReferenceView_V1.2]" in data
print(json.dumps({
    "schema_version": 1,
    "ifc_sha256": "0" * 64 if mode == "bad_sha" else args.sha256,
    "size_bytes": len(data),
    "verification_ok": None,
    "checked_elements": 0,
    "issues": [] if reference else ["view"],
    "measured_volumes_m3": {},
    "moscow_content_verified": reference,
    "moscow_reference_view_ok": reference,
    "moscow_entities_ok": reference,
    "moscow_disallowed_entities": [] if reference else ["IFCPOLYLINE"],
    "moscow_schema_issues": [],
    "submission_ready": False,
}))
sys.exit(0 if reference else 1)
"""


def _settings(tools: Path, tmp_path: Path) -> Settings:
    settings = walls_settings(tools, tmp_path)
    return settings.model_copy(update={"feature_flags": "cad.export=true,cad.ifc_export=true"})


def _verify_settings(
    tools: Path, tmp_path: Path, *, reference: bool = False, mode: str = "normal"
) -> Settings:
    settings = _settings(tools, tmp_path)
    runner = tmp_path / "verify.py"
    runner.write_text(f"mode = {mode!r}\n" + _FAKE_RUNNER, encoding="utf-8")
    flags = settings.feature_flags + ",cad.ifc_verify=true"
    if reference:
        flags += ",cad.ifc_reference_view=true"
    return settings.model_copy(
        update={"feature_flags": flags, "cad_ifc_verify_runner": str(runner)}
    )


def _url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/ifc"


async def _approved(
    api: AsyncClient, session: AsyncSession, storage: FakeObjectStorage, settings: Settings
) -> str:
    project_id, revision_id, job_id, _ = await _ready_sheet(api, session, storage, settings)
    base = f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad"
    approved = await api.post(f"{base}/{job_id}/views/0/1/approval", json=APPROVAL)
    assert approved.status_code == 201, approved.text
    await session.commit()
    return _url(project_id)


async def _run(
    session: AsyncSession,
    storage: FakeObjectStorage,
    settings: Settings,
    job_type: JobType = JobType.CAD_MODEL_IFC,
) -> Job:
    await session.commit()
    job = await jobs_service.claim(
        session,
        worker_id="ifc-test",
        job_types=[job_type.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None
    handler = CAD_HANDLERS.get(job.job_type) or registry.handler_for(job.job_type)
    assert handler is not None
    result = await handler(session, job, storage, settings)
    await session.commit()
    return result


def test_export_and_verification_have_separate_workers() -> None:
    assert JobType.CAD_MODEL_IFC.value in registry.supported_types()
    assert JobType.CAD_MODEL_IFC not in CAD_HANDLERS
    assert JobType.CAD_IFC_VERIFY in CAD_HANDLERS
    assert JobType.CAD_IFC_VERIFY.value not in registry.supported_types()
    assert JobType.CAD_IFC_VERIFY in QUEUE_JOB_TYPES
    assert JobType.CAD_IFC_VERIFY in HEAVY_JOB_TYPES


async def test_own_flag_closes_the_route(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    floor_tools: Path,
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
    floor_tools: Path,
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
        assert report["view_definition"] == "CoordinationView"
        assert state["file"]["verification"] is None
        verification = select(Job.id).where(Job.job_type == JobType.CAD_IFC_VERIFY)
        assert await db_session.scalar(verification) is None
        closed = await api.get(f"{url}/{ready_id}/report")
        assert closed.status_code == 403 and closed.json()["detail"]["code"] == "FEATURE_DISABLED"
        assert report["floors_exported"] == 1 and sum(report["elements"].values()) > 0
        file = await api.get(f"{url}/{ready_id}/file")
        assert file.status_code == 200
        assert b"ViewDefinition [CoordinationView]" in file.content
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


async def test_active_export_is_reused_only_for_its_profile(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
) -> None:
    legacy = _settings(floor_tools, tmp_path)
    reference = legacy.model_copy(
        update={"feature_flags": legacy.feature_flags + ",cad.ifc_reference_view=true"}
    )
    async with (
        build_api(make_context(), settings=legacy) as api,
        build_api(make_context(), settings=reference) as rv_api,
    ):
        url = await _approved(api, db_session, fake_storage, legacy)
        old_id = (await api.post(url)).json()["job_id"]
        old = await db_session.get(Job, uuid.UUID(old_id))
        assert old is not None and old.payload["view_definition"] == "CoordinationView"
        # Задания, поставленные до появления флага, не содержат профиля.
        old.payload = {"project_id": old.payload["project_id"]}
        await db_session.commit()
        new_id = (await rv_api.post(url)).json()["job_id"]
        assert new_id != old_id
        assert (await rv_api.post(url)).json()["job_id"] == new_id
        assert (await api.post(url)).json()["job_id"] == old_id

        # Профиль зафиксирован при постановке, даже если флаг с тех пор изменился.
        first = await _run(db_session, fake_storage, reference)
        assert str(first.id) == old_id and first.status is JobStatus.SUCCEEDED
        assert first.payload["report"]["view_definition"] == "CoordinationView"
        old_report = dict(first.payload["report"])
        del old_report["view_definition"]
        first.payload = {**first.payload, "report": old_report}
        await db_session.commit()
        ready = (await api.get(url)).json()["file"]
        assert ready["job_id"] == old_id
        assert ready["report"]["view_definition"] == "CoordinationView"
        second = await _run(db_session, fake_storage, legacy)
        assert str(second.id) == new_id and second.status is JobStatus.SUCCEEDED
        file = (await rv_api.get(url)).json()["file"]
        assert file["report"]["view_definition"] == "ReferenceView_V1.2"
        assert file["verification"] is None
        data = (await rv_api.get(f"{url}/{new_id}/file")).content
        assert b"ViewDefinition [ReferenceView_V1.2]" in data
        assert b"IFCINDEXEDPOLYCURVE(" in data and b"IFCPOLYLINE(" not in data


@pytest.mark.parametrize("reference", [False, True], ids=["exit1", "exit0"])
async def test_verification_publishes_report_even_with_profile_issues(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    floor_tools: Path,
    tmp_path: Path,
    reference: bool,
) -> None:
    settings = _verify_settings(floor_tools, tmp_path, reference=reference)
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        url = await _approved(api, db_session, fake_storage, settings)
        export_id = (await api.post(url)).json()["job_id"]
        report_url = f"{url}/{export_id}/report"
        assert (await api.get(report_url)).status_code == 404
        export = await _run(db_session, fake_storage, settings)
        assert export.status is JobStatus.SUCCEEDED and export.project_id is not None
        file = (await api.get(url)).json()["file"]
        queued = file["verification"]
        assert queued["status"] == "queued" and queued["report_ready"] is False
        assert (await api.get(report_url)).status_code == 404
        verify = await db_session.get(Job, uuid.UUID(queued["job_id"]))
        assert verify is not None and verify.job_type is JobType.CAD_IFC_VERIFY
        assert verify.payload == {
            "project_id": str(export.project_id),
            "export_job_id": export_id,
            "export_attempt": export.attempt,
            "ifc_key": model_ifc_key(export.project_id, export.id, export.attempt),
            "ifc_sha256": file["report"]["sha256"],
            "view_definition": file["report"]["view_definition"],
        }
        await export_service._enqueue_verification(db_session, export, settings)
        checks = select(Job.id).where(Job.job_type == JobType.CAD_IFC_VERIFY)
        assert (await db_session.scalars(checks)).one() == verify.id
        result = await _run(db_session, fake_storage, settings, JobType.CAD_IFC_VERIFY)
        assert result.status is JobStatus.SUCCEEDED, result.error_message
        check = (await api.get(url)).json()["file"]["verification"]
        assert check["job_id"] == str(result.id) and check["status"] == "succeeded"
        assert check["report_ready"] is True and check["submission_ready"] is False
        assert check["moscow_content_verified"] is reference
        assert check["moscow_reference_view_ok"] is reference
        assert check["moscow_entities_ok"] is reference
        assert check["moscow_schema_ok"] is True and check["schema_issues"] == []
        assert check["issues"] == ([] if reference else ["view"])
        assert check["disallowed_entities"] == ([] if reference else ["IFCPOLYLINE"])
        response = await api.get(report_url)
        assert response.status_code == 200
        assert response.text == "<html>Проверка IFC</html>"
        key = model_ifc_report_key(export.project_id, export.id, export.attempt)
        assert fake_storage.objects[key] == response.content
        assert fake_storage.metadata[key]["content-type"] == "text/html; charset=utf-8"
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        assert response.headers["content-disposition"].startswith(
            "attachment; filename=\"ifc-verification-report.html\"; filename*=UTF-8''"
        )
        assert response.headers["content-security-policy"] == (
            "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'none'"
        )
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "private, no-store"
        stranger = make_context(platform_admin=False, workspace_id=second_id)
        async with build_api(stranger, settings=settings) as foreign:
            assert (await foreign.get(report_url)).status_code == 404

        # Поздняя проверка другой попытки не скрывает отчёт текущей.
        await jobs_service.enqueue(
            db_session,
            job_type=JobType.CAD_IFC_VERIFY,
            workspace_id=export.workspace_id,
            project_id=export.project_id,
            payload={"export_job_id": export_id, "export_attempt": export.attempt + 1},
        )
        await db_session.commit()
        assert (await api.get(report_url)).status_code == 200
        del fake_storage.objects[key]
        missing = await api.get(report_url)
        assert missing.json()["detail"]["code"] == "CONTENT_NOT_AVAILABLE"


@pytest.mark.parametrize("mode", ["exit2", "bad_sha", "bad_json", "no_html", "timeout"])
async def test_verification_failure_preserves_export(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
    mode: str,
) -> None:
    settings = _verify_settings(floor_tools, tmp_path, mode=mode)
    async with build_api(make_context(), settings=settings) as api:
        url = await _approved(api, db_session, fake_storage, settings)
        export_id = (await api.post(url)).json()["job_id"]
        export = await _run(db_session, fake_storage, settings)
        assert export.status is JobStatus.SUCCEEDED
        original = (await api.get(f"{url}/{export_id}/file")).content
        if mode == "timeout":
            settings = settings.model_copy(update={"cad_total_timeout_seconds": 1})
        failed = await _run(db_session, fake_storage, settings, JobType.CAD_IFC_VERIFY)
        assert failed.status is JobStatus.FAILED
        assert failed.error_message and "internal runner diagnostics" not in failed.error_message
        state = (await api.get(url)).json()
        assert state["status"] == "succeeded"
        check = state["file"]["verification"]
        assert check["status"] == "failed" and check["report_ready"] is False
        assert check["moscow_content_verified"] is None
        assert (await api.get(f"{url}/{export_id}/report")).status_code == 404
        file = await api.get(f"{url}/{export_id}/file")
        assert file.status_code == 200 and file.content == original


async def test_enqueue_failure_preserves_export(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    floor_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _verify_settings(floor_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        url = await _approved(api, db_session, fake_storage, settings)
        export_id = (await api.post(url)).json()["job_id"]
        enqueue = AsyncMock(side_effect=RuntimeError("queue unavailable"))
        monkeypatch.setattr(jobs_service, "enqueue", enqueue)
        export = await _run(db_session, fake_storage, settings)
        enqueue.assert_awaited_once()
        assert export.status is JobStatus.SUCCEEDED
        assert (await api.get(url)).json()["file"]["verification"] is None
        assert (await api.get(f"{url}/{export_id}/file")).status_code == 200
