"""Сохранённая сверка АР и КР, доступ к отчёту и безопасный Excel (ADR-0080)."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from types import ModuleType
from unittest.mock import Mock

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_clashes import (
    ClashHoldEntryRead,
    ClashInputSnapshotRead,
    ClashItemRead,
    ClashReportRead,
    ClashSeverity,
    ClashSkippedCheckRead,
    ClashSummaryRead,
    ClashType,
    HoldReason,
)
from app.domain import DocumentKind, Role
from app.models import Document, Project, Workspace
from app.services import cad_clash_report
from app.services.cad_clash_report_xlsx import build_clash_report_xlsx
from tests.conftest import FakeObjectStorage, clean_settings, make_context

_GET_PATHS = ("", "/html", "/xlsx", "/bcfzip")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _report(project_id: uuid.UUID) -> ClashReportRead:
    return ClashReportRead(
        project_id=project_id,
        computed_at=datetime.fromisoformat("2026-12-31T01:20:00+05:00"),
        inputs=ClashInputSnapshotRead(input_counts=[2, 0, 3]),
        summary=ClashSummaryRead(
            proven_floors=1,
            held_floors=1,
            confirmed=1,
            by_type={kind: 1 if kind == ClashType.AXIS_OFFSET else None for kind in ClashType},
            by_severity={ClashSeverity.MAJOR: 1},
        ),
        clashes=[
            ClashItemRead(
                clash_id="CL-0001",
                clash_fingerprint="a" * 24,
                clash_type=ClashType.AXIS_OFFSET,
                severity=ClashSeverity.MAJOR,
                floor_label="=SUM(A1:A2)",
                group_key="A",
                elevation_mm=-1250,
                axes_label="@SUM",
                ar_sheet_ref="+1+1",
                kr_sheet_ref="-1+1",
                cx_mm=100,
                cy_mm=200,
                measured_value=25,
                tolerance_value=10,
                area_m2=0.25,
                global_id_ar="0" + "A" * 21,
                description="\x00=cmd|calc",
                recommendation="Сверить\x0b оси",
            )
        ],
        holds=[
            ClashHoldEntryRead(
                floor_label="Этаж 2",
                group_key="B",
                elevation_mm=None,
                ar_sheet_ref="АР-2",
                kr_sheet_ref=None,
                reason=HoldReason.AXES_TOO_FEW,
                detail="=A1\x1f",
            )
        ],
        skipped_checks=[
            ClashSkippedCheckRead(
                floor_label="Этаж 1",
                group_key="A",
                elevation_mm=0,
                ar_sheet_ref="АР-1",
                kr_sheet_ref="КР-1",
                clash_type=ClashType.DOOR_OPENING_MISMATCH,
                detail="@SUM\x01",
            )
        ],
    )


def test_xlsx_layout_and_safe_text() -> None:
    report = _report(uuid.uuid4())
    data = build_clash_report_xlsx(report, project_label="=A2\x07")
    book = load_workbook(BytesIO(data))
    assert book.sheetnames == ["Коллизии АР-КР", "Не сверено (HOLD)", "Сводка и входы"]
    clashes, holds, summary = book.worksheets
    assert [cell.value for cell in clashes[1]] == [
        "ID",
        "Код типа",
        "Серьёзность",
        "Статус",
        "Этаж",
        "Отметка (м)",
        "Оси",
        "Лист АР",
        "Лист КР",
        "Отклонение",
        "Допуск",
        "Площадь (м²)",
        "GlobalId АР",
        "GlobalId КР",
        "Описание",
        "Рекомендация",
        "Решение",
        "Fingerprint",
    ]
    assert [cell.value for cell in clashes[2]] == [
        "CL-0001",
        "AXIS_OFFSET",
        "major",
        "confirmed",
        "=SUM(A1:A2)",
        -1.25,
        "@SUM",
        "+1+1",
        "-1+1",
        25,
        10,
        0.25,
        "0" + "A" * 21,
        None,
        "=cmd|calc",
        "Сверить оси",
        "draft",
        "a" * 24,
    ]
    assert [cell.value for cell in holds[2]] == [
        "Этаж 2",
        "B",
        "АР-2",
        None,
        "hold",
        None,
        "AXES_TOO_FEW",
        "=A1",
    ]
    assert [cell.value for cell in holds[3]][-3:] == [
        "DOOR_OPENING_MISMATCH",
        "SKIPPED_NO_INPUT",
        "@SUM",
    ]
    assert summary.cell(2, 2).value == "=A2"
    texts: list[str] = []
    for sheet in book.worksheets:
        assert sheet.freeze_panes == "A2"
        assert sheet.auto_filter.ref == sheet.dimensions
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    assert cell.data_type == "s"
                    assert ILLEGAL_CHARACTERS_RE.search(cell.value) is None
                    texts.append(cell.value.casefold())
    text = "\n".join(texts)
    assert str(report.project_id) not in text
    for word in ("вор", "цена", "стоимость", "расценк", "ставка", "price", "cost", "rate", "vor"):
        assert word not in text


def test_xlsx_summary_utc_and_unknown_counts() -> None:
    report = _report(uuid.uuid4())
    report.stale = True
    book = load_workbook(BytesIO(build_clash_report_xlsx(report)))
    cells = {str(key.value): value for key, value in book.worksheets[2].iter_rows(min_row=2)}
    assert cells["Проект"].value == "Проект"
    assert cells["stored_version"].value == 1
    assert cells["schema_version"].value == report.schema_version
    computed = cells["computed_at (UTC)"]
    assert computed.value == datetime(2026, 12, 30, 20, 20)
    assert computed.number_format == "dd.mm.yyyy hh:mm"
    assert cells["stale"].value is True
    assert cells["input_counts"].value == "2, 0, 3"
    assert cells["Подтверждено коллизий"].value == 1
    assert cells["Не сверено этажей"].value == 1
    assert cells["Тип · AXIS_OFFSET"].value == 1
    assert cells["Тип · DOOR_OPENING_MISMATCH"].value == "Не сверено"
    assert cells["Серьёзность · major"].value == 1
    assert "submission_ready=false" in str(cells["Назначение"].value)


def test_xlsx_without_verified_floors() -> None:
    report = _report(uuid.uuid4())
    report.clashes.clear()
    report.skipped_checks.clear()
    report.computed_at = None
    report.summary.proven_floors = 0
    report.summary.confirmed = None
    report.summary.by_type[ClashType.AXIS_OFFSET] = None
    report.summary.by_severity[ClashSeverity.MAJOR] = 0
    clashes, _, summary = load_workbook(BytesIO(build_clash_report_xlsx(report))).worksheets
    assert clashes.auto_filter.ref == "A1:R1"
    cells = {str(key.value): value.value for key, value in summary.iter_rows(min_row=2)}
    assert cells["Подтверждено коллизий"] == "Нет данных"
    assert cells["computed_at (UTC)"] is None


@pytest.fixture
async def project(db_session: AsyncSession, workspace_id: uuid.UUID) -> Project:
    result = Project(workspace_id=workspace_id, name="Имя для внутреннего использования")
    db_session.add(result)
    await db_session.commit()
    return result


@pytest.fixture
async def stored_report(
    db_session: AsyncSession, fake_storage: FakeObjectStorage, project: Project
) -> ClashReportRead:
    report = _report(project.id)
    report.computed_at = await cad_clash_report.current_moment(db_session)
    report.inputs.input_counts = await cad_clash_report.input_counts(db_session, project.id)
    await cad_clash_report.save(fake_storage, project, report)
    return report


def _url(project_id: uuid.UUID) -> str:
    return f"/api/v1/projects/{project_id}/cad/clashes"


async def _assert_denied(api: AsyncClient, url: str, status: int) -> None:
    for path in _GET_PATHS:
        response = await api.get(url + path, headers={"If-None-Match": "*"})
        assert response.status_code == status, path
    assert (await api.post(f"{url}/run")).status_code == status


async def test_clash_flag_and_access(
    build_api: Callable[..., AsyncClient],
    stored_report: ClashReportRead,
    second_workspace: Workspace,
) -> None:
    url = _url(stored_report.project_id)
    off = clean_settings(feature_flags="cad.export=true,cad.clashes=false")
    on = clean_settings(feature_flags="cad.export=true,cad.clashes=true")
    async with build_api(make_context(), settings=off) as api:
        await _assert_denied(api, url, 404)
    foreign = make_context(Role.ENGINEER, workspace_id=second_workspace.id)
    async with build_api(foreign, settings=on) as api:
        await _assert_denied(api, url, 404)
    restricted = replace(make_context(Role.ENGINEER), permissions=frozenset())
    async with build_api(restricted, settings=on) as api:
        await _assert_denied(api, url, 403)
    async with build_api() as api:
        await _assert_denied(api, url, 401)


async def test_no_report_and_run_stub(
    project: Project, build_api: Callable[..., AsyncClient], fake_storage: FakeObjectStorage
) -> None:
    url = _url(project.id)
    settings = clean_settings(feature_flags="cad.export=true,cad.clashes=true")
    async with build_api(make_context(Role.VIEWER), settings=settings) as api:
        assert (await api.post(f"{url}/run")).status_code == 403
        for path in _GET_PATHS:
            assert (await api.get(url + path)).status_code == 404, path
    async with build_api(make_context(Role.ENGINEER), settings=settings) as api:
        response = await api.post(f"{url}/run")
        assert response.status_code == 202
        assert response.json() == {"project_id": str(project.id), "accepted": True, "queued": False}
        assert (await api.get(url)).status_code == 404
    assert not fake_storage.objects


async def test_report_revalidation_and_export(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    project: Project,
    stored_report: ClashReportRead,
) -> None:
    url = _url(project.id)
    settings = clean_settings(feature_flags="cad.export=true,cad.clashes=true")
    async with build_api(make_context(Role.VIEWER), settings=settings) as api:
        response = await api.get(url)
        assert response.status_code == 200
        assert ClashReportRead.model_validate_json(response.content) == stored_report
        assert response.headers["cache-control"] == "private, no-cache"
        etag = response.headers["etag"]
        for tag in (etag, f'"other", W/{etag}', "*"):
            cached = await api.get(url, headers={"If-None-Match": tag})
            assert cached.status_code == 304 and not cached.content
            assert cached.headers["etag"] == etag
            assert cached.headers["cache-control"] == response.headers["cache-control"]

        file = await api.get(f"{url}/xlsx")
        assert file.status_code == 200
        assert file.headers["content-type"] == _XLSX
        assert file.headers["content-disposition"] == 'attachment; filename="clashes.xlsx"'
        assert file.headers["cache-control"] == "private, no-store"
        assert file.headers["x-content-type-options"] == "nosniff"
        book = load_workbook(BytesIO(file.content))
        assert book.worksheets[0].cell(2, 1).value == stored_report.clashes[0].clash_id
        assert book.worksheets[2].cell(2, 2).value == "Проект"

        db_session.add(
            Document(project_id=project.id, display_name="АР", document_kind=DocumentKind.PDF)
        )
        await db_session.commit()
        changed = await api.get(url, headers={"If-None-Match": etag})
        assert changed.status_code == 200 and changed.json()["stale"] is True
        assert changed.headers["etag"] != etag


async def test_html_and_bcf_attachments(
    build_api: Callable[..., AsyncClient],
    stored_report: ClashReportRead,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяем передачу сохранённого отчёта и HTTP-заголовки независимо от сборщиков."""
    url = _url(stored_report.project_id)
    settings = clean_settings(feature_flags="cad.clashes=true")
    formats = (
        ("html", "render_clash_report_html", "html", "text/html; charset=utf-8", "<p>Отчёт</p>"),
        ("bcf", "build_clash_report_bcfzip", "bcfzip", "application/octet-stream", b"PK"),
    )
    async with build_api(make_context(Role.VIEWER), settings=settings) as api:
        for suffix, function, extension, mime, content in formats:
            module = ModuleType(f"app.services.cad_clash_report_{suffix}")
            render = Mock(return_value=content)
            monkeypatch.setattr(module, function, render, raising=False)
            monkeypatch.setitem(sys.modules, module.__name__, module)
            response = await api.get(f"{url}/{extension}")
            assert response.status_code == 200
            render.assert_called_once_with(stored_report)
            assert response.content == (content.encode() if isinstance(content, str) else content)
            assert response.headers["content-type"] == mime
            assert response.headers["x-content-type-options"] == "nosniff"
            disposition = f'attachment; filename="clashes.{extension}"'
            assert response.headers["content-disposition"] == disposition
