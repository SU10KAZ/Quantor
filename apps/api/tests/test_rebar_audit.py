"""Пилот армирования. Флаг и проект проверяются раньше запуска исполнителя."""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from collections.abc import Callable, Iterator
from functools import partial
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.rebar_audit import LEGAL_DISCLAIMER, RebarAuditModeBRequest, RebarAuditResponse
from app.core.config import REPO_ROOT
from app.core.features import REGISTRY
from app.domain import Role
from app.errors import DomainError, ErrorCode
from app.models import CalcExpectedQuantity, Measurement, Workspace
from app.services import projects as projects_service
from app.services import rebar_audit
from tests.conftest import clean_settings, make_context

_FLAG = "cad.rebar_audit"
_CSV = "element_id,x,y,area_m2,mx,my,mxy\nКЭ1,0,0,2.5,40,2,0\n"
_SLAB = {"h_mm": 200, "a_mm": 35, "concrete_grade": "B30", "steel_grade": "A500C"}
_COMMON = {
    "provenance": {"revision_id": "r1", "masks_job_id": "j1", "slab_global_id": "s1"},
    "slab": _SLAB,
    "provided_rebar": {"x_top": 800, "y_top": 800, "x_bot": 800, "y_bot": 800},
}
_METADATA = {
    "software": "LIRA-SAPR",
    "software_version": "2025.1",
    "moment_unit": "kNm/m",
    "coord_unit": "m",
    "sign_convention": "Растяжение снизу положительно",
    "local_axes": "X вправо, Y вверх",
    "load_combination": "РСУ1",
    "includes_gamma_f": True,
}
_UNFACTORED = {**_METADATA, "includes_gamma_f": False}
_MODE_B = {
    **_COMMON,
    "metadata": _METADATA,
    "file_format": "csv",
    "table_text": _CSV,
}
_MODE_A = {
    **_COMMON,
    "plate": {
        "mesh": {"lx_m": 6, "ly_m": 6, "nx": 5, "ny": 5},
        "span_l_m": 6,
        "boundary": "simple",
        "thickness_m": 0.2,
        "e_modulus_kpa": 30000000,
        "nu": 0.2,
        "load_q_kpa": 10,
        "supports": [{"support_id": "w", "kind": "wall", "segment_or_polygon_m": [[0, 0], [6, 0]]}],
    },
}
_MODES = [("mode-a", _MODE_A), ("mode-b", _MODE_B)]


def test_rebar_audit_is_a_workspace_pilot() -> None:
    flag = REGISTRY[_FLAG]
    assert not flag.default
    assert flag.admin_editable and flag.workspace_scoped


@pytest.fixture
async def project_id(db_session: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID:
    project = await projects_service.create_project(
        db_session, workspace_id=workspace_id, name="Аудит плиты"
    )
    await db_session.commit()
    return project.id


@pytest.fixture
def worker_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    # API не зависит от пакета tools. В тесте поднимаем реальную локальную службу.
    monkeypatch.syspath_prepend(str(REPO_ROOT))
    from tools.ifc_structural.worker_http import create_worker_server

    with create_worker_server(port=0) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


async def test_disabled_before_worker(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = AsyncMock()
    monkeypatch.setattr(rebar_audit, "run_audit", worker)
    context = make_context(Role.ENGINEER, workspace_id=workspace_id)
    async with build_api(context, settings=clean_settings()) as client:
        for mode, body in _MODES:
            response = await client.post(
                f"/api/v1/projects/{project_id}/rebar-audit/{mode}", json=body
            )
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == ErrorCode.FEATURE_DISABLED.value
    worker.assert_not_called()


async def test_unknown_and_foreign_project_before_worker(
    db_session: AsyncSession,
    second_workspace: Workspace,
    workspace_id: uuid.UUID,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    foreign = await projects_service.create_project(
        db_session, workspace_id=second_workspace.id, name="Чужая плита"
    )
    await db_session.commit()
    worker = AsyncMock()
    monkeypatch.setattr(rebar_audit, "run_audit", worker)
    context = make_context(Role.ENGINEER, workspace_id=workspace_id)
    settings = clean_settings(feature_flags=f"{_FLAG}=true")
    async with build_api(context, settings=settings) as client:
        for project_id in (foreign.id, uuid.uuid4()):
            for mode, body in _MODES:
                response = await client.post(
                    f"/api/v1/projects/{project_id}/rebar-audit/{mode}", json=body
                )
                assert response.status_code == 404
                assert response.json()["detail"]["code"] == ErrorCode.NOT_FOUND.value
    worker.assert_not_called()


async def test_no_worker_configured(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    build_api: Callable[..., AsyncClient],
) -> None:
    settings = clean_settings(feature_flags=f"{_FLAG}=true", cad_rebar_audit_worker_url="  ")
    context = make_context(Role.ENGINEER, workspace_id=workspace_id)
    async with build_api(context, settings=settings) as client:
        for mode, body in _MODES:
            response = await client.post(
                f"/api/v1/projects/{project_id}/rebar-audit/{mode}", json=body
            )
            assert response.status_code == 503
            assert response.json()["detail"]["message"] == "Исполнитель расчёта плит не подключён"


@pytest.mark.parametrize(
    "changes",
    [
        {"metadata": _UNFACTORED},
        {"metadata": _UNFACTORED, "apply_gamma_f": 0.9},
        {"metadata": _UNFACTORED, "apply_gamma_f": 2.1},
        {"apply_gamma_f": 1.2},
        {"slab": {**_SLAB, "gamma_b": 1.1}},
    ],
)
async def test_invalid_coefficients_before_worker(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, object],
) -> None:
    worker = AsyncMock()
    monkeypatch.setattr(rebar_audit, "run_audit", worker)
    settings = clean_settings(feature_flags=f"{_FLAG}=true")
    context = make_context(Role.ENGINEER, workspace_id=workspace_id)
    async with build_api(context, settings=settings) as client:
        response = await client.post(
            f"/api/v1/projects/{project_id}/rebar-audit/mode-b", json={**_MODE_B, **changes}
        )
    assert response.status_code == 422
    worker.assert_not_called()


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({}, 0),
        ({"metadata": _UNFACTORED, "apply_gamma_f": 1.2}, 0),
        ({"table_text": _CSV.replace("КЭ1", "=CMD")}, 1),
    ],
)
async def test_import_is_stateless(
    db_session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    build_api: Callable[..., AsyncClient],
    changes: dict[str, object],
    code: int,
    worker_url: str,
) -> None:
    context = make_context(Role.ENGINEER, workspace_id=workspace_id)
    settings = clean_settings(feature_flags=f"{_FLAG}=true", cad_rebar_audit_worker_url=worker_url)
    async with build_api(context, settings=settings) as client:
        response = await client.post(
            f"/api/v1/projects/{project_id}/rebar-audit/mode-b", json={**_MODE_B, **changes}
        )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["worker_exit_code"] == code
    assert report["submission_ready"] is False
    assert report["legal_disclaimer"] == LEGAL_DISCLAIMER
    assert report["applied_gamma_f"] == changes.get("apply_gamma_f", 1.0)
    assert report["applied_gamma_b"] == 0.9
    assert report["applied_a_mm"] == 35
    assert report["not_checked_scope_note"].strip()
    if code:
        assert report["status"] == "IMPORT_REJECTED"
        assert report["summary"]["counts"]["green"] == 0
        assert not report["cells"]
    else:
        assert report["source_sha256"] == hashlib.sha256(_CSV.encode()).hexdigest()
        assert report["summary"]["counts"]["green"] == 4
        assert len(report["cells"]) == 4
    await db_session.flush()
    assert await db_session.scalar(select(func.count()).select_from(Measurement)) == 0
    assert await db_session.scalar(select(func.count()).select_from(CalcExpectedQuantity)) == 0


@pytest.mark.parametrize("field", ["table_path", "table_base64", "submission_ready", "plate"])
def test_forbid_extra_input(field: str) -> None:
    with pytest.raises(ValidationError):
        RebarAuditModeBRequest.model_validate({**_MODE_B, field: "forbidden"})


async def test_reject_tampered_report(worker_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    body = RebarAuditModeBRequest.model_validate(_MODE_B)
    settings = clean_settings(cad_rebar_audit_worker_url=worker_url)
    result = await rebar_audit.run_audit(body, settings)
    report = result.model_dump()
    for value in (True, 0, None):
        with pytest.raises(ValidationError):
            RebarAuditResponse.model_validate({**report, "submission_ready": value})
    with pytest.raises(ValidationError):
        RebarAuditResponse.model_validate({**report, "legal_disclaimer": LEGAL_DISCLAIMER + " "})
    for key, wrong in (("applied_gamma_f", 1.1), ("applied_gamma_b", 1.0), ("applied_a_mm", 15)):
        raw = bytearray(json.dumps({**report, key: wrong}).encode())
        monkeypatch.setattr(rebar_audit, "_run_worker", AsyncMock(return_value=raw))
        with pytest.raises(DomainError, match="некорректный отчёт"):
            await rebar_audit.run_audit(body, settings)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("private-path"),
        httpx.ConnectError("private-path"),
        httpx.Response(503, text="private-path"),
        httpx.Response(200, content=b"private-path", headers={"Content-Length": "1"}),
        httpx.Response(200, content=b"{}", headers={"Content-Length": "20971521"}),
    ],
)
async def test_worker_failure_is_safe(
    monkeypatch: pytest.MonkeyPatch, failure: Exception | httpx.Response
) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/audit"
        assert request.headers["X-Structural-Memory-Mb"] == "1024"
        assert request.headers["X-Structural-Max-Nodes"] == "20000"
        assert request.headers["X-Structural-Timeout-S"] == "30"
        if isinstance(failure, Exception):
            raise failure
        return failure

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(httpx, "AsyncClient", partial(AsyncClient, transport=transport))
    monkeypatch.setattr(rebar_audit, "_MAX_REPORT_BYTES", 10)
    parse = Mock()
    monkeypatch.setattr(rebar_audit, "_read_report", parse)
    body = RebarAuditModeBRequest.model_validate(_MODE_B)
    settings = clean_settings(cad_rebar_audit_worker_url="http://127.0.0.1:8091/")
    with pytest.raises(DomainError) as error:
        await rebar_audit.run_audit(body, settings)
    assert error.value.status_code == 503
    assert "private-path" not in error.value.detail
    parse.assert_not_called()
