"""Профиль с полем, которого не знает закреплённый движок, до преобразования не доходит (ADR-0049).

Точки: постановка, повторное преобразование по старому заданию, повтор упавшего задания, пакет
автопайплайна и последний рубеж - исполнитель. Движок не нужен: заглушка runner пишет полученные
параметры в `params.json` рядом с собой и завершается ошибкой движка.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker.handler import execute_cad_pdf_convert
from app.contracts.cad_convert_hints import CadConvertHint
from app.contracts.cad_style_profiles import CadStyleVersionWrite
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import Job, Project
from app.services import cad as cad_service
from app.services import cad_convert_hints, cad_style_profiles, pipeline_auto
from app.services import jobs as jobs_service
from tests.cad_pins_helper import NO_KEY, write_style_pins
from tests.conftest import DEV_WORKSPACE_ID, FakeObjectStorage, clean_settings, make_context
from tests.test_cad_style_preview import make_job, setup
from tests.test_cad_style_profiles import OPTIONAL, PROFILE, body, url
from tests.test_pipeline_auto import _converted, _parent, _passport, _pdf, _pilot_json, _project

UNSUPPORTED = "CAD_STYLE_PROFILE_UNSUPPORTED"
EXTENDED: dict[str, object] = {**PROFILE, **OPTIONAL}

STUB = """
import pathlib, sys
args = sys.argv
params = pathlib.Path(args[args.index("--params") + 1]).read_text(encoding="utf-8")
(pathlib.Path(__file__).parent / "params.json").write_text(params, encoding="utf-8")
sys.exit(1)
"""


@pytest.fixture
def runner(tmp_path: Path) -> Path:
    root = tmp_path / "engine"
    root.mkdir()
    (root / "runner.py").write_text(STUB, encoding="utf-8")
    (root / "engine.zip").write_bytes(b"zip")
    return root / "runner.py"


def conf(runner: Path, tmp_path: Path, pinned: object, pipeline_auto: str = "") -> Settings:
    return clean_settings(
        environment="test",
        feature_flags="cad.export=true",
        cad_engine_python=sys.executable,
        cad_engine_runner=str(runner),
        cad_engine_archive=str(runner.parent / "engine.zip"),
        cad_work_root=str(tmp_path / "work"),
        cad_engine_pins=write_style_pins(tmp_path, pinned),
        cad_total_timeout_seconds=60,
        pipeline_auto=pipeline_auto,
    )


async def convert_with_profile(
    api: AsyncClient, session: AsyncSession, profile: dict[str, object]
) -> tuple[str, str]:
    """Том с профилем и поставленное преобразование листа 0: (адрес CAD ревизии, id задания)."""
    project_id, document_id, revision_id = await setup(api, session, calibrated=True)
    created = await api.post(url(project_id, document_id, "/versions"), json=body(profile=profile))
    assert created.status_code == 201, created.text
    base = f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad"
    response = await api.post(base, json={"pages": [0]})
    assert response.status_code == 202, response.text
    return base, str(response.json()["job_id"])


async def run_convert(
    session: AsyncSession, storage: FakeObjectStorage, settings: Settings, job_id: str
) -> Job:
    job = await jobs_service.claim(
        session,
        worker_id="cad-pin-test",
        job_types=[JobType.CAD_PDF_CONVERT.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None and str(job.id) == job_id
    job = await execute_cad_pdf_convert(session, job, storage, settings)
    await session.commit()
    return job


async def count_converts(session: AsyncSession) -> int:
    query = select(func.count()).select_from(Job).where(Job.job_type == JobType.CAD_PDF_CONVERT)
    return int(await session.scalar(query) or 0)


async def test_convert_is_not_queued_with_a_profile_beyond_the_pin(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    runner: Path,
    tmp_path: Path,
) -> None:
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        project_id, document_id, revision_id = await setup(api, db_session, calibrated=True)
        versions = url(project_id, document_id, "/versions")
        assert (await api.post(versions, json=body(profile=EXTENDED))).status_code == 201
        base = f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad"
        for pinned in (NO_KEY, [], [name for name in OPTIONAL if name != "masonry_hatch_samples"]):
            write_style_pins(tmp_path, pinned)
            refused = await api.post(base, json={"pages": [0]})
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"]["code"] == UNSUPPORTED
            assert "masonry_hatch_samples" in refused.json()["detail"]["message"]
        assert await count_converts(db_session) == 0
        write_style_pins(tmp_path, list(OPTIONAL))
        queued = await api.post(base, json={"pages": [0]})
        assert queued.status_code == 202, queued.text
        job = await make_job(db_session, queued.json()["job_id"])
        assert job.payload["params"]["style_profile"]["profile"] == EXTENDED


async def test_worker_passes_the_supported_profile_to_the_engine(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    runner: Path,
    tmp_path: Path,
) -> None:
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        _, job_id = await convert_with_profile(api, db_session, EXTENDED)
        job = await run_convert(db_session, fake_storage, settings, job_id)
    # Сверка пройдена: runner запущен (заглушка отвечает ошибкой движка) и получил все поля.
    assert job.error_code == "CAD_ENGINE_FAILED"
    seen = json.loads((runner.parent / "params.json").read_text(encoding="utf-8"))
    assert seen["style_profile"]["profile"] == EXTENDED


@pytest.mark.parametrize("pinned", [NO_KEY, [], "сломан"])
async def test_worker_runs_a_profile_without_new_fields_with_any_pin(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    runner: Path,
    tmp_path: Path,
    pinned: object,
) -> None:
    settings = conf(runner, tmp_path, pinned)
    async with build_api(make_context(), settings=settings) as api:
        _, job_id = await convert_with_profile(api, db_session, PROFILE)
        await run_convert(db_session, fake_storage, settings, job_id)
    seen = json.loads((runner.parent / "params.json").read_text(encoding="utf-8"))
    assert seen["style_profile"]["profile"] == PROFILE


async def test_worker_refuses_a_job_queued_before_the_pin_rollback(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    runner: Path,
    tmp_path: Path,
) -> None:
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        base, job_id = await convert_with_profile(api, db_session, EXTENDED)
        write_style_pins(tmp_path, [])
        job = await run_convert(db_session, fake_storage, settings, job_id)
        assert job.status is JobStatus.FAILED and job.error_code == UNSUPPORTED
        assert not (runner.parent / "params.json").exists(), "движок не запускался"
        assert not any((tmp_path / "work").glob("*")), "каталог попытки не создавался"
        # Задание само в очередь не возвращается, а человеку сказано, что делать.
        assert (
            await jobs_service.claim(
                db_session,
                worker_id="next",
                job_types=[JobType.CAD_PDF_CONVERT.value],
                lease_seconds=600,
            )
            is None
        )
        await db_session.commit()
        read = (await api.get(f"{base}/{job_id}")).json()
        assert read["status"] == "failed" and read["retryable"] is True
        assert read["error_message"].endswith("Дождитесь обновления портала.")
        assert cad_service.ENGINE_VERSION in read["error_message"]
        assert all(name in read["error_message"] for name in OPTIONAL)
        assert read["result_status"] == "failed"


@pytest.mark.parametrize("action", ["retry", "enqueue"])
async def test_job_refused_after_the_rollback_revives_when_the_pin_returns(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    runner: Path,
    tmp_path: Path,
    action: str,
) -> None:
    """Ключ идемпотентности прежний: без повтора задание осталось бы упавшим навсегда."""
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        base, job_id = await convert_with_profile(api, db_session, EXTENDED)
        write_style_pins(tmp_path, [])
        await run_convert(db_session, fake_storage, settings, job_id)

        async def again() -> Response:
            if action == "retry":
                return await api.post(f"{base}/{job_id}/retry")
            return await api.post(base, json={"pages": [0]})

        # Пин ещё старый: тот же отказ с той же причиной, задание в очередь не встаёт.
        refused = await again()
        assert refused.status_code == 409, refused.text
        failed = await make_job(db_session, job_id)
        assert refused.json()["detail"]["code"] == UNSUPPORTED == failed.error_code
        assert refused.json()["detail"]["message"] == failed.error_message
        assert failed.status is JobStatus.FAILED

        write_style_pins(tmp_path, list(OPTIONAL))
        revived = await again()
        assert revived.is_success, revived.text
        assert revived.json()["job_id"] == job_id
        assert await count_converts(db_session) == 1
        job = await run_convert(db_session, fake_storage, settings, job_id)
    # Вторая попытка дошла до движка (заглушка отвечает ошибкой движка).
    assert job.attempt == 2 and job.error_code == "CAD_ENGINE_FAILED"
    assert (runner.parent / "params.json").exists()


async def test_retry_of_an_old_job_is_checked_against_the_current_pin(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    runner: Path,
    tmp_path: Path,
) -> None:
    """Повторяемый сбой (время, хранилище) случился до отката пина."""
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        base, job_id = await convert_with_profile(api, db_session, EXTENDED)
        job = await make_job(db_session, job_id)
        job.status, job.error_code, job.attempt = JobStatus.FAILED, "JOB_TIMEOUT", 1
        await db_session.commit()
        write_style_pins(tmp_path, [])
        # И кнопка «Повторить», и постановка заново (вернула бы то же задание в очередь).
        for response in (
            await api.post(f"{base}/{job_id}/retry"),
            await api.post(base, json={"pages": [0]}),
        ):
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == UNSUPPORTED
        assert (await make_job(db_session, job_id)).status is JobStatus.FAILED
        write_style_pins(tmp_path, list(OPTIONAL))
        retried = await api.post(f"{base}/{job_id}/retry")
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "queued"


async def test_reconvert_carries_the_old_profile_and_is_checked_too(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    runner: Path,
    tmp_path: Path,
) -> None:
    """Повторное преобразование берёт профиль исходного задания, а не текущую версию тома."""
    settings = conf(runner, tmp_path, list(OPTIONAL))
    async with build_api(make_context(), settings=settings) as api:
        _, job_id = await convert_with_profile(api, db_session, EXTENDED)
    source = await make_job(db_session, job_id)
    hint = CadConvertHint(id="h1", type="missing_wall", bbox_pt=(10.0, 20.0, 110.0, 120.0))
    params = cad_convert_hints.reconvert_params(source, 0, hints=[hint], hatch_classes=[])
    write_style_pins(tmp_path, [])
    with pytest.raises(DomainError) as caught:
        await cad_convert_hints.enqueue_reconvert(db_session, source, params, settings)
    assert caught.value.code is ErrorCode.CAD_STYLE_PROFILE_UNSUPPORTED
    assert await count_converts(db_session) == 1
    write_style_pins(tmp_path, list(OPTIONAL))
    job = await cad_convert_hints.enqueue_reconvert(db_session, source, params, settings)
    assert job.id != source.id
    assert job.payload["params"]["style_profile"]["profile"] == EXTENDED


async def _profile(
    session: AsyncSession, project: Project, document_id: uuid.UUID, settings: Settings
) -> None:
    await cad_style_profiles.create_version(
        session,
        workspace_id=DEV_WORKSPACE_ID,
        project_id=project.id,
        document_id=document_id,
        body=CadStyleVersionWrite.model_validate(body(profile=EXTENDED)),
        created_by=None,
        settings=settings,
    )
    await session.commit()


async def test_one_unsupported_volume_does_not_stop_the_auto_pipeline(
    db_session: AsyncSession, runner: Path, tmp_path: Path
) -> None:
    project = await _project(db_session)
    first = await _pdf(db_session, project, "А-план.pdf")
    second = await _pdf(db_session, project, "Б-план.pdf")
    await _passport(db_session, first, 0, "floor_plan")
    await _passport(db_session, second, 0, "floor_plan")
    await _passport(db_session, second, 1, "floor_plan")
    settings = conf(
        runner, tmp_path, list(OPTIONAL), pipeline_auto=_pilot_json(project.id, limit=2)
    )
    await _profile(db_session, project, first.document_id, settings)
    parent = await _parent(db_session, project, JobType.SHEET_PASSPORT_EXTRACT)

    write_style_pins(tmp_path, [])
    await pipeline_auto.after_passports(db_session, parent, settings)
    await db_session.commit()
    # Лист первого тома пропущен и лимит не занял; листы второго поставлены.
    assert await _converted(db_session, project) == [(str(second.id), 0), (str(second.id), 1)]
