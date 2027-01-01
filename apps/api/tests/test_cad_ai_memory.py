"""Тесты изоляции памяти ИИ-обводки между проектами."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_mock_engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_convert_hints import CadHatchClass
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.models import CadRemark, CadReviewMemory, CadStyleMemory, Job
from app.services import ai_loop, cad_walls
from app.services import cad as cad_service
from app.services.cad_ai_memory import (
    build_review_lesson_upsert_stmt,
    build_style_upsert_stmt,
    extract_hatch_signatures,
    fetch_relevant_lessons,
    hatch_signature_key,
    lookup_style_classes,
    make_lesson_key,
    match_style_classes_from_rows,
    record_lessons_from_remarks,
)
from app.storage.base import ObjectNotFoundError, ObjectStorage

_SIGNATURES_SCHEMA = "quantor.cad_hatch_signatures.v1"


def _make_style_row(
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    signature_key: str,
    class_name: str,
    confirmations: int = 1,
    verified: bool = False,
) -> CadStyleMemory:
    return CadStyleMemory(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        signature_key=signature_key,
        class_name=class_name,
        hatch_class_json={
            "color": [0.1, 0.2, 0.3],
            "pen_pt": 0.25,
            "angle_deg": 45.0,
            "pitch_pt": 3.5,
            "class": class_name,
        },
        confirmations=confirmations,
        verified=verified,
    )


def _sample_hatch(
    sig_id: str,
    *,
    color: list[float] | None = None,
    pen_pt: float = 0.25,
    angle_deg: float = 45.0,
    pitch_pt: float = 3.5,
) -> dict[str, object]:
    return {
        "id": sig_id,
        "kind": "hatch",
        "color": color if color is not None else [0.1, 0.2, 0.3],
        "pen_pt": pen_pt,
        "angle_deg": angle_deg,
        "pitch_pt": pitch_pt,
    }


def test_hatch_signature_key_stable_and_rounded() -> None:
    key_a = hatch_signature_key([0.1004, 0.2001, 0.2999], 0.2504, 45.04, 3.504)
    key_b = hatch_signature_key([0.1, 0.2, 0.3], 0.25, 45.0, 3.5)
    assert key_a == key_b
    assert len(key_a) == 64

    key_diff = hatch_signature_key([0.1, 0.2, 0.3], 0.25, 45.2, 3.5)
    assert key_diff != key_a

    with pytest.raises(ValueError, match="3"):
        hatch_signature_key([0.1, 0.2], 0.25, 45.0, 3.5)


def test_extract_hatch_signatures_filters_invalid() -> None:
    raw: dict[str, object] = {
        "schema": _SIGNATURES_SCHEMA,
        "signatures": [
            _sample_hatch("h-1"),
            {"id": "s-1", "kind": "solid", "color": [0.1, 0.2, 0.3], "pen_pt": 0.2},
            {
                "id": "",
                "kind": "hatch",
                "color": [0.1, 0.2, 0.3],
                "pen_pt": 0.2,
                "angle_deg": 45.0,
                "pitch_pt": 3.0,
            },
            {
                "id": "h-bad-color",
                "kind": "hatch",
                "color": [0.1, 0.2],
                "pen_pt": 0.2,
                "angle_deg": 45.0,
                "pitch_pt": 3.0,
            },
            {
                "id": "h-bad-angle",
                "kind": "hatch",
                "color": [0.1, 0.2, 0.3],
                "pen_pt": 0.2,
                "angle_deg": 180.0,
                "pitch_pt": 3.0,
            },
            {
                "id": "h-bad-pen",
                "kind": "hatch",
                "color": [0.1, 0.2, 0.3],
                "pen_pt": 0.0,
                "angle_deg": 45.0,
                "pitch_pt": 3.0,
            },
            {
                "id": "h-bad-bool",
                "kind": "hatch",
                "color": [0.1, 0.2, 0.3],
                "pen_pt": True,
                "angle_deg": 45.0,
                "pitch_pt": 3.0,
            },
        ],
    }
    extracted = extract_hatch_signatures(raw)
    assert len(extracted) == 1
    sig_key, sig_id, item = extracted[0]
    assert sig_id == "h-1"
    assert sig_key == hatch_signature_key([0.1, 0.2, 0.3], 0.25, 45.0, 3.5)
    assert item["pen_pt"] == 0.25


def test_extract_hatch_signatures_rejects_bad_schema_and_deduplicates_id() -> None:
    assert extract_hatch_signatures({"signatures": [_sample_hatch("h-1")]}) == []
    assert (
        extract_hatch_signatures(
            {"schema": "quantor.cad_hatch_signatures.v2", "signatures": [_sample_hatch("h-1")]}
        )
        == []
    )

    extracted = extract_hatch_signatures(
        {
            "schema": _SIGNATURES_SCHEMA,
            "signatures": [
                _sample_hatch("h-dup", angle_deg=45.0),
                _sample_hatch("h-dup", angle_deg=135.0),
                _sample_hatch("h-2", angle_deg=90.0),
            ],
        }
    )
    assert [(sig_id, item["angle_deg"]) for _, sig_id, item in extracted] == [
        ("h-dup", 45.0),
        ("h-2", 90.0),
    ]


def test_match_prefers_same_project_over_other_projects() -> None:
    ws_id = uuid.uuid4()
    own_proj = uuid.uuid4()
    other_proj = uuid.uuid4()

    extracted = extract_hatch_signatures(
        {"schema": _SIGNATURES_SCHEMA, "signatures": [_sample_hatch("sheet-sig-1")]}
    )
    sig_key = extracted[0][0]

    rows = [
        _make_style_row(
            workspace_id=ws_id,
            project_id=other_proj,
            signature_key=sig_key,
            class_name="monolith",
            confirmations=5,
            verified=True,
        ),
        _make_style_row(
            workspace_id=ws_id,
            project_id=own_proj,
            signature_key=sig_key,
            class_name="masonry",
            confirmations=1,
            verified=False,
        ),
    ]
    matched, fully_covered = match_style_classes_from_rows(extracted, rows, project_id=own_proj)
    assert fully_covered is True
    assert len(matched) == 1
    assert matched[0].class_ == "masonry"
    assert matched[0].signature_id == "sheet-sig-1"


def test_match_excludes_other_projects_even_if_verified() -> None:
    ws_id = uuid.uuid4()
    own_proj = uuid.uuid4()
    other_proj_1 = uuid.uuid4()
    other_proj_2 = uuid.uuid4()

    extracted = extract_hatch_signatures(
        {
            "schema": _SIGNATURES_SCHEMA,
            "signatures": [
                _sample_hatch("sig-verified", angle_deg=45.0),
                _sample_hatch("sig-unverified-many", angle_deg=135.0),
            ],
        }
    )
    key_verified, key_unverified = extracted[0][0], extracted[1][0]

    rows = [
        _make_style_row(
            workspace_id=ws_id,
            project_id=other_proj_1,
            signature_key=key_verified,
            class_name="monolith",
            confirmations=1,
            verified=True,
        ),
        _make_style_row(
            workspace_id=ws_id,
            project_id=other_proj_2,
            signature_key=key_unverified,
            class_name="masonry",
            confirmations=5,
            verified=False,
        ),
    ]
    matched, fully_covered = match_style_classes_from_rows(extracted, rows, project_id=own_proj)
    assert fully_covered is False
    assert matched == []


def test_match_skips_cross_project_conflict() -> None:
    ws_id = uuid.uuid4()
    own_proj = uuid.uuid4()
    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()

    extracted = extract_hatch_signatures(
        {"schema": _SIGNATURES_SCHEMA, "signatures": [_sample_hatch("sig-conflict")]}
    )
    sig_key = extracted[0][0]

    rows = [
        _make_style_row(
            workspace_id=ws_id,
            project_id=proj_a,
            signature_key=sig_key,
            class_name="monolith",
            confirmations=3,
            verified=True,
        ),
        _make_style_row(
            workspace_id=ws_id,
            project_id=proj_b,
            signature_key=sig_key,
            class_name="masonry",
            confirmations=2,
            verified=True,
        ),
    ]
    matched, fully_covered = match_style_classes_from_rows(extracted, rows, project_id=own_proj)
    assert matched == []
    assert fully_covered is False


def test_match_skips_unverified_other_project_row_even_with_confirmations() -> None:
    ws_id = uuid.uuid4()
    own_proj = uuid.uuid4()
    other_proj = uuid.uuid4()

    extracted = extract_hatch_signatures(
        {"schema": _SIGNATURES_SCHEMA, "signatures": [_sample_hatch("sig-single")]}
    )
    sig_key = extracted[0][0]

    rows = [
        _make_style_row(
            workspace_id=ws_id,
            project_id=other_proj,
            signature_key=sig_key,
            class_name="masonry",
            confirmations=3,
            verified=False,
        ),
    ]
    matched, fully_covered = match_style_classes_from_rows(extracted, rows, project_id=own_proj)
    assert matched == []
    assert fully_covered is False


def test_match_fully_covered_false_on_partial_or_empty() -> None:
    ws_id = uuid.uuid4()
    own_proj = uuid.uuid4()

    matched_empty, covered_empty = match_style_classes_from_rows([], [], project_id=own_proj)
    assert matched_empty == []
    assert covered_empty is False

    extracted = extract_hatch_signatures(
        {
            "schema": _SIGNATURES_SCHEMA,
            "signatures": [
                _sample_hatch("sig-1", angle_deg=45.0),
                _sample_hatch("sig-2", angle_deg=90.0),
            ],
        }
    )
    rows = [
        _make_style_row(
            workspace_id=ws_id,
            project_id=own_proj,
            signature_key=extracted[0][0],
            class_name="monolith",
        )
    ]
    matched, fully_covered = match_style_classes_from_rows(extracted, rows, project_id=own_proj)
    assert len(matched) == 1
    assert matched[0].signature_id == "sig-1"
    assert fully_covered is False


def test_make_lesson_key_normalizes_whitespace_and_case() -> None:
    key_1 = make_lesson_key("missing_wall", "  Стена   из ГАЗОБЕТОНА\n\tпропущена  ")
    key_2 = make_lesson_key("missing_wall", "стена из газобетона пропущена")
    assert key_1 == key_2
    assert len(key_1) == 64

    key_other_type = make_lesson_key("false_wall", "стена из газобетона пропущена")
    assert key_other_type != key_1


def _make_hatch_class(
    sig_id: str,
    class_name: str,
    *,
    angle_deg: float = 45.0,
) -> CadHatchClass:
    return CadHatchClass.model_validate(
        {
            "signature_id": sig_id,
            "color": [0.1, 0.2, 0.3],
            "pen_pt": 0.25,
            "angle_deg": angle_deg,
            "pitch_pt": 3.5,
            "class": class_name,
        }
    )


def test_merge_style_memory_views_multi_view_and_conflict() -> None:
    cls_monolith_v0 = _make_hatch_class("v0-h1", "monolith", angle_deg=45.0)
    cls_monolith_v1 = _make_hatch_class("v1-h1", "monolith", angle_deg=45.0)
    cls_masonry_v1 = _make_hatch_class("v1-h2", "masonry", angle_deg=135.0)

    merged = ai_loop.merge_style_memory_views(
        [
            ([cls_monolith_v0], True),
            ([cls_monolith_v1, cls_masonry_v1], True),
        ]
    )
    assert merged is not None
    assert [(c.angle_deg, c.class_) for c in merged] == [
        (45.0, "monolith"),
        (135.0, "masonry"),
    ]

    # Неполное покрытие хотя бы одного вида -> None.
    assert (
        ai_loop.merge_style_memory_views(
            [
                ([cls_monolith_v0], True),
                ([cls_masonry_v1], False),
            ]
        )
        is None
    )

    # Конфликт классов между видами по одному каноническому ключу -> None.
    cls_conflict_v1 = _make_hatch_class("v1-h1", "masonry", angle_deg=45.0)
    assert (
        ai_loop.merge_style_memory_views(
            [
                ([cls_monolith_v0], True),
                ([cls_conflict_v1], True),
            ]
        )
        is None
    )


class _StubSession:
    """Минимальный async-заменитель AsyncSession для проверки ветки `_after_walls_impl`."""

    @asynccontextmanager
    async def begin_nested(self) -> AsyncIterator[None]:
        yield

    async def refresh(self, instance: object, *, with_for_update: bool = False) -> None:
        _ = (instance, with_for_update)


@pytest.mark.asyncio
async def test_after_walls_impl_skips_corrector_when_page_in_style_memory_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    convert = Job(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=project_id,
        job_type=JobType.CAD_PDF_CONVERT,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={
            "params": {"pages": [0]},
            ai_loop.LOOP_KEY: {"style_memory_pages": [0]},
        },
    )
    walls = Job(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=project_id,
        job_type=JobType.CAD_WALLS,
        status=JobStatus.SUCCEEDED,
        payload={"parent_job_id": str(convert.id), "page_index": 0, "view": 0},
    )
    settings = Settings(
        cad_ai_loop=json.dumps(
            {
                "project_id": str(project_id),
                "sources": {"pz": "/var/quantor/pz.md"},
            }
        )
    )

    async def _fake_walls_context(session: AsyncSession, job: Job) -> tuple[Job, int, int]:
        _ = (session, job)
        return convert, 0, 0

    corrector_called = False

    async def _fake_start_corrector(*args: object, **kwargs: object) -> None:
        nonlocal corrector_called
        _ = (args, kwargs)
        corrector_called = True

    style_jobs_called = False

    async def _fake_style_jobs(*args: object, **kwargs: object) -> list[Job]:
        nonlocal style_jobs_called
        _ = (args, kwargs)
        style_jobs_called = True
        return []

    monkeypatch.setattr(ai_loop, "_walls_context", _fake_walls_context)
    monkeypatch.setattr(ai_loop, "_start_corrector", _fake_start_corrector)
    monkeypatch.setattr(ai_loop, "_style_jobs", _fake_style_jobs)

    session = cast(AsyncSession, _StubSession())
    await ai_loop._after_walls_impl(session, walls, settings)
    assert corrector_called is False
    assert style_jobs_called is False


def test_build_style_upsert_stmt_compiles_for_postgresql() -> None:
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    job_id = uuid.uuid4()
    item = _make_hatch_class("h-1", "masonry")
    pg_dialect = create_mock_engine(
        "postgresql://", executor=lambda *_args, **_kwargs: None
    ).dialect

    stmt_unverified = build_style_upsert_stmt(
        workspace_id=ws_id,
        project_id=proj_id,
        item=item,
        source_job_id=job_id,
        verified=False,
    )
    sql_unverified = str(stmt_unverified.compile(dialect=pg_dialect))
    assert "ON CONFLICT ON CONSTRAINT uq_cad_style_memory_ws_proj_sig DO UPDATE" in sql_unverified
    assert "CASE WHEN" in sql_unverified
    assert "cad_style_memory.verified IS true" in sql_unverified
    # Неподтверждённый upsert никогда не увеличивает confirmations.
    assert "cad_style_memory.confirmations +" not in sql_unverified
    # source_job_id защищён от перезаписи, если строка уже verified.
    assert (
        "source_job_id = CASE WHEN (cad_style_memory.verified IS true) "
        "THEN cad_style_memory.source_job_id" in sql_unverified
    )

    stmt_verified = build_style_upsert_stmt(
        workspace_id=ws_id,
        project_id=proj_id,
        item=item,
        source_job_id=job_id,
        verified=True,
    )
    sql_verified = str(stmt_verified.compile(dialect=pg_dialect))
    assert "ON CONFLICT ON CONSTRAINT uq_cad_style_memory_ws_proj_sig DO UPDATE" in sql_verified
    assert "CASE WHEN" in sql_verified
    assert "cad_style_memory.source_job_id =" in sql_verified
    assert "cad_style_memory.confirmations + " in sql_verified

    stmt_verified_no_source = build_style_upsert_stmt(
        workspace_id=ws_id,
        project_id=proj_id,
        item=item,
        source_job_id=None,
        verified=True,
    )
    sql_verified_no_source = str(stmt_verified_no_source.compile(dialect=pg_dialect))
    assert "cad_style_memory.confirmations +" not in sql_verified_no_source


def test_build_review_lesson_upsert_stmt_idempotent_and_project_scoped() -> None:
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    remark = CadRemark(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        job_id=uuid.uuid4(),
        attempt=1,
        page_index=0,
        view=0,
        remark_key="rem-1",
        type="missing_wall",
        comment="Пропущена перегородка санузла",
        status="resolved",
        bbox_x0=0.0,
        bbox_y0=0.0,
        bbox_x1=10.0,
        bbox_y1=10.0,
        created_by=ai_loop.SYSTEM_USER,
    )
    pg_dialect = create_mock_engine(
        "postgresql://", executor=lambda *_args, **_kwargs: None
    ).dialect

    stmt = build_review_lesson_upsert_stmt(
        workspace_id=ws_id,
        project_id=proj_id,
        remark=remark,
        lesson_text=remark.comment,
        outcome="confirmed",
    )
    sql = str(stmt.compile(dialect=pg_dialect))
    assert "ON CONFLICT ON CONSTRAINT uq_cad_review_memory_ws_key DO UPDATE" in sql
    assert "cad_review_memory.source_remark_id =" in sql
    assert "THEN cad_review_memory.occurrences ELSE cad_review_memory.occurrences +" in sql
    assert "WHERE cad_review_memory.project_id =" in sql
    assert "project_id =" not in sql.split("DO UPDATE SET")[1].split(" WHERE")[0]

    other_id = uuid.uuid4()
    other_remark = CadRemark(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=other_id,
        type=remark.type,
        comment=remark.comment,
    )
    other_stmt = build_review_lesson_upsert_stmt(
        workspace_id=ws_id,
        project_id=other_id,
        remark=other_remark,
        lesson_text=other_remark.comment,
    )
    params = stmt.compile(dialect=pg_dialect).params
    other_params = other_stmt.compile(dialect=pg_dialect).params
    assert params is not None and other_params is not None
    key = params["lesson_key"]
    assert key == f"{proj_id}:{make_lesson_key(remark.type, remark.comment)}"
    assert other_params["lesson_key"] != key


@pytest.mark.asyncio
async def test_memory_queries_restrict_workspace_and_project_before_limit() -> None:
    ws_id, project_id = uuid.uuid4(), uuid.uuid4()
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    await lookup_style_classes(
        session,
        workspace_id=ws_id,
        project_id=project_id,
        raw_signatures={"schema": _SIGNATURES_SCHEMA, "signatures": [_sample_hatch("h-1")]},
    )
    style_query = session.scalars.call_args.args[0]
    assert "cad_style_memory.workspace_id =" in str(style_query.whereclause)
    assert "cad_style_memory.project_id =" in str(style_query.whereclause)

    def lesson(pid: uuid.UUID | None) -> CadReviewMemory:
        return CadReviewMemory(
            workspace_id=ws_id,
            project_id=pid,
            lesson_key=f"{pid}:test",
            lesson_text=str(pid),
            remark_type="missing_wall",
            outcome="confirmed",
            occurrences=1,
        )

    legacy = lesson(project_id)
    legacy.lesson_text = "Старый текст другого проекта"
    legacy.lesson_key = make_lesson_key(legacy.remark_type, legacy.lesson_text)
    session.scalars.return_value = [lesson(uuid.uuid4()), lesson(None), legacy, lesson(project_id)]
    lessons = await fetch_relevant_lessons(session, workspace_id=ws_id, project_id=project_id)
    query = session.scalars.call_args.args[0]
    assert "cad_review_memory.workspace_id =" in str(query.whereclause)
    assert "cad_review_memory.project_id =" in str(query.whereclause)
    assert f"{project_id}:" in query.compile().params.values()
    assert [row["lesson"] for row in lessons] == [str(project_id)]
    assert lessons[0]["same_project"] is True


@pytest.mark.asyncio
async def test_lessons_skip_missing_project_and_foreign_remarks() -> None:
    ws_id, project_id = uuid.uuid4(), uuid.uuid4()
    session = AsyncMock(spec=AsyncSession)
    remark = CadRemark(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=project_id,
        type="missing_wall",
        comment="Пропущена перегородка",
    )
    assert await fetch_relevant_lessons(session, workspace_id=ws_id, project_id=None) == []
    session.scalars.assert_not_awaited()
    for ws, pid in [(ws_id, None), (ws_id, uuid.uuid4()), (uuid.uuid4(), project_id)]:
        count = await record_lessons_from_remarks(
            session, workspace_id=ws, project_id=pid, remarks=[remark]
        )
        assert count == 0
    session.execute.assert_not_awaited()
    count = await record_lessons_from_remarks(
        session, workspace_id=ws_id, project_id=project_id, remarks=[remark]
    )
    assert count == 1
    session.execute.assert_awaited_once()


class _NotFoundStorage:
    """Хранилище-заглушка, бросающее ObjectNotFoundError при чтении артефакта."""

    def __init__(self) -> None:
        self.requested_keys: list[str] = []

    def iter_stream(self, key: str) -> AsyncIterator[bytes]:
        self.requested_keys.append(key)

        async def _gen() -> AsyncIterator[bytes]:
            if key:
                raise ObjectNotFoundError(key)
            yield b""

        return _gen()


@pytest.mark.asyncio
async def test_after_convert_handles_object_not_found_and_falls_back_to_style(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    folder = cad_service.view_folder(0, 0)
    convert = Job(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=project_id,
        job_type=JobType.CAD_PDF_CONVERT,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={
            "revision_id": str(uuid.uuid4()),
            "params": {"pages": [0]},
            "cad_result": {
                "attempt": 1,
                "pages": [{"index": 0, "views": [{"view": 0}]}],
                "artifacts": [
                    {
                        "name": f"{folder}/plan_candidates.dxf",
                        "key": f"cad/{folder}/plan_candidates.dxf",
                        "sha256": "a" * 64,
                    },
                    {
                        "name": f"{folder}/hatch_signatures.json",
                        "key": f"cad/{folder}/hatch_signatures.json",
                        "sha256": "b" * 64,
                    },
                ],
            },
        },
    )
    settings = Settings(
        cad_ai_loop=json.dumps(
            {
                "project_id": str(project_id),
                "sources": {"pz": "/var/quantor/pz.md"},
            }
        )
    )

    async def _fake_not_plan_pages(session: AsyncSession, job: Job) -> set[int]:
        _ = (session, job)
        return set()

    enqueued_views: list[tuple[int, int]] = []

    async def _fake_enqueue_style(
        session: AsyncSession,
        job: Job,
        pilot: object,
        page_index: int,
        view: int,
    ) -> Job:
        _ = (session, job, pilot)
        enqueued_views.append((page_index, view))
        return convert

    monkeypatch.setattr(cad_walls, "_not_plan_pages", _fake_not_plan_pages)
    monkeypatch.setattr(ai_loop, "_enqueue_style", _fake_enqueue_style)

    session = cast(AsyncSession, _StubSession())
    stub_storage = _NotFoundStorage()
    storage = cast(ObjectStorage, stub_storage)
    await ai_loop.after_convert(session, convert, settings, storage)
    assert stub_storage.requested_keys == [f"cad/{folder}/hatch_signatures.json"]
    assert enqueued_views == [(0, 0)]


def test_filter_remarks_for_memory_excludes_open_system_remarks() -> None:
    human_id = uuid.uuid4()
    job_id = uuid.uuid4()

    def _remark(key: str, *, status: str, created_by: uuid.UUID | None) -> CadRemark:
        return CadRemark(
            id=uuid.uuid4(),
            job_id=job_id,
            attempt=1,
            page_index=0,
            view=0,
            remark_key=key,
            type="missing_wall",
            comment="Достаточно длинный текст замечания",
            status=status,
            bbox_x0=0.0,
            bbox_y0=0.0,
            bbox_x1=10.0,
            bbox_y1=10.0,
            created_by=created_by,
        )

    remarks = [
        _remark("open-system", status="open", created_by=ai_loop.SYSTEM_USER),
        _remark("open-none", status="open", created_by=None),
        _remark("resolved-system", status="resolved", created_by=ai_loop.SYSTEM_USER),
        _remark("open-human", status="open", created_by=human_id),
        _remark("resolved-human", status="resolved", created_by=human_id),
    ]
    filtered = ai_loop.filter_remarks_for_memory(remarks)
    assert [r.remark_key for r in filtered] == [
        "resolved-system",
        "open-human",
        "resolved-human",
    ]
