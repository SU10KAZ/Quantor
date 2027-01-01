"""Публикация и проверка оболочки фасада (ADR-0082)."""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_facades import FacadesFile, FacadeViewFile
from app.contracts.cad_facades_v2 import (
    FACADES_SCHEMA_V2,
    FacadeBindingManualRequest,
    FacadeBindingRead,
    FacadeCladdingSystem,
    FacadeElementReclassifyRequest,
    FacadeElementV2,
    FacadeLegendItemRead,
    FacadeLegendPatch,
)
from app.domain import JobStatus, JobType
from app.errors import not_found
from app.models import (
    CadFacadeBinding,
    CadFacadeLegendItem,
    CadFacadeView,
    CadSectionLevel,
    DocumentRevision,
    Job,
    Project,
)
from app.services.cad_facade_sources import latest_included_revisions

FEATURE = "cad.facades_v2"

# Система имеет приоритет над названием облицовки, керамогранит — над общим словом «панель».
_RULES: tuple[tuple[FacadeCladdingSystem, str], ...] = (
    ("nvf", r"\b(?:нвф\b|nvf\b|вентфасад|вентилируем\w* фасад|навесн\w* фасад)"),
    ("sftk", r"\b(?:сфтк\b|sftk\b|мокр\w* фасад|фасадн\w* теплоизоляц)"),
    (
        "metal_cassette",
        r"\b(?:металлокассет|металл\w* кассет|кассет\w* (?:фасад|из металл)|"
        r"фасадн\w* кассет|metal cassette)",
    ),
    ("brick", r"\b(?:кирпич|клинкер|brick)"),
    (
        "stone",
        r"\b(?:камень|камн[яею]|каменн\w* (?:плит|облицов)|гранит|мрамор|"
        r"керамогранит|известняк|травертин|stone)",
    ),
    ("stucco", r"\b(?:штукатур|stucco|plaster)"),
    ("panel", r"\b(?:панел|фиброцемент|композитн\w* плит|panel)"),
)


def classify_facade_system(label: str) -> FacadeCladdingSystem:
    normalized = re.sub(r"[\W_]+", " ", label.casefold().replace("ё", "е"))
    for system, pattern in _RULES:
        if re.search(pattern, normalized):
            return system
    return "unknown"


class _Elements(BaseModel):
    """Решения хранятся отдельно от исходных признаков для сравнения при перезапуске."""

    elements: list[FacadeElementV2]
    ground_line_points: list[tuple[float, float]]
    overrides: dict[str, FacadeElementV2] = Field(default_factory=dict)

    def resolved(self) -> list[FacadeElementV2]:
        return [self.overrides.get(item.element_id, item) for item in self.elements]


def populate_view(row: CadFacadeView, document: FacadesFile, view: FacadeViewFile) -> None:
    if document.schema_version != FACADES_SCHEMA_V2:
        return
    data = _Elements(
        elements=document.elements_for(view),
        ground_line_points=view.ground_line_points or document.ground_line_points,
    )
    row.elements_v2 = data.model_dump(mode="json")
    row.issues_v2 = [
        issue.model_dump(mode="json")
        for issue in [
            *view.issues,
            *(
                i
                for i in document.issues
                if i.page_index == view.page_index
                or (i.page_index is None and len(document.views) == 1)
            ),
        ]
    ]


def read_fields(row: CadFacadeView) -> dict[str, object]:
    if row.elements_v2 is None:
        return {}
    data = _Elements.model_validate(row.elements_v2)
    return {
        "elements_v2": data.resolved(),
        "ground_line_points": data.ground_line_points,
        "issues_v2": row.issues_v2 or [],
    }


async def publish_legend(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    project_id: UUID,
    revision_id: UUID,
    job_id: UUID,
    document: FacadesFile,
    partial: bool,
) -> None:
    """Образец связан с заданием. При частичном пересчёте сохраняем легенду оставшихся видов."""
    incoming = document.legend() if document.schema_version == FACADES_SCHEMA_V2 else {}
    rows = list(
        await session.scalars(
            select(CadFacadeLegendItem)
            .where(
                CadFacadeLegendItem.workspace_id == workspace_id,
                CadFacadeLegendItem.project_id == project_id,
                CadFacadeLegendItem.revision_id == revision_id,
            )
            .order_by(CadFacadeLegendItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    if not rows and not incoming:
        return
    active = (
        set(
            await session.scalars(
                select(CadFacadeView.job_id)
                .where(
                    CadFacadeView.workspace_id == workspace_id,
                    CadFacadeView.project_id == project_id,
                    CadFacadeView.revision_id == revision_id,
                )
                .distinct()
            )
        )
        if partial
        else set()
    )
    decisions: dict[str, list[CadFacadeLegendItem]] = {}
    for old in rows:
        if old.status != "candidate" or old.source_kind == "manual_override":
            decisions.setdefault(old.legend_key, []).append(old)
        if old.job_id not in active or old.job_id == job_id:
            await session.delete(old)
    await session.flush()
    for key, item in incoming.items():
        values = item.model_dump(mode="json")
        if item.system == "unknown":
            values["system"] = classify_facade_system(f"{item.label} {item.material_label}")
        values["material_label"] = item.material_label or item.label
        row = CadFacadeLegendItem(
            workspace_id=workspace_id,
            project_id=project_id,
            job_id=job_id,
            revision_id=revision_id,
            status="candidate",
            **values,
        )
        matches = [
            old
            for old in decisions.get(key, [])
            if (old.label, old.hatch_signature, old.fill_rgb)
            == (row.label, row.hatch_signature, row.fill_rgb)
        ]
        # После расчёта части страниц одна правка может быть у нескольких заданий.
        distinct = {
            (
                m.system,
                m.material_label,
                m.finish_thickness_mm,
                m.reveal_depth_mm,
                m.source_kind,
                m.status,
                m.decided_by,
                m.decided_at,
            )
            for m in matches
        }
        if len(distinct) == 1:
            old = matches[0]
            if old.source_kind == "manual_override":
                row.system, row.material_label = old.system, old.material_label
                row.finish_thickness_mm = old.finish_thickness_mm
                row.reveal_depth_mm = old.reveal_depth_mm
                row.source_kind = old.source_kind
            if (old.system, old.material_label, old.finish_thickness_mm, old.reveal_depth_mm) == (
                row.system,
                row.material_label,
                row.finish_thickness_mm,
                row.reveal_depth_mm,
            ):
                row.status = old.status
                row.decided_by, row.decided_at = old.decided_by, old.decided_at
        session.add(row)


async def carry_bindings(
    session: AsyncSession, workspace_id: UUID, project_id: UUID, matches: dict[UUID, CadFacadeView]
) -> list[CadFacadeBinding]:
    """Копируем ручные привязки до каскадного удаления прежних видов."""
    if not matches:
        return []
    previous = await session.scalars(
        select(CadFacadeBinding)
        .where(
            CadFacadeBinding.workspace_id == workspace_id,
            CadFacadeBinding.project_id == project_id,
            CadFacadeBinding.facade_view_id.in_(matches.keys()),
            CadFacadeBinding.binding_status == "manual",
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return [
        CadFacadeBinding(
            workspace_id=workspace_id,
            project_id=project_id,
            facade_view_id=matches[old.facade_view_id].id,
            binding_status="manual",
            group_key=old.group_key,
            orientation_deg=old.orientation_deg,
            axis_transform=old.axis_transform,
            segments=old.segments,
            depth_planes=old.depth_planes,
            storey_alignment=old.storey_alignment,
            covered_edge_ids=old.covered_edge_ids,
            issues=old.issues,
            decided_by=old.decided_by,
            decided_at=old.decided_at,
        )
        for old in previous
    ]


async def list_legend(
    session: AsyncSession, project: Project, revision_id: UUID | None = None
) -> list[FacadeLegendItemRead]:
    query = select(CadFacadeLegendItem).where(
        CadFacadeLegendItem.workspace_id == project.workspace_id,
        CadFacadeLegendItem.project_id == project.id,
    )
    if revision_id is not None:
        query = query.where(CadFacadeLegendItem.revision_id == revision_id)
    rows = await session.scalars(
        query.order_by(
            CadFacadeLegendItem.revision_id,
            CadFacadeLegendItem.legend_key,
            CadFacadeLegendItem.job_id,
        ).execution_options(populate_existing=True)
    )
    return [FacadeLegendItemRead.model_validate(row) for row in rows]


async def patch_legend(
    session: AsyncSession, project: Project, item_id: UUID, patch: FacadeLegendPatch, user_id: UUID
) -> FacadeLegendItemRead:
    row = await session.scalar(
        select(CadFacadeLegendItem)
        .where(
            CadFacadeLegendItem.workspace_id == project.workspace_id,
            CadFacadeLegendItem.project_id == project.id,
            CadFacadeLegendItem.id == item_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("Элемент легенды")
    for field, value in patch.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    if patch.model_fields_set - {"status"}:
        row.source_kind = "manual_override"
    row.decided_by, row.decided_at = user_id, datetime.now(UTC)
    if row.status == "candidate" and row.source_kind != "manual_override":
        row.decided_by, row.decided_at = None, None
    await session.flush()
    return FacadeLegendItemRead.model_validate(row)


async def _lock_view(session: AsyncSession, project: Project, view_id: UUID) -> CadFacadeView:
    row = await session.scalar(
        select(CadFacadeView)
        .where(
            CadFacadeView.workspace_id == project.workspace_id,
            CadFacadeView.project_id == project.id,
            CadFacadeView.id == view_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found("Вид фасада")
    return row


async def reclassify_element(
    session: AsyncSession,
    project: Project,
    view_id: UUID,
    element_id: str,
    patch: FacadeElementReclassifyRequest,
    user_id: UUID,
) -> FacadeElementV2:
    row = await _lock_view(session, project, view_id)
    if row.elements_v2 is None:
        raise not_found("Элемент фасада")
    data = _Elements.model_validate(row.elements_v2)
    for item in data.resolved():
        if item.element_id == element_id:
            updated = item.model_copy(
                update={
                    **patch.model_dump(exclude_unset=True),
                    "source_kind": "manual_override",
                    "decided_by": user_id,
                    "decided_at": datetime.now(UTC),
                }
            )
            data.overrides[element_id] = updated
            row.elements_v2 = data.model_dump(mode="json")
            await session.flush()
            return updated
    raise not_found("Элемент фасада")


async def list_bindings(
    session: AsyncSession, project: Project, revision_id: UUID | None = None
) -> list[FacadeBindingRead]:
    query = (
        select(CadFacadeBinding)
        .join(CadFacadeView)
        .where(
            CadFacadeBinding.workspace_id == project.workspace_id,
            CadFacadeBinding.project_id == project.id,
            CadFacadeView.workspace_id == project.workspace_id,
            CadFacadeView.project_id == project.id,
        )
    )
    if revision_id is not None:
        query = query.where(CadFacadeView.revision_id == revision_id)
    rows = await session.scalars(
        query.order_by(
            CadFacadeView.revision_id, CadFacadeView.page_index, CadFacadeView.seq, CadFacadeView.id
        ).execution_options(populate_existing=True)
    )
    return [FacadeBindingRead.model_validate(row) for row in rows]


async def save_manual_binding(
    session: AsyncSession,
    project: Project,
    view_id: UUID,
    body: FacadeBindingManualRequest,
    user_id: UUID,
) -> FacadeBindingRead:
    # Одна блокировка вида и при первом PUT, и при повторной записи, и при перепубликации.
    await _lock_view(session, project, view_id)
    row = await session.scalar(
        select(CadFacadeBinding)
        .where(
            CadFacadeBinding.workspace_id == project.workspace_id,
            CadFacadeBinding.project_id == project.id,
            CadFacadeBinding.facade_view_id == view_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        row = CadFacadeBinding(
            workspace_id=project.workspace_id, project_id=project.id, facade_view_id=view_id
        )
        session.add(row)
    for field, value in body.model_dump().items():
        setattr(row, field, value)
    row.binding_status = "manual"
    row.decided_by, row.decided_at = user_id, datetime.now(UTC)
    row.updated_at = row.decided_at
    await session.flush()
    return FacadeBindingRead.model_validate(row)


async def binding_views(
    session: AsyncSession,
    project: Project,
    revision_id: UUID | None,
    manual_ids: Collection[UUID] = (),
) -> list[tuple[CadFacadeView, datetime]]:
    active = (
        or_(CadFacadeView.status != "rejected", CadFacadeView.id.in_(manual_ids))
        if manual_ids
        else CadFacadeView.status != "rejected"
    )
    query = (
        select(CadFacadeView, DocumentRevision.created_at)
        .join(DocumentRevision, DocumentRevision.id == CadFacadeView.revision_id)
        .where(
            CadFacadeView.workspace_id == project.workspace_id,
            CadFacadeView.project_id == project.id,
            active,
        )
        .order_by(
            CadFacadeView.revision_id, CadFacadeView.page_index, CadFacadeView.seq, CadFacadeView.id
        )
    )
    if revision_id is not None:
        query = query.where(CadFacadeView.revision_id == revision_id)
    else:
        # При явном выборе ревизии доступны и архивные материалы для ручной проверки.
        revisions = await latest_included_revisions(session, project.id)
        query = query.where(CadFacadeView.revision_id.in_(revisions))
    return [(view, date) for view, date in await session.execute(query)]


async def section_jobs(session: AsyncSession, project: Project) -> dict[tuple[Job, UUID], set[int]]:
    """Окна есть только в артефакте. Номера уровней берём из действующих строк разрезов."""
    revisions = await latest_included_revisions(session, project.id)
    rows = await session.execute(
        select(Job, CadSectionLevel.revision_id, CadSectionLevel.seq)
        .join(CadSectionLevel, Job.id == CadSectionLevel.job_id)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_SECTIONS,
            Job.status == JobStatus.SUCCEEDED,
            CadSectionLevel.workspace_id == project.workspace_id,
            CadSectionLevel.project_id == project.id,
            CadSectionLevel.status != "rejected",
            CadSectionLevel.revision_id.in_(revisions),
        )
        .order_by(Job.id, CadSectionLevel.seq)
    )
    result: dict[tuple[Job, UUID], set[int]] = {}
    for job, revision, seq in rows:
        result.setdefault((job, revision), set()).add(seq)
    return result
