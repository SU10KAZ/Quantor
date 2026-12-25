"""«Объёмы» на главной проекта (ADR-0067): свод по видам, хранение итога и признак устаревания.

Итог считается по запросу и хранится JSON в объектном хранилище под ключом проекта: открытие
главной ничего не считает. ВОР Заказчика здесь не читается.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy import ColumnElement, ScalarSelect, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.contracts.cad_constructions import CadConstructionKind
from app.contracts.project_volumes import (
    ProjectVolumeGroupRead,
    ProjectVolumeObjectRead,
    ProjectVolumesRead,
    VolumeKind,
)
from app.contracts.vor_fill import (
    VorKindUnavailableRead,
    VorObjectRead,
    VorQuantityRead,
    VorQuantityUnit,
)
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import (
    Document,
    DocumentRevision,
    Job,
    Project,
    ScaleCalibration,
    Sheet,
    SheetPassport,
)
from app.models.cad_construction import CadConstructionProps, CadSheetLevels
from app.models.cad_facade_view import CadFacadeView
from app.models.cad_finish_template import CadFinishTemplate
from app.models.cad_project_levels import CadProjectLevels, CadSlabHoleDecision
from app.models.cad_roof import CadRoofDecision, CadRoofTemplate
from app.models.cad_section_level import CadSectionLevel
from app.models.cad_site_pin import CadSitePin
from app.models.cad_zone import CadZone
from app.models.doc_question import DocQuestionAnswer
from app.services import vor_fill
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

# Версия сохранённого JSON: другая версия читается как «ещё не считали».
STORED_VERSION: Final = 1
# Задания CAD, результат которых входит в объёмы.
VOLUME_JOB_TYPES: Final = (JobType.CAD_PDF_CONVERT, JobType.CAD_WALLS, JobType.CAD_ZONES)

KIND_TITLES: Final[Mapping[VolumeKind, str]] = {
    "concrete": "Монолит",
    "masonry": "Кладка",
    "partition": "Каркасные перегородки",
    "door": "Двери",
    "finish": "Отделка МОП",
    "roof": "Кровля",
}
# Какие единицы вида складываются: только там, где единица означает одну величину. У монолита
# м² и м - разные вещи у стен, плит и перемычек; слои отделки и кровли лежат друг на друге.
SUM_UNITS: Final[Mapping[VolumeKind, tuple[VorQuantityUnit, ...]]] = {
    "concrete": ("m3",),
    "masonry": ("m3", "m2", "m"),
    "partition": ("m2", "m"),
    "door": ("pcs",),
    "finish": (),
    "roof": (),
}
_CONSTRUCTION_KINDS: Final[tuple[VolumeKind, ...]] = ("concrete", "masonry", "partition")


class _Stored(BaseModel):
    version: Literal[1]
    volumes: ProjectVolumesRead


def not_computed() -> ProjectVolumesRead:
    return ProjectVolumesRead(
        computed_at=None,
        stale=False,
        sheets_counted=0,
        groups=[],
        warnings=[],
        skipped_sheets=[],
    )


# --------------------------------------------------------------------------- свод


def _construction_kind(kind: CadConstructionKind | str) -> VolumeKind:
    if kind == "masonry":
        return "masonry"
    return "partition" if kind == "frame_partition" else "concrete"


def _volume_kind(obj: VorObjectRead) -> VolumeKind:
    if obj.kind == "construction":
        return _construction_kind(obj.group_key.split("|", 1)[0])
    return obj.kind


def _missing_reasons(sheets: Sequence[vor_fill.SheetObjects]) -> dict[VolumeKind, list[str]]:
    """Что с листов не вошло в величины вида (по всем листам, а не только по листу объекта)."""
    reasons: dict[VolumeKind, dict[str, None]] = {kind: {} for kind in _CONSTRUCTION_KINDS}
    no_size = "у части конструкций нет высоты или толщины"
    for sheet in sheets:
        missing = sheet.missing
        kinds = {_construction_kind(kind) for kind in missing.kinds}
        kinds |= {_construction_kind(group[0]) for group in missing.groups}
        # Без вида остаётся только плита: она не входит в список конструкций расчёта высот.
        if not kinds and (missing.height_count or missing.thickness_count):
            kinds.add("concrete")
        for kind in kinds:
            reasons[kind][no_size] = None
        if missing.lintel_count:
            reasons["concrete"]["есть перемычки без объёма"] = None
        if missing.infill_count:
            reasons["masonry"]["под окнами не задан материал"] = None
    return {kind: list(texts) for kind, texts in reasons.items()}


_OBJECT_REASONS: Final[Mapping[VolumeKind, str]] = {
    "concrete": "у части конструкций нет высоты или толщины",
    "masonry": "у части конструкций нет высоты или толщины",
    "partition": "у части конструкций нет высоты или толщины",
    "door": "часть величин не определена",
    "finish": "не определена площадь части зон",
    "roof": "часть кровли не принята, не посчитана или без состава",
}


def _absent_reason(
    kind: VolumeKind,
    *,
    sheets_count: int,
    missing: Mapping[VolumeKind, list[str]],
    unavailable: Sequence[VorKindUnavailableRead],
) -> str:
    if kind in _CONSTRUCTION_KINDS:
        if sheets_count == 0:
            return "нет листов с готовыми конструкциями"
        if missing.get(kind):
            return "; ".join(missing[kind])
        return "на листах таких конструкций не найдено"
    found = next((entry.reason for entry in unavailable if entry.kind == kind), None)
    return found or "участков кровли на листах нет"


def build_volumes(
    *,
    computed_at: datetime,
    objects: Sequence[VorObjectRead],
    sheets: Sequence[vor_fill.SheetObjects],
    unavailable: Sequence[VorKindUnavailableRead],
    warnings: Sequence[str],
    skipped_sheets: Sequence[str],
) -> ProjectVolumesRead:
    """Объекты сверки по видам; суммы - только по `SUM_UNITS`."""
    missing = _missing_reasons(sheets)
    groups: list[ProjectVolumeGroupRead] = []
    for kind, title in KIND_TITLES.items():
        own = [obj for obj in objects if _volume_kind(obj) == kind]
        totals: list[VorQuantityRead] = []
        for unit in SUM_UNITS[kind]:
            values = [q.value for obj in own for q in obj.quantities if q.unit == unit]
            if total := round(sum(values), 4):
                totals.append(VorQuantityRead(unit=unit, value=total))
        reasons: dict[str, None] = {}
        if own:
            if any(obj.incomplete for obj in own):
                reasons[_OBJECT_REASONS[kind]] = None
            reasons.update(dict.fromkeys(missing.get(kind, [])))
        groups.append(
            ProjectVolumeGroupRead(
                kind=kind,
                title=title,
                quantities=totals,
                incomplete=bool(reasons),
                incomplete_reason="; ".join(reasons) or None,
                objects=[
                    ProjectVolumeObjectRead(
                        group_key=obj.group_key,
                        title=obj.title,
                        # 0 - это «нет такой величины» (длина плиты): не показывается.
                        quantities=[q for q in obj.quantities if q.value],
                        incomplete=obj.incomplete,
                        sources=obj.sources,
                    )
                    for obj in own
                ],
                unavailable=None
                if own
                else _absent_reason(
                    kind, sheets_count=len(sheets), missing=missing, unavailable=unavailable
                ),
            )
        )
    pages = {(s.source.revision_id, s.source.page_index) for s in sheets}
    pages |= {(s.revision_id, s.page_index) for obj in objects for s in obj.sources}
    return ProjectVolumesRead(
        computed_at=computed_at,
        stale=False,
        sheets_counted=len(pages),
        groups=groups,
        warnings=list(warnings),
        skipped_sheets=list(skipped_sheets),
    )


# --------------------------------------------------------------------------- хранение


def storage_key(project: Project) -> str:
    return f"workspaces/{project.workspace_id}/projects/{project.id}/volumes/latest.json"


async def save(storage: ObjectStorage, project: Project, volumes: ProjectVolumesRead) -> None:
    data = _Stored(version=STORED_VERSION, volumes=volumes).model_dump_json().encode()
    try:
        await storage.put_bytes(
            storage_key(project),
            data,
            content_type="application/json",
            original_filename="volumes.json",
            metadata={"project-id": str(project.id)},
        )
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error


async def load(storage: ObjectStorage, project: Project) -> ProjectVolumesRead | None:
    """Последний сохранённый итог; нет, битый или другой версии - `None`."""
    try:
        data = b"".join([chunk async for chunk in storage.iter_stream(storage_key(project))])
    except ObjectNotFoundError:
        return None
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error
    try:
        return _Stored.model_validate_json(data).volumes
    except ValidationError:
        return None


# --------------------------------------------------------------------------- устаревание


async def current_moment(session: AsyncSession) -> datetime:
    """Время базы (начало транзакции): с ним сравниваются отметки `now()` других записей."""
    return (await session.execute(select(func.now()))).scalar_one()


async def changed_after(session: AsyncSession, project_id: uuid.UUID, moment: datetime) -> bool:
    """После `moment` успешно завершилось задание CAD или менялись решения, влияющие на объёмы.

    Смотрятся только отметки времени: удаление строки без следа (зоны, шаблона, привязки,
    ответа), снятие решения, стирающее `decided_at`, и возврат прежней калибровки действующей
    так не ловятся. Одобрение видов и трасс
    (`cad_decisions`) на количества не влияет и не учитывается.
    """

    def latest(
        column: InstrumentedAttribute[datetime] | InstrumentedAttribute[datetime | None],
        *where: ColumnElement[bool],
    ) -> ScalarSelect[datetime | None]:
        return select(func.max(column)).where(*where).scalar_subquery()

    revisions = (
        select(DocumentRevision.id)
        .join(Document, Document.id == DocumentRevision.document_id)
        .where(Document.project_id == project_id)
    )
    sheet_ids = select(Sheet.id).where(Sheet.revision_id.in_(revisions))
    stamps = [
        # Калибровка меняет площади зон (отделку) без задания CAD.
        latest(ScaleCalibration.created_at, ScaleCalibration.sheet_id.in_(sheet_ids)),
        latest(
            Job.finished_at,
            Job.project_id == project_id,
            Job.job_type.in_(VOLUME_JOB_TYPES),
            Job.status == JobStatus.SUCCEEDED,
        ),
        latest(Document.updated_at, Document.project_id == project_id),
        latest(SheetPassport.updated_at, SheetPassport.project_id == project_id),
        latest(CadZone.updated_at, CadZone.project_id == project_id),
        latest(CadFinishTemplate.updated_at, CadFinishTemplate.project_id == project_id),
        latest(CadRoofTemplate.updated_at, CadRoofTemplate.project_id == project_id),
        latest(CadRoofDecision.updated_at, CadRoofDecision.project_id == project_id),
        latest(CadProjectLevels.updated_at, CadProjectLevels.project_id == project_id),
        latest(CadSlabHoleDecision.updated_at, CadSlabHoleDecision.project_id == project_id),
        latest(CadSectionLevel.decided_at, CadSectionLevel.project_id == project_id),
        latest(CadFacadeView.decided_at, CadFacadeView.project_id == project_id),
        latest(CadSitePin.created_at, CadSitePin.project_id == project_id),
        latest(DocQuestionAnswer.confirmed_at, DocQuestionAnswer.project_id == project_id),
        latest(CadConstructionProps.updated_at, CadConstructionProps.revision_id.in_(revisions)),
        latest(CadSheetLevels.updated_at, CadSheetLevels.revision_id.in_(revisions)),
    ]
    # `greatest` в PostgreSQL пропускает NULL: пустые таблицы не мешают.
    newest = (await session.execute(select(func.greatest(*stamps)))).scalar_one()
    return newest is not None and newest > moment
