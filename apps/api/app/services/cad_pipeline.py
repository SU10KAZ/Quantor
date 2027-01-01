"""Общее состояние конвейера CAD ревизии: лист -> конвертация -> конструкции, зоны, трассы, 3D.

Читает только то, что уже лежит в базе: задания, решения человека, зоны, листы и калибровки. Число
запросов не зависит от числа листов и видов: задания ревизий, решения, зоны и листы берутся по
одному запросу на список ревизий (`build_pipelines`). Задание-родитель листа - самое новое
успешное `cad_pdf_convert` с видами этого листа, без него - самое новое `cad_pdf_convert`, в
запрошенных страницах которого есть лист. Более новое задание после показываемого (идёт или упало)
отдаётся отдельно как `update`.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Literal

from pydantic import ValidationError
from sqlalchemy import Text, cast, func, select
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import Label

from app.contracts.cad_constructions import CadSheetFloorTitle
from app.contracts.cad_pipeline import (
    CadPipelineRead,
    CadPipelineSheetRead,
    CadPipelineStageRead,
    CadPipelineStaleRead,
    CadPipelineViewRead,
)
from app.domain import JobStatus, JobType
from app.models import CadDecision, CadZone, Job, ScaleCalibration, Sheet, SheetPassport
from app.models.cad_decision import DECISION_MEP_ACCEPTANCE, DECISION_VIEW_APPROVAL
from app.models.cad_remark import CadRemark
from app.services import cad as cad_service
from app.services import cad_mep as cad_mep_service
from app.services import cad_quality, cad_sheet_state, cad_walls
from app.services import documents as documents_service
from app.services.cad_pins import PinnedVersions
from app.services.cad_plan_sheets import is_plan_sheet
from app.services.cad_walls_version import compatible_patch

# История заданий: события попыток и итоги прошлых попыток. Состоянию листа она не нужна, а весит
# больше половины `payload` (на 613 листах - 15 из 23 МБ).
_HISTORY_KEYS: Final = ("cad_attempts", "cad_results")

_PIPELINE_TYPES: Final = (
    JobType.CAD_PDF_CONVERT,
    JobType.CAD_WALLS,
    JobType.CAD_ZONES,
    JobType.CAD_MEP_ROUTE,
    JobType.CAD_FLOOR3D_DXF,
)
# (тип дочернего задания, родитель, страница, вид)
_ChildKey = tuple[JobType, str, int, int]
# (задание, попытка, страница, вид)
_DecisionKey = tuple[uuid.UUID, int, int, int]


@dataclass(slots=True)
class ZoneInfo:
    """Зоны страницы: число, происхождение и версии генератора авто-зон."""

    count: int = 0
    sources: set[str] = field(default_factory=set)
    # Версии авто-зон; `None` - у авто-зоны версия не записана.
    versions: set[str | None] = field(default_factory=set)

    @property
    def only_auto(self) -> bool:
        return self.count > 0 and self.sources == {"auto"}


def stage_of(job: Job) -> CadPipelineStageRead:
    result = cad_service.current_result(job)
    quality_status, quality_reasons = (
        cad_quality.walls_result_quality(result)
        if job.job_type is JobType.CAD_WALLS and job.status is JobStatus.SUCCEEDED
        else (None, [])
    )
    return CadPipelineStageRead(
        job_id=job.id,
        job_type=job.job_type.value,
        status=job.status,
        progress=job.progress,
        stage=job.stage,
        result_status=result.get("result_status"),
        error_code=job.error_code,
        created_at=job.created_at,
        finished_at=job.finished_at,
        quality_status=quality_status,
        quality_reasons=quality_reasons,
    )


def _version(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _stale(
    convert: Job | None,
    walls: dict[int, Job],
    zones: ZoneInfo | None,
    pinned: PinnedVersions | None,
) -> list[CadPipelineStaleRead]:
    """Этапы листа, выполненные не закреплённой версией: преобразование, конструкции, авто-зоны.

    Сравнивается только готовый результат: идущее и отказавшее задание устаревшим не считается.
    Зоны человека и неизвестного происхождения версии не имеют и сюда не попадают.
    """
    if pinned is None or convert is None or convert.status is not JobStatus.SUCCEEDED:
        return []
    stale: list[CadPipelineStaleRead] = []
    if pinned.convert is not None and (result := cad_service.current_result(convert)):
        # Считал исполнитель: за время в очереди движок мог смениться, версия постановки - запас.
        was = _version(result.get("engine_version")) or _version(
            convert.payload.get("engine_version")
        )
        if was != pinned.convert:
            stale.append(
                CadPipelineStaleRead(stage="convert", view=None, was=was, now=pinned.convert)
            )
    if pinned.walls is not None:
        for view, job in sorted(walls.items()):
            if job.status is not JobStatus.SUCCEEDED:
                continue
            was = _version(cad_service.current_result(job).get("generator_version")) or _version(
                job.payload.get("generator_version")
            )
            if was != pinned.walls and not compatible_patch(was, pinned.walls):
                stale.append(
                    CadPipelineStaleRead(stage="walls", view=view, was=was, now=pinned.walls)
                )
    if pinned.zones is not None and zones is not None and zones.only_auto:
        outdated = sorted(
            (version for version in zones.versions if version != pinned.zones),
            key=lambda version: version or "",
        )
        if outdated:
            stale.append(
                CadPipelineStaleRead(stage="zones", view=None, was=outdated[0], now=pinned.zones)
            )
    return stale


def _convert_pages(job: Job) -> list[int]:
    params = job.payload.get("params")
    pages = params.get("pages") if isinstance(params, dict) else None
    return [p for p in pages if type(p) is int] if isinstance(pages, list) else []


def _newest(current: Job | None, candidate: Job) -> Job:
    return candidate if current is None or candidate.created_at > current.created_at else current


def _child_key(job: Job) -> _ChildKey | None:
    page_index = cad_mep_service.payload_int(job, "page_index")
    view = cad_mep_service.payload_int(job, "view")
    parent = job.payload.get("parent_job_id")
    if page_index is None or view is None or not isinstance(parent, str):
        return None
    return job.job_type, parent, page_index, view


def _floor_title(job: Job) -> CadSheetFloorTitle | None:
    """Заголовок плана из итога успешного `cad_walls`; нет или вне контракта — `None`."""
    raw = cad_service.current_result(job).get("floor_title")
    if not isinstance(raw, dict):
        return None
    try:
        return CadSheetFloorTitle.model_validate(raw)
    except ValidationError:
        return None


def _scale_source(convert: Job | None, page_index: int) -> Literal["calibration", "auto"] | None:
    """Масштаб задания листа по его параметрам: `{"auto": true}` - движок, иначе калибровка."""
    if convert is None:
        return None
    params = convert.payload.get("params")
    scales = params.get("scales") if isinstance(params, dict) else None
    entry = scales.get(str(page_index)) if isinstance(scales, dict) else None
    if not isinstance(entry, dict):
        return None
    return "auto" if entry.get("auto") is True else "calibration"


def _view_rows(convert: Job | None, page_index: int) -> list[dict[str, Any]]:
    if convert is None:
        return []
    for page in cad_service.current_result(convert).get("pages", []):
        if page.get("index") == page_index:
            rows = [r for r in page.get("views", []) if type(r.get("view")) is int]
            return sorted(rows, key=lambda r: int(r["view"]))
    return []


@dataclass(frozen=True, slots=True)
class ShownRuns:
    """Что сейчас показано по листам ревизии: прогоны, по которым читается состояние конвейера."""

    # Показываемое `cad_pdf_convert` листа и самое новое из всех (любой статус).
    converts: dict[int, Job]
    newest: dict[int, Job]
    # Самое новое задание вида под показываемым прогоном: лист -> тип -> вид.
    children: dict[int, dict[JobType, dict[int, Job]]]
    # Самое новое УСПЕШНОЕ cad_walls вида (по всем родителям).
    walls_ok: dict[_ChildKey, Job]
    # Листы, по которым было хоть одно задание.
    pages: set[int]


def shown_runs(jobs: Sequence[Job]) -> ShownRuns:
    """Выбор показываемых заданий по заданиям одной ревизии (без запросов)."""
    # Самое новое задание листа (любой статус) и самое новое успешное с видами по этому листу.
    latest_any: dict[int, Job] = {}
    latest_ready: dict[int, Job] = {}
    latest_child: dict[_ChildKey, Job] = {}
    # Заголовок плана берётся из последнего УСПЕШНОГО cad_walls, даже если позже запущен новый.
    latest_walls_ok: dict[_ChildKey, Job] = {}
    job_pages: set[int] = set()
    for job in jobs:
        if job.job_type is JobType.CAD_PDF_CONVERT:
            for page in _convert_pages(job):
                job_pages.add(page)
                latest_any[page] = _newest(latest_any.get(page), job)
                if job.status is JobStatus.SUCCEEDED and _view_rows(job, page):
                    latest_ready[page] = _newest(latest_ready.get(page), job)
            continue
        key = _child_key(job)
        if key is not None:
            job_pages.add(key[2])
            latest_child[key] = _newest(latest_child.get(key), job)
            if job.job_type is JobType.CAD_WALLS and job.status is JobStatus.SUCCEEDED:
                latest_walls_ok[key] = _newest(latest_walls_ok.get(key), job)

    # Показываемый прогон: самое новое готовое задание листа, без него - самое новое.
    latest_convert: dict[int, Job] = {
        page: latest_ready.get(page, job) for page, job in latest_any.items()
    }

    by_page: dict[int, dict[JobType, dict[int, Job]]] = defaultdict(lambda: defaultdict(dict))
    for (job_type, parent, page_index, view), job in latest_child.items():
        convert = latest_convert.get(page_index)
        if convert is not None and str(convert.id) == parent:
            by_page[page_index][job_type][view] = job

    return ShownRuns(
        converts=latest_convert,
        newest=latest_any,
        children=by_page,
        walls_ok=latest_walls_ok,
        pages=job_pages,
    )


def shown_attempt(convert: Job) -> int | None:
    """Попытка показываемого `cad_pdf_convert`: по ней читаются решения и замечания листа."""
    attempt = cad_service.result_of(convert).get("attempt")
    return attempt if type(attempt) is int else None


def sheet_titles_by_page(
    sheet_rows: Sequence[Any], stamp_titles: dict[uuid.UUID, str], passports: dict[int, Any]
) -> dict[int, str | None]:
    """Название листа: штамп -> паспорт -> подпись страницы."""
    titles: dict[int, str | None] = {}
    for sheet_row in sheet_rows:
        passport = passports.get(sheet_row.page_index)
        passport_title = (passport.title or "").strip() or None if passport else None
        stamp_title = stamp_titles.get(sheet_row.id)
        titles[sheet_row.page_index] = stamp_title or passport_title or sheet_row.page_label
    return titles


def plan_pages_of(
    sheet_rows: Sequence[Any], stamp_titles: dict[uuid.UUID, str], passports: dict[int, Any]
) -> set[int]:
    """Страницы листов-планов ревизии: одно правило у конвейера и у автозапуска."""
    pages: set[int] = set()
    for sheet_row in sheet_rows:
        passport = passports.get(sheet_row.page_index)
        if is_plan_sheet(
            stamp_title=stamp_titles.get(sheet_row.id),
            passport_kind=passport.sheet_kind if passport else None,
            passport_title=(passport.title or "").strip() or None if passport else None,
            page_label=sheet_row.page_label,
        ):
            pages.add(sheet_row.page_index)
    return pages


def _pipeline_of(
    revision_id: uuid.UUID,
    *,
    jobs: list[Job],
    calibrated: set[int],
    sheet_rows: list[Any],
    stamp_titles: dict[uuid.UUID, str],
    passports: dict[int, Any],
    zone_infos: dict[int, ZoneInfo],
    approvals: set[_DecisionKey],
    open_remarks: dict[_DecisionKey, int],
    acceptances: set[_DecisionKey],
    pinned: PinnedVersions | None,
) -> CadPipelineRead:
    """Сборка вида конвейера одной ревизии из уже прочитанных данных (без запросов)."""
    runs = shown_runs(jobs)
    latest_convert = runs.converts

    # Все листы ревизии: листы-планы (штамп или паспорт листа) входят в конвейер и без работы
    # (массовый запуск, ADR-0045). Название: штамп -> паспорт -> подпись страницы.
    labels: dict[int, str | None] = {row.page_index: row.page_label for row in sheet_rows}
    titles_by_page = sheet_titles_by_page(sheet_rows, stamp_titles, passports)
    plan_pages = plan_pages_of(sheet_rows, stamp_titles, passports)

    titles: dict[int, tuple[int, CadSheetFloorTitle]] = {}
    for (_kind, parent, page_index, view), job in runs.walls_ok.items():
        convert = latest_convert.get(page_index)
        if convert is None or str(convert.id) != parent:
            continue
        title = _floor_title(job)
        known = titles.get(page_index)
        if title is not None and (known is None or view < known[0]):
            titles[page_index] = (view, title)

    sheets: list[CadPipelineSheetRead] = []
    for page_index in sorted(runs.pages | calibrated | plan_pages):
        convert = latest_convert.get(page_index)
        newest = runs.newest.get(page_index)
        update = newest if newest is not None and newest is not convert else None
        convert_attempt = None if convert is None else shown_attempt(convert)
        children = runs.children.get(page_index, {})
        zone_info = zone_infos.get(page_index)
        views: list[CadPipelineViewRead] = []
        for row in _view_rows(convert, page_index):
            view = int(row["view"])
            routes = children.get(JobType.CAD_MEP_ROUTE, {}).get(view)
            route_attempt = (
                None if routes is None else cad_service.current_result(routes).get("attempt")
            )
            walls, zones, floor3d = (
                children.get(kind, {}).get(view)
                for kind in (JobType.CAD_WALLS, JobType.CAD_ZONES, JobType.CAD_FLOOR3D_DXF)
            )
            views.append(
                CadPipelineViewRead(
                    page=page_index,
                    view=view,
                    has_dxf=convert is not None
                    and cad_walls.view_has_dxf(convert, page_index, view) is not None,
                    walls=None if walls is None else stage_of(walls),
                    zones=None if zones is None else stage_of(zones),
                    zones_count=0 if zone_info is None else zone_info.count,
                    zones_recreatable=zone_info is not None and zone_info.only_auto,
                    approved=convert is not None
                    and convert_attempt is not None
                    and (convert.id, convert_attempt, page_index, view) in approvals,
                    open_remarks=open_remarks.get(
                        (convert.id, convert_attempt, page_index, view), 0
                    )
                    if convert is not None and convert_attempt is not None
                    else 0,
                    routes=None if routes is None else stage_of(routes),
                    routes_accepted=routes is not None
                    and type(route_attempt) is int
                    and (routes.id, route_attempt, page_index, view) in acceptances,
                    floor3d=None if floor3d is None else stage_of(floor3d),
                )
            )
        convert_stage = None if convert is None else stage_of(convert)
        update_stage = None if update is None else stage_of(update)
        sheets.append(
            CadPipelineSheetRead(
                page_index=page_index,
                page_label=labels.get(page_index),
                title=titles_by_page.get(page_index),
                is_plan=page_index in plan_pages,
                calibrated=page_index in calibrated,
                floor_title=titles[page_index][1] if page_index in titles else None,
                convert=convert_stage,
                update=update_stage,
                scale_source=_scale_source(convert, page_index),
                stale=_stale(convert, children.get(JobType.CAD_WALLS, {}), zone_info, pinned),
                views=views,
                state=cad_sheet_state.state_of(
                    convert=convert_stage, update=update_stage, views=views
                ),
            )
        )
    return CadPipelineRead(revision_id=revision_id, server_time=datetime.now(UTC), sheets=sheets)


def light_payload() -> Label[dict[str, Any]]:
    """`payload` без истории попыток: JSONB `payload - 'ключ' - ...`."""
    first, second = _HISTORY_KEYS
    expr = Job.payload.op("-", return_type=pg.JSONB)(cast(first, Text)).op(
        "-", return_type=pg.JSONB
    )(cast(second, Text))
    return expr.label("payload")


async def load_jobs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | Collection[uuid.UUID],
    revision_ids: Sequence[uuid.UUID],
) -> dict[str, list[Job]]:
    """Задания конвейера ревизий одним запросом; ключ - идентификатор ревизии строкой.

    `project_id` - проект ревизий или несколько проектов сразу.

    Это лёгкие копии вне сессии, только для чтения: без истории попыток и остальных колонок.
    """
    jobs_by_revision: dict[str, list[Job]] = defaultdict(list)
    rows = await session.execute(
        select(
            Job.id,
            Job.job_type,
            Job.status,
            Job.progress,
            Job.stage,
            Job.attempt,
            Job.error_code,
            Job.created_at,
            Job.finished_at,
            light_payload(),
        ).where(
            Job.workspace_id == workspace_id,
            Job.project_id.in_([project_id] if isinstance(project_id, uuid.UUID) else project_id),
            Job.job_type.in_(_PIPELINE_TYPES),
            Job.payload["revision_id"].astext.in_(
                [str(revision_id) for revision_id in revision_ids]
            ),
        )
    )
    for row in rows.mappings():
        job = Job(**row)
        raw = job.payload.get("revision_id")
        if isinstance(raw, str):
            jobs_by_revision[raw].append(job)
    return jobs_by_revision


@dataclass(frozen=True, slots=True)
class SheetData:
    """Листы ревизий и то, из чего складываются их названия."""

    rows: dict[uuid.UUID, list[Any]]
    stamp_titles: dict[uuid.UUID, str]
    passports: dict[uuid.UUID, dict[int, Any]]


async def load_sheets(session: AsyncSession, *, revision_ids: Sequence[uuid.UUID]) -> SheetData:
    """Листы, названия из штампа и паспорта ревизий; число запросов от их числа не зависит."""
    sheet_rows_by_revision: dict[uuid.UUID, list[Any]] = defaultdict(list)
    sheet_rows = await session.execute(
        select(Sheet.id, Sheet.revision_id, Sheet.page_index, Sheet.page_label).where(
            Sheet.revision_id.in_(revision_ids)
        )
    )
    for sheet_row in sheet_rows.all():
        sheet_rows_by_revision[sheet_row.revision_id].append(sheet_row)
    stamp_titles = await documents_service.sheet_titles(
        session,
        sheet_ids=[row.id for rows in sheet_rows_by_revision.values() for row in rows],
    )

    passports_by_revision: dict[uuid.UUID, dict[int, Any]] = defaultdict(dict)
    passport_rows = await session.execute(
        select(
            SheetPassport.revision_id,
            SheetPassport.page_index,
            SheetPassport.sheet_kind,
            SheetPassport.title,
        ).where(SheetPassport.revision_id.in_(revision_ids), SheetPassport.status != "rejected")
    )
    for passport_row in passport_rows.all():
        passports_by_revision[passport_row.revision_id][passport_row.page_index] = passport_row
    return SheetData(sheet_rows_by_revision, stamp_titles, passports_by_revision)


async def build_pipelines(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | Collection[uuid.UUID],
    revision_ids: Sequence[uuid.UUID],
    pinned: PinnedVersions | None = None,
) -> dict[uuid.UUID, CadPipelineRead]:
    """Виды конвейера сразу для списка ревизий: тот же код сборки, что и у одной ревизии.

    Ревизии могут быть из разных проектов одного пространства: тогда `project_id` - их список.

    Читает всё по одному запросу на таблицу для всех ревизий сразу, поэтому число запросов не
    зависит ни от числа ревизий, ни от числа листов. Ревизии проверяет вызывающий. `pinned` -
    закреплённые версии для метки «устарел»; не переданы - метка не считается.
    """
    wanted = list(dict.fromkeys(revision_ids))
    if not wanted:
        return {}
    jobs_by_revision = await load_jobs(
        session, workspace_id=workspace_id, project_id=project_id, revision_ids=wanted
    )

    calibrated_by_revision: dict[uuid.UUID, set[int]] = defaultdict(set)
    calibrated_rows = await session.execute(
        select(Sheet.revision_id, Sheet.page_index)
        .join(
            ScaleCalibration,
            (ScaleCalibration.sheet_id == Sheet.id) & ScaleCalibration.is_default.is_(True),
        )
        .where(Sheet.revision_id.in_(wanted))
    )
    for revision_id, page_index in calibrated_rows.tuples():
        calibrated_by_revision[revision_id].add(page_index)

    sheet_data = await load_sheets(session, revision_ids=wanted)

    zone_infos_by_revision: dict[uuid.UUID, dict[int, ZoneInfo]] = defaultdict(dict)
    zone_rows = await session.execute(
        select(
            CadZone.revision_id,
            CadZone.page_index,
            CadZone.source,
            CadZone.generator_version,
            func.count(),
        )
        .where(CadZone.revision_id.in_(wanted))
        .group_by(
            CadZone.revision_id, CadZone.page_index, CadZone.source, CadZone.generator_version
        )
    )
    for revision_id, page_index, source, generator_version, count in zone_rows.tuples():
        info = zone_infos_by_revision[revision_id].setdefault(page_index, ZoneInfo())
        info.count += count
        info.sources.add(source)
        if source == "auto":
            info.versions.add(generator_version)

    # Ключ решения содержит идентификатор задания, поэтому наборы общие для всех ревизий.
    approvals: set[_DecisionKey] = set()
    acceptances: set[_DecisionKey] = set()
    decisions = await session.scalars(
        select(CadDecision).where(
            CadDecision.revision_id.in_(wanted),
            CadDecision.workspace_id == workspace_id,
            CadDecision.revoked_at.is_(None),
        )
    )
    for decision in decisions:
        decided = (decision.job_id, decision.attempt, decision.page_index, decision.view)
        if decision.kind == DECISION_VIEW_APPROVAL:
            approvals.add(decided)
        elif decision.kind == DECISION_MEP_ACCEPTANCE:
            acceptances.add(decided)

    remark_rows = await session.execute(
        select(
            CadRemark.job_id,
            CadRemark.attempt,
            CadRemark.page_index,
            CadRemark.view,
            func.count(),
        )
        .where(
            CadRemark.revision_id.in_(wanted),
            CadRemark.workspace_id == workspace_id,
            CadRemark.status == "open",
        )
        .group_by(CadRemark.job_id, CadRemark.attempt, CadRemark.page_index, CadRemark.view)
    )
    open_remarks: dict[_DecisionKey, int] = {
        (job_id, attempt, page_index, view): count
        for job_id, attempt, page_index, view, count in remark_rows.tuples()
    }

    return {
        revision_id: _pipeline_of(
            revision_id,
            jobs=jobs_by_revision.get(str(revision_id), []),
            calibrated=calibrated_by_revision.get(revision_id, set()),
            sheet_rows=sheet_data.rows.get(revision_id, []),
            stamp_titles=sheet_data.stamp_titles,
            passports=sheet_data.passports.get(revision_id, {}),
            zone_infos=zone_infos_by_revision.get(revision_id, {}),
            approvals=approvals,
            open_remarks=open_remarks,
            acceptances=acceptances,
            pinned=pinned,
        )
        for revision_id in wanted
    }


async def build_pipeline(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    pinned: PinnedVersions | None = None,
) -> CadPipelineRead:
    pipelines = await build_pipelines(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        revision_ids=[revision_id],
        pinned=pinned,
    )
    return pipelines[revision_id]
