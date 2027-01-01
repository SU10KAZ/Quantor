"""Выбор модели ИИ на один прогон петли: набор моделей, ключ преобразования, протяжка по цепочке."""

from __future__ import annotations

import importlib
import multiprocessing
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_ai_review import AI_LOOP_MODELS, AiLoopPilot, loop_model
from app.domain import JobStatus, JobType
from app.models import Project
from app.services import ai_loop, cad, cad_walls, cad_walls_zones
from tests.conftest import FakeObjectStorage
from tests.test_ai_loop import (
    _context,
    _jobs,
    _review,
    _reviews,
    _settings,
    _style_class,
    _style_payload,
    _walls,
)

OPUS, FABLE, OPUS_NEW = AI_LOOP_MODELS


def _pilot(model: str | None = None) -> AiLoopPilot:
    sources = {"vor": "/pilot/vor.md"}
    if model is None:
        return AiLoopPilot(project_id=uuid.uuid4(), sources=sources)
    return AiLoopPilot(project_id=uuid.uuid4(), model=model, sources=sources)


def test_pilot_model_only_from_allowed_set() -> None:
    assert _pilot().model == OPUS
    assert _pilot(OPUS_NEW).model == "claude-opus-5-6"
    assert _pilot(FABLE).model == FABLE
    with pytest.raises(ValidationError):
        _pilot("claude-unknown")


def test_loop_model_payload_over_pilot() -> None:
    pilot = _pilot()
    assert loop_model({}, pilot) == OPUS
    assert loop_model(None, pilot) == OPUS
    assert loop_model({"ai_model": FABLE}, pilot) == FABLE
    assert loop_model({"ai_model": "claude-unknown"}, pilot) == OPUS
    assert loop_model({"ai_model": 5}, pilot) == OPUS


def test_convert_key_unchanged_without_model() -> None:
    revision_id = uuid.uuid4()
    params = {"pages": [7], "schema": "quantor.cad_engine.params.v2"}
    base = f"cad:{revision_id}:{cad.ENGINE_VERSION}:{cad.params_sha256(params)[:16]}"
    assert cad.idempotency_key(revision_id, params) == base
    assert cad.idempotency_key(revision_id, params, None) == base
    assert cad.idempotency_key(revision_id, params, FABLE) == f"{base}:{FABLE}"
    assert cad.idempotency_key(revision_id, params, OPUS) != cad.idempotency_key(
        revision_id, params, FABLE
    )


async def test_enqueue_convert_model_in_payload_and_key(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    ctx = await _context(db_session, fake_storage, build_api, workspace_id)
    project = await db_session.get(Project, ctx.project_id)
    assert project is not None
    settings = _settings(ctx.project_id)
    params = dict(ctx.convert.payload["params"])
    plain = await cad.enqueue_convert(
        db_session,
        project=project,
        revision=ctx.revision,
        params=params,
        style_ref=None,
        settings=settings,
    )
    fable = await cad.enqueue_convert(
        db_session,
        project=project,
        revision=ctx.revision,
        params=params,
        style_ref=None,
        settings=settings,
        ai_model=FABLE,
    )
    opus = await cad.enqueue_convert(
        db_session,
        project=project,
        revision=ctx.revision,
        params=params,
        style_ref=None,
        settings=settings,
        ai_model=OPUS,
    )
    again = await cad.enqueue_convert(
        db_session,
        project=project,
        revision=ctx.revision,
        params=params,
        style_ref=None,
        settings=settings,
        ai_model=FABLE,
    )
    assert len({plain.id, fable.id, opus.id}) == 3 and again.id == fable.id
    assert "ai_model" not in plain.payload
    assert (fable.payload["ai_model"], opus.payload["ai_model"]) == (FABLE, OPUS)
    assert plain.payload["params_sha256"] == fable.payload["params_sha256"]
    assert plain.idempotency_key == cad.idempotency_key(ctx.revision.id, params)
    with pytest.raises(ValueError):
        await cad.enqueue_convert(
            db_session,
            project=project,
            revision=ctx.revision,
            params=params,
            style_ref=None,
            settings=settings,
            ai_model="claude-unknown",
        )
    with pytest.raises(ValueError):
        await cad.schedule_convert(
            db_session,
            project=project,
            revision=ctx.revision,
            pages=[0],
            settings=settings,
            ai_model="claude-unknown",
        )


async def test_chain_carries_chosen_model(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    ctx = await _context(db_session, fake_storage, build_api, workspace_id)
    settings = _settings(ctx.project_id)
    ctx.convert.payload = {**ctx.convert.payload, "ai_model": FABLE}
    await db_session.commit()
    # оформление
    await ai_loop.after_convert(db_session, ctx.convert, settings)
    await db_session.commit()
    [style] = await _reviews(db_session, "style")
    assert style.payload["model"] == FABLE
    # преобразование с классами: модель и в нагрузке, и в ключе
    style.status = JobStatus.SUCCEEDED
    style.payload = {**style.payload, **_style_payload(ctx.convert, [_style_class("masonry")])}
    await db_session.commit()
    await ai_loop.after_style(db_session, style, settings)
    await ai_loop.after_style(db_session, style, settings)
    await db_session.commit()
    [reconvert] = [
        job for job in await _jobs(db_session, JobType.CAD_PDF_CONVERT) if job.id != ctx.convert.id
    ]
    assert reconvert.payload["ai_model"] == FABLE
    assert reconvert.idempotency_key.endswith(f":{FABLE}")


async def test_walls_corrector_verifier_carry_chosen_model(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    ctx = await _context(db_session, fake_storage, build_api, workspace_id)
    settings = _settings(ctx.project_id)
    walls = await _walls(db_session, ctx.convert)
    walls.payload = {**walls.payload, "ai_model": FABLE}
    await db_session.commit()
    await ai_loop.after_walls(db_session, walls, settings)
    await db_session.commit()
    [corrector] = await _reviews(db_session, "corrector")
    assert corrector.payload["model"] == FABLE
    corrector.status = JobStatus.CANCELLED  # идущая проверка не даёт поставить следующую
    await db_session.commit()
    ready = await _review(db_session, walls, "ready_for_human_review")
    await ai_loop.after_review(db_session, fake_storage, ready, settings)
    await db_session.commit()
    [verifier] = await _reviews(db_session, "verifier")
    assert verifier.payload["model"] == FABLE


async def test_chain_without_choice_uses_pilot_model(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    ctx = await _context(db_session, fake_storage, build_api, workspace_id)
    settings = _settings(ctx.project_id)
    await ai_loop.after_convert(db_session, ctx.convert, settings)
    walls = await _walls(db_session, ctx.convert)
    await ai_loop.after_walls(db_session, walls, settings)
    await db_session.commit()
    [style] = await _reviews(db_session, "style")
    assert style.payload["model"] == OPUS
    assert all(job.status is JobStatus.QUEUED for job in await _reviews(db_session, "style"))


async def test_walls_payload_inherits_model_of_convert(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
    tmp_path: Path,
) -> None:
    ctx = await _context(db_session, fake_storage, build_api, workspace_id)
    params = cad_walls.WallsParams(tmp_path / "run_walls.py", "s" * 64, "v1.0", "1")

    def payload_of() -> dict[str, object]:
        return cad_walls._walls_payload(
            ctx.convert,
            page_index=0,
            view=1,
            dxf_sha256="d" * 64,
            params=params,
            zones=cad_walls_zones.NO_ZONES,
        )

    assert "ai_model" not in payload_of()
    ctx.convert.payload = {**ctx.convert.payload, "ai_model": FABLE}
    assert payload_of()["ai_model"] == FABLE


@pytest.mark.parametrize("module", ["app.cad_worker", "app.services.cad", "app.contracts.cad"])
def test_module_imports_in_fresh_process(module: str) -> None:
    """Цикл импорта роняет исполнитель CAD только в чистом процессе (запуск `app.cad_worker`)."""
    process = multiprocessing.get_context("spawn").Process(
        target=importlib.import_module, args=(module,)
    )
    process.start()
    process.join(120)
    assert process.exitcode == 0, f"импорт {module} в чистом процессе упал"
