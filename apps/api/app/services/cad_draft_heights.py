"""Высоты в пробном 3D. Не меняет исходный срез, паспорт, решения и расчёты."""

import hashlib
import re
from itertools import groupby
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_draft_heights import (
    CadDraftHeightEdit,
    CadDraftHeightsRead,
    CadDraftLevelHeightRead,
)
from app.contracts.cad_slab_preview import CadSiteDraftRead, CadSiteLevelRead
from app.domain import JobType
from app.errors import DomainError, ErrorCode
from app.models import CadDraftHeight, DocumentRevision, Job, Project
from app.services import cad_mask_import
from app.storage.base import ObjectStorage


def _key(row: CadSiteLevelRead) -> str:
    return f"{row.slab_view}:{row.top_mm}"


def _eligible(draft: CadSiteDraftRead, row: CadSiteLevelRead) -> bool:
    trial = draft.site.trial
    probe = trial.views.get(row.slab_view) if trial else None
    return row.zone == "tower" and not row.separate and not (probe and probe.patches)


def _above(draft: CadSiteDraftRead, index: int) -> CadSiteLevelRead | None:
    """Одна сетка, два соседних номера. Не перепрыгиваем через отсутствующий план."""
    rows = draft.site.levels
    if draft.isolated or index + 1 == len(rows):
        return None
    lower, upper = rows[index], rows[index + 1]
    if not _eligible(draft, upper) or lower.grid != upper.grid or upper.top_mm <= lower.top_mm:
        return None
    lo = re.search(r"\bэтаж\s+(\d+)$", lower.label, re.I)
    hi = re.search(r"\bэтаж\s+(\d+)$", upper.label, re.I)
    if not lo or not hi or int(hi[1]) != int(lo[1]) + 1:
        return None
    return upper


def _invalid(message: str) -> DomainError:
    return DomainError(ErrorCode.VALIDATION_FAILED, message)


def _conflict() -> DomainError:
    return DomainError(ErrorCode.CAD_RESULT_NOT_READY, "Сборка изменилась. Обновите модель.")


def _digest(draft: CadSiteDraftRead) -> str:
    # Включает публикацию, исходные маски, порядок контуров, отметки и свидетельства.
    return hashlib.sha256(draft.model_dump_json().encode()).hexdigest()


def _repeat_depths(draft: CadSiteDraftRead, edits: dict[str, CadDraftHeight]) -> dict[int, int]:
    """Проба для повторного плана без марки между двумя разными планами с марками.

    Каждый шаг должен подтверждаться распознанной ведомостью и размером на
    разрезе. Другие размеры остаются в свидетельствах, связь не подтверждаем.
    """
    rows = draft.site.levels
    result: dict[int, int] = {}
    for view, group in groupby(range(len(rows)), key=lambda i: rows[i].slab_view):
        indices = list(group)
        start, stop = indices[0] - 1, indices[-1] + 1
        if len(indices) < 2 or start < 0 or stop == len(rows):
            continue
        lower, upper = rows[start], rows[stop]
        depth = lower.thickness_mm
        if (
            not depth
            or upper.thickness_mm != depth
            or len({lower.slab_view, view, upper.slab_view}) != 3
            or not _eligible(draft, lower)
            or any(rows[i].thickness_mm is not None for i in indices)
            or any(
                (edit := edits.get(_key(anchor))) and edit.thickness_mm not in (None, depth)
                for anchor in (lower, upper)
            )
        ):
            continue
        step = rows[start + 1].top_mm - lower.top_mm
        for i in range(start, stop):
            row = rows[i]
            above = _above(draft, i)
            proof = row.height_evidence
            if (
                above is None
                or above.top_mm - row.top_mm != step
                or row.vertical_top_mm is not None
                or not row.vertical_view
                or not draft.site.views[row.vertical_view].verticals_m
                or not proof
                or not proof.matched
                or proof.next_top_mm != above.top_mm
                or step - depth not in proof.clear_mm
            ):
                break
        else:
            for i in indices:
                # Ручная высота снизу приоритетнее условной толщины.
                change = edits.get(_key(rows[i - 1]))
                if (
                    change
                    and max([change.height_mm or 0, *change.parts_mm.values()]) > step - depth
                ):
                    continue
                result[i] = depth
    return result


def _resolve(
    draft: CadSiteDraftRead, digest: str, edits: dict[str, CadDraftHeight]
) -> CadDraftHeightsRead:
    def thickness(row: CadSiteLevelRead) -> int | None:
        edit = edits.get(_key(row))
        return (edit.thickness_mm if edit else None) or row.thickness_mm

    trial = _repeat_depths(draft, edits)
    levels = {}
    for index, row in enumerate(draft.site.levels):
        if not _eligible(draft, row):
            continue
        key = _key(row)
        edit = edits.get(key)
        parts = edit.parts_mm if edit else {}
        manual = edit.height_mm if edit else None
        upper = _above(draft, index)
        depth = thickness(row)
        proposed = trial.get(index) if depth is None else None
        upper_depth = thickness(upper) if upper else None
        height = row.vertical_top_mm - row.top_mm if row.vertical_top_mm is not None else None
        suggested = None
        if upper:
            gap = upper.top_mm - row.top_mm - (upper_depth or 0)
            if gap <= 0:
                raise _invalid(f"{upper.label}: плита пересекает нижнее перекрытие")
            if max(manual or 0, max(parts.values(), default=0)) > gap:
                raise _invalid(f"{row.label}: высота превышает доступные {gap} мм")
            if (
                upper_depth
                and row.vertical_view
                and draft.site.views[row.vertical_view].verticals_m
            ):
                proof = row.height_evidence
                if proof is None or (
                    proof.matched
                    and proof.next_top_mm == upper.top_mm
                    and (not proof.clear_mm or set(proof.clear_mm) == {gap})
                ):
                    suggested = gap
                # Пересчитывать только ранее связанную пару. Промежуточное покрытие
                # оставляет гипотезу отдельно от высоты до решения человека.
                if upper.thickness_mm and row.vertical_top_mm == upper.top_mm - upper.thickness_mm:
                    height = gap
            if (index in trial or index + 1 in trial) and (depth or proposed):
                # Для повторного плана проверены все интервалы, включая вход и выход.
                # Ручная толщина действует только на своей отметке.
                size = upper_depth or trial.get(index + 1)
                proof = row.height_evidence
                if size and proof and upper.top_mm - row.top_mm - size in proof.clear_mm:
                    suggested = upper.top_mm - row.top_mm - size
        if (manual or parts) and not depth:
            raise _invalid(f"{row.label}: сначала укажите толщину плиты")
        levels[key] = CadDraftLevelHeightRead(
            thickness_mm=depth,
            suggested_thickness_mm=proposed,
            height_mm=manual or height,
            manual=manual is not None,
            parts_mm=parts,
            next_label=upper.label if upper else None,
            next_top_mm=upper.top_mm if upper else None,
            next_thickness_mm=upper_depth,
            suggested_mm=suggested,
            can_undo=edit is not None and edit.undo_to is not None,
            source=edit.source if edit else "",
        )
    return CadDraftHeightsRead(
        inputs_sha256=digest,
        version=max((e.version for e in edits.values()), default=0),
        levels=levels,
    )


async def _current(
    db: AsyncSession, project: Project, job_id: UUID, digest: str
) -> dict[str, CadDraftHeight]:
    rows = await db.scalars(
        select(CadDraftHeight)
        .where(
            CadDraftHeight.workspace_id == project.workspace_id,
            CadDraftHeight.project_id == project.id,
            CadDraftHeight.job_id == job_id,
            CadDraftHeight.inputs_sha256 == digest,
        )
        .distinct(CadDraftHeight.level)
        .order_by(CadDraftHeight.level, CadDraftHeight.version.desc())
    )
    return {e.level: e for e in rows}


async def read(db: AsyncSession, project: Project, draft: CadSiteDraftRead) -> CadDraftHeightsRead:
    digest = _digest(draft)
    return _resolve(draft, digest, await _current(db, project, draft.site.job_id, digest))


async def edit(
    db: AsyncSession,
    storage: ObjectStorage,
    project: Project,
    user_id: UUID,
    body: CadDraftHeightEdit,
) -> CadDraftHeightsRead:
    # Та же блокировка, что при публикации масок. После неё перечитываем активный срез.
    revision = await db.scalar(
        select(Job.payload["revision_id"].astext).where(
            Job.id == body.job_id,
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_MONOLITH,
        )
    )
    if not revision:
        raise _conflict()
    await db.get(DocumentRevision, UUID(revision), with_for_update=True)
    building = await cad_mask_import.building(db, storage, project)
    draft = next(
        (
            d
            for d in building.drafts
            if d.site.job_id == body.job_id and _digest(d) == body.inputs_sha256
        ),
        None,
    )
    if not draft:
        raise _conflict()
    row = next((r for r in draft.site.levels if _key(r) == body.level), None)
    if not row or not _eligible(draft, row):
        raise _invalid("Выберите отдельный этаж без перепадов плиты")
    edits = await _current(db, project, body.job_id, body.inputs_sha256)
    if max((e.version for e in edits.values()), default=0) != body.previous_version:
        raise _conflict()
    old = edits.get(body.level)
    base = old
    if body.action == "undo":
        if body.height_mm or body.thickness_mm or body.parts or body.source:
            raise _invalid("Отмена не принимает новые размеры")
        if not old or old.undo_to is None:
            raise _conflict()
        base = None
        if old.undo_to:
            base = await db.scalar(
                select(CadDraftHeight).where(
                    CadDraftHeight.job_id == old.job_id,
                    CadDraftHeight.inputs_sha256 == old.inputs_sha256,
                    CadDraftHeight.level == old.level,
                    CadDraftHeight.version == old.undo_to,
                )
            )
            if not base:
                raise _conflict()
    elif not (body.height_mm or body.thickness_mm) or (
        body.parts and (not body.height_mm or body.thickness_mm)
    ):
        raise _invalid("Для отдельных конструкций задайте только высоту, для этажа — размеры")
    undo_to = base.version if base else 0
    height = base.height_mm if base else None
    parts = dict(base.parts_mm) if base else {}
    if body.height_mm:
        count = len(draft.site.views[row.vertical_view].verticals_m) if row.vertical_view else 0
        if not count:
            raise _invalid("На уровне нет контуров стен и колонн")
        if body.parts:
            if max(body.parts) >= count or len(set(body.parts)) != len(body.parts):
                raise _invalid("Проверьте выбранные контуры")
            parts.update({str(i): body.height_mm for i in body.parts})
        else:
            height, parts = body.height_mm, {}
    entry = CadDraftHeight(
        workspace_id=project.workspace_id,
        project_id=project.id,
        job_id=body.job_id,
        inputs_sha256=body.inputs_sha256,
        level=body.level,
        version=body.previous_version + 1,
        undo_to=undo_to if body.action == "apply" else (base.undo_to if base else None),
        height_mm=height,
        thickness_mm=body.thickness_mm or (base.thickness_mm if base else None),
        parts_mm=parts,
        source=body.source.strip() if body.action == "apply" else (base.source if base else ""),
        created_by=user_id,
    )
    edits[body.level] = entry
    result = _resolve(draft, body.inputs_sha256, edits)
    db.add(entry)
    await db.flush()
    return result
