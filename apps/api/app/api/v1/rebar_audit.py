"""Пилот предварительной проверки армирования плит (ADR-0079)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.api.v1.deps import AuthDep, SessionDep, SettingsDep, require, require_feature
from app.auth.permissions import Permission
from app.contracts.rebar_audit import (
    RebarAuditModeARequest,
    RebarAuditModeBRequest,
    RebarAuditResponse,
)
from app.errors import not_found
from app.services import projects as projects_service
from app.services import rebar_audit

router = APIRouter(tags=["rebar-audit"], dependencies=[require_feature("cad.rebar_audit")])


async def _require_project(project_id: uuid.UUID, session: SessionDep, context: AuthDep) -> None:
    project = await projects_service.get_project(
        session, workspace_id=context.tenant, project_id=project_id
    )
    if project is None:
        raise not_found("Проект")


@router.post(
    "/projects/{project_id}/rebar-audit/mode-b",
    summary="Проверить армирование по таблице усилий ЛИРА-САПР или SCAD++",
    dependencies=[require(Permission.DOCUMENT_READ), Depends(_require_project)],
)
async def audit_rebar_mode_b(
    body: RebarAuditModeBRequest, settings: SettingsDep
) -> RebarAuditResponse:
    return await rebar_audit.run_audit(body, settings)


@router.post(
    "/projects/{project_id}/rebar-audit/mode-a",
    summary="Проверить армирование по линейному расчёту плиты MITC4",
    dependencies=[require(Permission.DOCUMENT_READ), Depends(_require_project)],
)
async def audit_rebar_mode_a(
    body: RebarAuditModeARequest, settings: SettingsDep
) -> RebarAuditResponse:
    return await rebar_audit.run_audit(body, settings)
