"""Черновая выгрузка тома КР по маскам в IFC: флаги, доступ, файл и раздельность с принятой."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import unquote
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.models import Job, Project, Workspace
from app.services import cad_mask_ifc_job, cad_sheet_building, feature_flags
from app.services import jobs as jobs_service
from app.services.ifc_step import step_text
from app.storage.base import ObjectStorage
from app.storage.keys import cad_mask_ifc_key, cad_mask_ifc_report_key, model_ifc_key
from app.worker import registry
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_mask_ifc import _mixed
from tests.test_cad_model_ifc_api import _FAKE_RUNNER
from tests.test_cad_monolith_api import _seed_revision
from tests.test_cad_monolith_refresh import _auto_volume, _settings
from tests.test_cad_monolith_worker import monolith_tools
from tests.test_cad_sheet_building import _assemble, _axes, _page
from tests.test_cad_sheet_building_grid import RELEASE

__all__ = ["monolith_tools"]


def _enabled(
    tools: Path, tmp_path: Path, flags: str = "cad.export=true,cad.ifc_export=true"
) -> Settings:
    settings = _settings(tools, tmp_path)
    return settings.model_copy(update={"feature_flags": f"{settings.feature_flags},{flags}"})


def _with_flags(settings: Settings, *flags: str) -> Settings:
    extra = "".join(f",{flag}=true" for flag in flags)
    return settings.model_copy(update={"feature_flags": settings.feature_flags + extra})


def _verifying(settings: Settings, tmp_path: Path, *flags: str) -> Settings:
    """Проверка IFC включена, вместо настоящей - заглушка из тестов принятой модели."""
    runner = tmp_path / "verify.py"
    runner.write_text("mode = 'normal'\n" + _FAKE_RUNNER, encoding="utf-8")
    return _with_flags(settings, "cad.ifc_verify", *flags).model_copy(
        update={"cad_ifc_verify_runner": str(runner)}
    )


def _url(project_id: object) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/masks/ifc"


def _accepted_url(project_id: object) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/ifc"


async def _run(
    session: AsyncSession,
    storage: FakeObjectStorage,
    settings: Settings,
    job_type: JobType = JobType.CAD_MASK_IFC,
) -> Job:
    await session.commit()
    job = await jobs_service.claim(
        session,
        worker_id="mask-ifc-test",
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


def test_job_belongs_to_main_worker_only() -> None:
    assert JobType.CAD_MASK_IFC.value in registry.supported_types()
    assert JobType.CAD_MASK_IFC not in CAD_HANDLERS


@pytest.mark.parametrize("flags", ["cad.export=true", "cad.ifc_export=true"])
async def test_both_flags_close_the_routes(
    build_api: Callable[..., AsyncClient],
    monolith_tools: Path,
    tmp_path: Path,
    flags: str,
) -> None:
    settings = _settings(monolith_tools, tmp_path).model_copy(update={"feature_flags": flags})
    project = uuid.uuid4()
    async with build_api(make_context(), settings=settings) as api:
        responses = [
            await api.post(
                _url(project), json={"revision_id": str(uuid.uuid4()), "frame": "volume"}
            ),
            await api.get(f"{_url(project)}?revision_id={uuid.uuid4()}&frame=volume"),
            await api.get(f"{_url(project)}/{uuid.uuid4()}/file"),
        ]
    for response in responses:
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_export_flags_are_evaluated_once_per_request(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, revision = await _seed_revision(db_session)
    url = _url(project.id)
    body = {"revision_id": str(revision.id), "frame": "volume"}
    settings = clean_settings(feature_flags="cad.export=true,cad.ifc_export=true")
    context = feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    evaluate = AsyncMock(wraps=feature_flags.evaluate_all)
    monkeypatch.setattr(feature_flags, "evaluate_all", evaluate)
    async with build_api(make_context(), settings=settings) as api:
        queued = await api.post(url, json=body)
        assert queued.status_code == 202, queued.text
        evaluate.assert_awaited_once_with(db_session, settings, context)

        evaluate.reset_mock()
        state = await api.get(url, params=body)
        assert state.status_code == 200 and state.json()["job_id"] == queued.json()["job_id"]
        evaluate.assert_awaited_once_with(db_session, settings, context)


async def test_draft_file_is_marked_and_apart_from_the_accepted_one(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _enabled(monolith_tools, tmp_path)
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        revision_id = str(volume.payload["revision_id"])
        volume_id = volume.id
        url = _url(project_id)
        state_url = f"{url}?revision_id={revision_id}&frame=volume"
        body = {"revision_id": revision_id, "frame": "volume"}
        assert (await api.get(state_url)).json() is None
        assert (
            await api.post(url, json={"revision_id": str(uuid.uuid4()), "frame": "volume"})
        ).status_code == 404
        assert (await api.get(f"{url}?revision_id={uuid.uuid4()}&frame=volume")).status_code == 404

        # Активное задание другого тома того же проекта этому тому не принадлежит.
        project = await db_session.get(Project, UUID(project_id))
        assert project is not None
        other = await jobs_service.enqueue(
            db_session,
            job_type=JobType.CAD_MASK_IFC,
            workspace_id=project.workspace_id,
            project_id=project.id,
            payload={
                "project_id": project_id,
                "revision_id": str(uuid.uuid4()),
                "frame": "volume",
            },
        )
        other_id = other.id
        await db_session.commit()
        assert (await api.get(state_url)).json() is None

        queued = await api.post(url, json=body)
        assert queued.status_code == 202, queued.text
        assert queued.json()["job_id"] != str(other_id)
        # Чужое задание снимается с очереди: исполнитель теста должен взять своё.
        await jobs_service.cancel(db_session, job=other)
        await db_session.commit()
        assert (await api.post(url, json=body)).json()["job_id"] == queued.json()["job_id"]
        # Синтетический том не даёт ни одного тела.
        empty = await _run(db_session, fake_storage, settings)
        assert empty.status is JobStatus.FAILED
        assert empty.error_code == "CAD_MODEL_IFC_EMPTY"
        assert "в своих осях тома" in (empty.error_message or "")
        assert (await api.get(f"{url}/{queued.json()['job_id']}/file")).status_code == 404

        async def built(
            session: AsyncSession, storage: ObjectStorage, project: Project, revision: UUID
        ) -> CadSheetBuildingRead:
            model = _assemble(_page(1, axes=_axes()))
            return model.model_copy(update={"revision_id": revision, "job_id": volume_id})

        monkeypatch.setattr(cad_sheet_building, "read", built)
        ready_id = (await api.post(url, json=body)).json()["job_id"]
        # Активное задание масок принятую выгрузку не подменяет.
        assert (await api.get(_accepted_url(project_id))).json() is None
        accepted = await api.post(_accepted_url(project_id))
        assert accepted.status_code == 202 and accepted.json()["job_id"] != ready_id

        job = await _run(db_session, fake_storage, settings)
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
        state = (await api.get(state_url)).json()
        assert state["job_id"] == ready_id and state["status"] == "succeeded"
        report = state["file"]["report"]
        assert report["preliminary"] is True and report["masks_job_id"] == str(volume_id)
        assert (report["views_exported"], report["views_total"], report["storeys"]) == (1, 1, 1)
        assert report["elements"] == {"floor_slab": 1, "monolith_column": 1}
        assert (await api.get(_accepted_url(project_id))).json()["file"] is None

        file = await api.get(f"{url}/{ready_id}/file")
        assert file.status_code == 200
        assert file.headers["cache-control"] == "private, no-store"
        assert file.content.startswith(b"ISO-10303-21;") and len(file.content) == report["size"]
        # Пометка и система координат - в описании проекта и в свойствах каждого тела.
        bodies = sum(report["elements"].values())
        frame = "Свои оси тома, не сетка здания"
        for mark in ("Предварительно, не принято", frame):
            assert file.content.count(step_text(mark).encode()) == bodies
        described = f"Предварительно, не принято. Система координат: {frame}"
        assert file.content.count(step_text(described).encode()) == 1
        assert b"FILE_NAME('model-preliminary.ifc'," in file.content
        assert step_text("КР3 — предварительно, не принято").encode() in file.content
        disposition = file.headers["content-disposition"]
        assert 'filename="model-preliminary.ifc"' in disposition
        name = unquote(disposition).partition("filename*=UTF-8''")[2]
        assert name.startswith("Предварительно, не принято — ")
        assert name.endswith(" — КР3, свои оси.ifc")
        # Чужой маршрут файл черновика не отдаёт.
        assert (await api.get(f"{_accepted_url(project_id)}/{ready_id}/file")).status_code == 404

        fake_storage.objects.clear()
        assert (await api.get(f"{url}/{ready_id}/file")).status_code != 200
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as foreign:
        assert (await foreign.get(state_url)).status_code == 404
        assert (await foreign.post(url, json=body)).status_code == 404
        assert (await foreign.get(f"{url}/{ready_id}/file")).status_code == 404


async def test_unready_volume_fails_with_its_own_text(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _enabled(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        revision_id = volume.payload["revision_id"]
        fake_storage.objects.clear()
        url = _url(project_id)
        assert (
            await api.post(url, json={"revision_id": revision_id, "frame": "volume"})
        ).status_code == 202
        failed = await _run(db_session, fake_storage, settings)
        assert failed.status is JobStatus.FAILED
        assert failed.error_code == "CAD_RESULT_NOT_READY"
        assert failed.error_message


@pytest.fixture
def mixed_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """Том, у которого лист 1 стоит на сетке здания, а лист 2 - в своих осях."""

    async def built(
        session: AsyncSession, storage: ObjectStorage, project: Project, revision: UUID
    ) -> CadSheetBuildingRead:
        return _mixed().model_copy(update={"revision_id": revision})

    monkeypatch.setattr(cad_sheet_building, "read", built)


@pytest.mark.usefixtures("mixed_volume")
async def test_two_frames_of_a_volume_are_two_jobs_and_two_files(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _enabled(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id)
        body = {"revision_id": str(volume.payload["revision_id"])}
        state = f"{url}?revision_id={body['revision_id']}"
        # Система координат не угадывается.
        assert (await api.post(url, json=body)).status_code == 422
        assert (await api.get(state)).status_code == 422

        grid = (await api.post(url, json={**body, "frame": "building"})).json()["job_id"]
        assert (await api.get(f"{state}&frame=volume")).json() is None
        own = (await api.post(url, json={**body, "frame": "volume"})).json()["job_id"]
        assert own != grid
        for frame, job_id in (("building", grid), ("volume", own)):
            again = await api.post(url, json={**body, "frame": frame})
            assert again.json()["job_id"] == job_id

        first = await _run(db_session, fake_storage, settings)
        assert (str(first.id), first.status) == (grid, JobStatus.SUCCEEDED)
        waiting = (await api.get(f"{state}&frame=volume")).json()
        assert (waiting["job_id"], waiting["file"]) == (own, None)
        await _run(db_session, fake_storage, settings)

        files = {}
        for frame, job_id in (("building", grid), ("volume", own)):
            ready = (await api.get(f"{state}&frame={frame}")).json()
            assert (ready["job_id"], ready["file"]["job_id"]) == (job_id, job_id)
            report = ready["file"]["report"]
            assert (report["frame"], report["grid_release_id"]) == (frame, str(RELEASE))
            files[frame] = (await api.get(f"{url}/{job_id}/file")).content
        assert step_text(f"Сетка здания, выпуск базы {RELEASE}").encode() in files["building"]
        assert step_text(f"Сетка здания, выпуск базы {RELEASE}").encode() not in files["volume"]


@pytest.mark.usefixtures("mixed_volume")
async def test_flag_closed_after_scheduling_stops_the_job(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _enabled(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        assert (await api.post(_url(project_id), json=body)).status_code == 202
    closed = _enabled(monolith_tools, tmp_path, "cad.export=true,cad.ifc_export=false")
    failed = await _run(db_session, fake_storage, closed)
    assert (failed.status, failed.error_message) == (JobStatus.FAILED, "Выгрузка IFC выключена")


async def test_absent_frame_is_refused_by_name(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def built(
        session: AsyncSession, storage: ObjectStorage, project: Project, revision: UUID
    ) -> CadSheetBuildingRead:
        return _assemble(_page(1, axes=_axes()))

    monkeypatch.setattr(cad_sheet_building, "read", built)
    settings = _enabled(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "building"}
        assert (await api.post(_url(project_id), json=body)).status_code == 202
    failed = await _run(db_session, fake_storage, settings)
    assert (failed.status, failed.error_code) == (JobStatus.FAILED, "CAD_MODEL_IFC_EMPTY")
    assert "на сетке здания" in (failed.error_message or "")


def test_report_without_a_grid_release_is_still_read() -> None:
    report = {
        "revision_id": str(uuid.uuid4()),
        "masks_job_id": str(uuid.uuid4()),
        "filename": "КР3.pdf",
        "generator_version": "test",
        "frame": "building",
        "views_total": 1,
        "views_exported": 1,
        "storeys": 1,
        "elements": {"floor_slab": 1},
        "slabs_m3": 1.0,
        "verticals_m3": 0.0,
        "size": 1,
        "sha256": "a" * 64,
    }
    found = cad_mask_ifc_job.report_of(Job(status=JobStatus.SUCCEEDED, payload={"report": report}))
    assert found is not None and found.grid_release_id is None
    # Отчёты до появления профиля поля не содержат.
    assert found.view_definition == "CoordinationView"


@pytest.mark.usefixtures("mixed_volume")
async def test_profile_and_verification_are_off_by_default(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = _enabled(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id)
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        job_id = (await api.post(url, json=body)).json()["job_id"]
        export = await _run(db_session, fake_storage, settings)
        assert (str(export.id), export.status) == (job_id, JobStatus.SUCCEEDED)
        assert export.payload["view_definition"] == "CoordinationView"
        ready = (await api.get(url, params=body)).json()["file"]
        assert ready["report"]["view_definition"] == "CoordinationView"
        assert ready["verification"] is None
        checks = select(Job.id).where(Job.job_type == JobType.CAD_IFC_VERIFY)
        assert await db_session.scalar(checks) is None
        data = (await api.get(f"{url}/{job_id}/file")).content
        assert b"ViewDefinition [CoordinationView]" in data
        closed = await api.get(f"{url}/{job_id}/report")
        assert closed.status_code == 403
        assert closed.json()["detail"]["code"] == "FEATURE_DISABLED"


@pytest.mark.usefixtures("mixed_volume")
async def test_active_export_is_reused_only_for_its_profile(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    legacy = _enabled(monolith_tools, tmp_path)
    reference = _with_flags(legacy, "cad.ifc_reference_view")
    async with (
        build_api(make_context(), settings=legacy) as api,
        build_api(make_context(), settings=reference) as rv_api,
    ):
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, legacy, monolith_tools
        )
        url = _url(project_id)
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        old_id = (await api.post(url, json=body)).json()["job_id"]
        old = await db_session.get(Job, UUID(old_id))
        assert old is not None and old.payload["view_definition"] == "CoordinationView"
        # Задания, поставленные до появления флага, не содержат профиля.
        old.payload = {k: v for k, v in old.payload.items() if k != "view_definition"}
        await db_session.commit()

        new_id = (await rv_api.post(url, json=body)).json()["job_id"]
        assert new_id != old_id
        new = await db_session.get(Job, UUID(new_id))
        assert new is not None and new.payload["view_definition"] == "ReferenceView_V1.2"
        assert (await rv_api.post(url, json=body)).json()["job_id"] == new_id
        assert (await api.post(url, json=body)).json()["job_id"] == old_id

        # Профиль зафиксирован при постановке, даже если флаг с тех пор изменился.
        profiles = {}
        for settings in (reference, legacy):
            export = await _run(db_session, fake_storage, settings)
            assert export.status is JobStatus.SUCCEEDED, export.error_message
            profiles[str(export.id)] = export.payload["report"]["view_definition"]
        assert profiles == {old_id: "CoordinationView", new_id: "ReferenceView_V1.2"}
        for job_id, profile in profiles.items():
            data = (await api.get(f"{url}/{job_id}/file")).content
            assert f"ViewDefinition [{profile}]".encode() in data


@pytest.mark.usefixtures("mixed_volume")
async def test_verification_publishes_report_of_the_draft(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    plain = _enabled(monolith_tools, tmp_path)
    settings = _verifying(plain, tmp_path, "cad.ifc_reference_view")
    second_id = second_workspace.id
    async with (
        build_api(make_context(), settings=settings) as api,
        build_api(
            make_context(), settings=_with_flags(plain, "cad.ifc_reference_view")
        ) as plain_api,
    ):
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id)
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        export_id = (await api.post(url, json=body)).json()["job_id"]
        report_url = f"{url}/{export_id}/report"
        assert (await api.get(report_url)).status_code == 404

        export = await _run(db_session, fake_storage, settings)
        assert export.status is JobStatus.SUCCEEDED and export.project_id is not None
        file = (await api.get(url, params=body)).json()["file"]
        queued = file["verification"]
        assert queued["status"] == "queued" and queued["report_ready"] is False
        assert (await api.get(report_url)).status_code == 404
        verify = await db_session.get(Job, UUID(queued["job_id"]))
        assert verify is not None and verify.job_type is JobType.CAD_IFC_VERIFY
        assert verify.payload == {
            "project_id": project_id,
            "export_job_id": export_id,
            "export_attempt": export.attempt,
            "ifc_key": cad_mask_ifc_key(export.project_id, export.id, export.attempt),
            "ifc_sha256": file["report"]["sha256"],
            "view_definition": "ReferenceView_V1.2",
        }
        checks = select(Job.id).where(Job.job_type == JobType.CAD_IFC_VERIFY)
        await cad_mask_ifc_job._enqueue_verification(db_session, export, settings)
        assert (await db_session.scalars(checks)).one() == verify.id

        result = await _run(db_session, fake_storage, settings, JobType.CAD_IFC_VERIFY)
        assert result.status is JobStatus.SUCCEEDED, result.error_message
        # Законченная проверка той же попытки повторно тоже не ставится.
        await cad_mask_ifc_job._enqueue_verification(db_session, export, settings)
        assert (await db_session.scalars(checks)).one() == result.id
        check = (await api.get(url, params=body)).json()["file"]["verification"]
        assert (check["job_id"], check["status"]) == (str(result.id), "succeeded")
        assert check["report_ready"] is True and check["submission_ready"] is False
        assert check["moscow_reference_view_ok"] is True and check["issues"] == []

        response = await api.get(report_url)
        assert response.status_code == 200
        assert response.text == "<html>Проверка IFC</html>"
        key = cad_mask_ifc_report_key(export.project_id, export.id, export.attempt)
        assert fake_storage.objects[key] == response.content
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
        # Маршрут принятой модели отчёт черновика не отдаёт.
        accepted = await api.get(f"{_accepted_url(project_id)}/{export_id}/report")
        assert accepted.status_code == 404
        stranger = make_context(platform_admin=False, workspace_id=second_id)
        async with build_api(stranger, settings=settings) as foreign:
            assert (await foreign.get(report_url)).status_code == 404

        # Флаг проверки закрыт: ни состояния, ни отчёта.
        hidden = (await plain_api.get(url, params=body)).json()["file"]
        assert hidden["job_id"] == export_id and hidden["verification"] is None
        assert (await plain_api.get(report_url)).status_code == 403

        del fake_storage.objects[key]
        missing = await api.get(report_url)
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "CONTENT_NOT_AVAILABLE"


@pytest.mark.usefixtures("mixed_volume")
async def test_verification_refuses_a_key_of_another_export_type(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    plain = _enabled(monolith_tools, tmp_path)
    settings = _verifying(plain, tmp_path)
    async with build_api(make_context(), settings=plain) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, plain, monolith_tools
        )
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        assert (await api.post(_url(project_id), json=body)).status_code == 202
    export = await _run(db_session, fake_storage, plain)
    assert export.status is JobStatus.SUCCEEDED and export.project_id is not None
    await jobs_service.enqueue(
        db_session,
        job_type=JobType.CAD_IFC_VERIFY,
        workspace_id=export.workspace_id,
        project_id=export.project_id,
        payload={
            "export_job_id": str(export.id),
            "export_attempt": export.attempt,
            "ifc_key": model_ifc_key(export.project_id, export.id, export.attempt),
            "ifc_sha256": export.payload["report"]["sha256"],
        },
    )
    failed = await _run(db_session, fake_storage, settings, JobType.CAD_IFC_VERIFY)
    assert (failed.status, failed.error_code) == (JobStatus.FAILED, "CAD_INPUT_INVALID")


@pytest.mark.usefixtures("mixed_volume")
async def test_enqueue_failure_preserves_the_draft(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _verifying(_enabled(monolith_tools, tmp_path), tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _, volume = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id)
        body = {"revision_id": str(volume.payload["revision_id"]), "frame": "volume"}
        export_id = (await api.post(url, json=body)).json()["job_id"]
        enqueue = AsyncMock(side_effect=RuntimeError("queue unavailable"))
        monkeypatch.setattr(jobs_service, "enqueue", enqueue)
        export = await _run(db_session, fake_storage, settings)
        enqueue.assert_awaited_once()
        assert export.status is JobStatus.SUCCEEDED
        assert (await api.get(url, params=body)).json()["file"]["verification"] is None
        assert (await api.get(f"{url}/{export_id}/file")).status_code == 200
