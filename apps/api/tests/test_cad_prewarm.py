"""Прогрев 3D из обзора проекта и CLI без базы и хранилища."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock, call

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import cli
from app.models import DocumentRevision, Job, Project
from app.services import cad_building_prebuild as prebuild
from app.services import cad_geometry_cache, cad_monolith, cad_sheet_building


async def _sheets(
    session: AsyncSession, project: Project
) -> AsyncIterator[tuple[Job, DocumentRevision, None]]:
    for index, mode in enumerate(["manual", *["auto_masks"] * 4]):
        yield Job(payload={"stage_mode": mode}), DocumentRevision(id=uuid.UUID(int=index)), None


@pytest.fixture
def read_json(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    read = AsyncMock(return_value=(b"{}", "etag"))
    monkeypatch.setattr(cad_monolith, "project_mask_sheets", _sheets)
    monkeypatch.setattr(cad_sheet_building, "read_json", read)
    monkeypatch.setattr(cad_sheet_building, "read", AsyncMock(side_effect=AssertionError))
    return read


async def test_prebuild_uses_json(monkeypatch: pytest.MonkeyPatch, read_json: AsyncMock) -> None:
    session, storage, project = AsyncMock(spec=AsyncSession), object(), Project()
    monkeypatch.setattr(prebuild, "get_session_factory", lambda: lambda: nullcontext(session))
    monkeypatch.setattr(prebuild, "get_object_storage", lambda: storage)
    monkeypatch.setattr(prebuild.projects, "get_project", AsyncMock(return_value=project))
    await prebuild._prepare(uuid.uuid4(), uuid.uuid4(), True)
    assert read_json.await_args_list == [
        call(session, storage, project, uuid.UUID(int=i)) for i in (1, 2, 3)
    ]


def test_disabled_cache_needs_no_services(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cad_geometry_cache, "enabled", lambda: False)
    monkeypatch.setattr(cli, "get_session_factory", Mock(side_effect=AssertionError))
    monkeypatch.setattr(cli, "get_object_storage", Mock(side_effect=AssertionError))
    assert cli.main(["prewarm-building-cache"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "cache_enabled": False,
        "warmed": 0,
        "failed": 0,
        "elapsed_ms": 0.0,
    }


@pytest.mark.parametrize(
    ("args", "projects", "revisions"),
    [([], 20, 3), (["--limit-projects", "1", "--limit-revisions", "2"], 1, 2)],
)
def test_cli_counts_attempts_and_logs_only_error_type(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    read_json: AsyncMock,
    args: list[str],
    projects: int,
    revisions: int,
) -> None:
    session, storage, project = AsyncMock(spec=AsyncSession), object(), Project()
    session.scalars.return_value = [project]
    monkeypatch.setattr(cad_geometry_cache, "enabled", lambda: True)
    monkeypatch.setattr(cli, "get_session_factory", lambda: lambda: nullcontext(session))
    monkeypatch.setattr(cli, "get_object_storage", lambda: storage)
    monkeypatch.setattr(cli, "dispose_engine", AsyncMock())
    read_json.side_effect = [ValueError("скрыто"), None, None]
    assert cli.main(["prewarm-building-cache", *args]) == 0
    query = select(Project).order_by(Project.created_at.desc()).limit(projects)
    assert session.scalars.await_args.args[0].compare(query)
    session.commit.assert_not_awaited()
    assert read_json.await_args_list == [
        call(session, storage, project, uuid.UUID(int=i)) for i in range(1, revisions + 1)
    ]
    captured = capsys.readouterr()
    assert captured.err.strip() == "ValueError"
    result = json.loads(captured.out)
    assert result.pop("elapsed_ms") >= 0
    assert result == {"cache_enabled": True, "warmed": revisions - 1, "failed": 1}
