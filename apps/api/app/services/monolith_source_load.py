"""Входы сверки монолита АР и КР (`monolith_source`): этажи «Здания» и опубликованные маски КР.

Только чтение и только из задания `cad_monolith_source`: API сюда не заходит. Соединение с базой на
время счёта отпущено, а том масок разбирается по листу: модель всего тома (27 МБ JSON) - это 400 МБ.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dGroupRead
from app.contracts.cad_monolith_source import CadMonolithSourceReport
from app.core.config import Settings
from app.errors import DomainError, ErrorCode
from app.models import (
    CadMonolithSheet,
    DocumentRevision,
    Job,
    Project,
    RevisionPageText,
    SheetPassport,
)
from app.models.document import Document
from app.services import (
    axes_proof,
    cad,
    cad_building3d_assembly,
    cad_mask_site,
    cad_monolith,
    cad_monolith_estimates,
    monolith_sheet_identity,
    monolith_source,
)
from app.services import cad_building3d as b3d
from app.services.cad_site_cores import transform_point
from app.services.consistency.page_texts import PAGE_TEXT_FORMAT, PageTextError, iter_page_texts
from app.services.model_sheets import normalize_label
from app.services.monolith_compare import ArSheet, open_ring
from app.services.monolith_kr_views import KrVolume, SheetCaption, each_page, kr_views
from app.services.monolith_pairs import ArFloor, Dated, KrView
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

logger = logging.getLogger(__name__)

# Монолит АР: колонны здесь считаются, хотя скопления «Здания» (`CORE_KINDS`) их не берут.
MONOLITH_KINDS: Final = frozenset({"monolith_wall", "monolith_pylon", "monolith_column"})
_FLOOR_NUMBER: Final = re.compile(r"(?<![\d,–-])(-?\d+) эт\.")
# Дата штампа: «22.05.26», «17.07.2026» или «11.2026». Номер нормы («СП 70.13330.2012») не подходит.
_DATE: Final = re.compile(
    r"(?<![\d.,])(?:(\d{1,2})\.(\d{2})\.((?:20)?\d{2})|(\d{2})\.(20\d{2}))(?![\d,])"
)
_YEARS: Final = range(2000, 2050)
_WALL_NOTE: Final = (
    "Стены сверены только по месту, толщина стен не сверялась: в контурах КР её нет. Стена "
    "другой толщины видна, когда её грань ушла дальше 50 мм или сечение всего этажа отличается "
    "больше чем на 10 %."
)
_LEVELS: Final = {
    "technical": monolith_sheet_identity.TECHNICAL,
    "roof": monolith_sheet_identity.ROOF,
    "roof_exit": monolith_sheet_identity.ROOF,
}
# Предупреждения «Здания» о листе, который не прочитать и повтором задания.
_UNREADABLE: Final = frozenset({"walls_unreadable", "walls_invalid", "partition_frame_unavailable"})
_SheetKey = tuple[uuid.UUID, int, int]


def sheet_date(text: str) -> Dated | None:
    """Год и месяц выпуска листа: самая поздняя дата штампа; дат нет - `None`."""
    found: list[Dated] = []
    for day, month, year, only_month, only_year in _DATE.findall(text):
        y, m = int(only_year or year), int(only_month or month)
        y += 2000 if y < 100 else 0
        if y in _YEARS and 1 <= m <= 12 and (not day or 1 <= int(day) <= 31):
            found.append((y, m))
    return max(found, default=None)


def _axis_lines(axes: b3d.FloorAxes) -> tuple[axes_proof.Line, ...]:
    """Оси листа прямыми. У прежнего прогона признака нет: по ним сажаем, но место не доказано."""
    if axes.lines is not None:
        return axes.lines
    return (
        *(
            axes_proof.Line(normalize_label(label), (x, 0.0), (x, 1.0), False)
            for label, x in axes.vertical.items()
        ),
        *(
            axes_proof.Line(normalize_label(label), (0.0, y), (1.0, y), False)
            for label, y in axes.horizontal.items()
        ),
        *(
            axes_proof.Line(
                normalize_label(axis.label),
                axis.point_mm,
                (axis.point_mm[0] + axis.direction[0], axis.point_mm[1] + axis.direction[1]),
                False,
            )
            for axis in axes.oblique
        ),
    )


def ar_sheet(key: str, floor: CadBuilding3dFloorRead, item: b3d._SheetFloor) -> ArSheet:
    """План АР в той же системе, в которой «Здание» отдаёт его стены."""

    def place(x: float, y: float) -> tuple[float, float]:
        return transform_point(x, y, floor.rotation_deg, *floor.offset_mm)

    def rings(kinds: frozenset[str]) -> tuple[list[list[tuple[float, float]]], ...]:
        return tuple(
            [open_ring([(x, y) for x, y in ring]) for ring in (wall.shell, *wall.holes)]
            for wall in floor.walls or ()
            if wall.kind in kinds
        )

    slab = None
    if floor.outline_source == "slab":
        slab = tuple(
            [open_ring([(x, y) for x, y in ring])] for ring in (floor.outline, *floor.outline_parts)
        )
    known = item.slab_read and floor.slab_thickness_known
    return ArSheet(
        key,
        rings(MONOLITH_KINDS),
        rings(frozenset({"masonry"})),
        slab,
        floor.slab_thickness_mm if known else None,
        tuple(line.moved(place) for line in _axis_lines(item.axes)),
        item.axes.lines is not None,
    )


def ar_floors(
    floors: Sequence[CadBuilding3dFloorRead],
    sheets: Mapping[_SheetKey, tuple[b3d.SheetRef, b3d._SheetFloor]],
    dates: Mapping[tuple[uuid.UUID, int], Dated],
    placed: frozenset[str] = frozenset(),
) -> list[ArFloor]:
    """Этажи «Здания» по планам АР; планы самого раздела КР сравнивать с масками КР незачем.
    `placed` - здания, чьё место на объекте доказано осями."""
    plans: dict[_SheetKey, ArSheet] = {}
    result: list[ArFloor] = []
    for index, floor in enumerate(floors):
        address = (floor.revision_id, floor.page_index, floor.view)
        ref, item = sheets[address]
        if ref.section == "kr":
            continue
        if address not in plans:
            plans[address] = ar_sheet(":".join(map(str, address)), floor, item)
        number = _FLOOR_NUMBER.search(floor.label)
        special = _LEVELS.get(floor.kind or "") or monolith_sheet_identity.special_level(
            floor.label
        )
        result.append(
            ArFloor(
                key=f"{index}",
                group_key=floor.group_key,
                group_label=floor.group_label,
                label=floor.label,
                number=int(number.group(1)) if number else None,
                level_mm=floor.base_z_mm if floor.elevation_known else None,
                revision_id=floor.revision_id,
                page=floor.page_index + 1,
                typical=floor.typical_of is not None,
                axes_confirmed=floor.alignment_axes_confirmed,
                dated=dates.get((floor.revision_id, floor.page_index + 1)),
                sheet=plans[address],
                sections=monolith_sheet_identity.section_field(floor.section)
                or monolith_sheet_identity.sections(floor.group_label),
                special=None if number else special,
                placed=floor.group_key in placed,
            )
        )
    return result


def ar_notes(items: Iterable[tuple[b3d.SheetRef, b3d._SheetFloor]]) -> tuple[list[str], bool]:
    """Примечания о листах АР, которые «Здание» не прочитало, и есть ли в расчёте планы АР вообще:
    непрочитанный или ещё не посчитанный план - это не «планов нет»."""
    notes: list[str] = []
    present = False
    for ref, item in items:
        if ref.section == "kr" or item.service is not None:
            continue
        present = True
        if item.floor is None:
            notes += [w.message for w in item.warnings if w.code in _UNREADABLE]
        elif item.axes.message == b3d.MESSAGE_FRAME_UNREADABLE:
            notes.append(f"{ref.label}: {item.axes.message}, осей у плана нет")
    return notes, present


async def _volumes(
    session: AsyncSession, project: Project
) -> tuple[list[KrVolume], list[str], list[str]]:
    """Тома КР проекта с опубликованным авторазбором, причины по остальным и те из них, где может
    лежать лист нужного этажа."""
    volumes: list[KrVolume] = []
    notes: list[str] = []
    unread: list[str] = []
    for row in await cad_monolith_estimates.volumes(session, project):
        if row.published_job_id is None and not row.suggested:
            continue
        revision = await session.get_one(DocumentRevision, row.revision_id)
        document = await session.get_one(Document, revision.document_id)
        # То же правило, что у расчёта: выбор человека, а без него - раздел по имени файла.
        if not document.include_in_calc:
            notes.append(
                f"{row.filename}: документ убран из расчёта"
                if document.include_in_calc_override is False
                else f"{row.filename}: раздел документа не определён, в расчёт он не входит"
            )
            continue
        if row.published_job_id is None:
            notes.append(f"{row.filename}: листы КР не разобраны, в сверку том не вошёл")
            unread.append(row.filename)
            continue
        job = await session.get_one(Job, row.published_job_id)
        result = cad.current_result(job)
        sha = result.get("monolith_pages_sha256")
        if job.payload.get("stage_mode") != "auto_masks" or not isinstance(sha, str):
            notes.append(f"{row.filename}: нужен авторазбор тома, в срезе масок нет отметок")
            unread.append(row.filename)
            continue
        sheets = list(
            await session.scalars(
                select(CadMonolithSheet).where(CadMonolithSheet.revision_id == revision.id)
            )
        )
        volumes.append(
            KrVolume(
                revision,
                job,
                sha,
                tuple(sorted(cad_monolith._int_pages(result.get("processed_pages")))),
                {sheet.page_index: sheet.mask_status for sheet in sheets},
                frozenset(s.page_index for s in sheets if cad_monolith._row_has_masks(s)),
                frozenset(cad_monolith._int_pages(result.get("region_axis_pages"))),
            )
        )
    return volumes, notes, unread


async def _captions(
    session: AsyncSession, revisions: set[uuid.UUID]
) -> dict[tuple[uuid.UUID, int], SheetCaption]:
    """Подписи листов из паспортов: в них уже сведены штамп и заголовок."""
    rows = await session.execute(
        select(
            SheetPassport.revision_id,
            SheetPassport.page_index,
            SheetPassport.title,
            SheetPassport.level_from,
            SheetPassport.level_from_ordinal,
            SheetPassport.level_to_ordinal,
            SheetPassport.section,
        ).where(SheetPassport.revision_id.in_(revisions), SheetPassport.status != "rejected")
    )
    return {
        (revision, page + 1): SheetCaption(
            tuple(text for text in (title, level) if text),
            None if low is None else (low, low if high is None else high),
            section,
        )
        for revision, page, title, level, low, high, section in rows
    }


async def _kr_lines(
    storage: ObjectStorage, refs: Iterable[b3d.SheetRef], revisions: set[uuid.UUID]
) -> dict[tuple[uuid.UUID, int], list[axes_proof.Line]]:
    """Оси листов КР, прошедших через «PDF → CAD», с признаком подтверждения, pt страницы."""
    gate = asyncio.Semaphore(b3d.READ_CONCURRENCY)

    async def read(ref: b3d.SheetRef) -> tuple[axes_proof.Line, ...] | None:
        raw, _problem = await b3d.read_walls(storage, ref, gate)
        return axes_proof.sheet_lines(raw)

    mine = [ref for ref in refs if ref.revision_id in revisions and ref.walls_key is not None]
    found: dict[tuple[uuid.UUID, int], list[axes_proof.Line]] = {}
    for ref, lines in zip(mine, await asyncio.gather(*map(read, mine)), strict=True):
        if lines is not None:
            found.setdefault((ref.revision_id, ref.page_index + 1), []).extend(lines)
    return found


async def _dates(
    storage: ObjectStorage, settings: Settings, rows: Iterable[tuple[uuid.UUID, str]]
) -> dict[tuple[uuid.UUID, int], Dated]:
    """Даты листов из сохранённого текста страниц (ревизия и ключ); текста нет - даты просто нет."""
    limit = settings.sheet_passport_page_text_max_mb * 1024 * 1024
    dates: dict[tuple[uuid.UUID, int], Dated] = {}
    for revision, key in rows:
        try:
            async for page in iter_page_texts(storage, key, max_bytes=limit):
                if (dated := sheet_date(page.text)) is not None:
                    dates[(revision, page.page_index + 1)] = dated
        except (PageTextError, ObjectNotFoundError):
            logger.warning("Текст страниц ревизии %s не читается", revision)
    return dates


def _group_note(groups: Sequence[CadBuilding3dGroupRead]) -> list[str]:
    loose = [g.label for g in groups if not g.placement_axes_confirmed]
    if not loose or len(groups) < 2:
        return []
    return [
        "Место здания на площадке не подтверждено осями. Лист КР встаёт на оси самого листа АР, "
        "поэтому сравнить можно, но марки осей без номера секции, общие с другим зданием, секцию "
        f"не доказывают: {', '.join(loose)}"
    ]


async def _views(
    storage: ObjectStorage,
    volume: KrVolume,
    lines: Mapping[int, Sequence[axes_proof.Line]],
    dates: Mapping[tuple[uuid.UUID, int], Dated],
    captions: Mapping[tuple[uuid.UUID, int], SheetCaption],
) -> list[KrView]:
    """Прочитать и разобрать один том; после ответа сырой файл в памяти не остаётся."""
    raw = await cad_mask_site.auto_artifact(storage, volume.job, volume.revision.id, volume.sha256)

    def parse() -> list[KrView]:
        if hashlib.sha256(raw).hexdigest() != volume.sha256:
            raise ValueError("Повреждён комплект масок")
        return kr_views(volume, each_page(raw), lines, dates, captions)

    return await asyncio.to_thread(parse)


async def read(
    session: AsyncSession, storage: ObjectStorage, settings: Settings, project: Project
) -> CadMonolithSourceReport:
    """Отчёт по проекту. Итогов не меняет и ничего не сохраняет.

    Разовый сбой хранилища - отказ `STORAGE_UNAVAILABLE`: отчёт без листа, осей или тома был бы
    неверным и лёг бы поверх верного. Битый файл повтором не лечится: он назван в примечаниях.

    Сессию закрывает сам: дальше базы идут чтение хранилища и счёт на десятки секунд. Закрытие
    отвязывает от неё все объекты, поэтому сессия должна быть своя, а не та, что ведёт задание.
    """
    volumes, notes, unread = await _volumes(session, project)
    if not volumes:
        notes.append("Разобранных листов КР в расчёте нет: сравнивать не с чем")
        return monolith_source.resolve([], [], notes)
    assembly = await cad_building3d_assembly.assemble_building3d(
        session,
        storage,
        workspace_id=project.workspace_id,
        project_id=project.id,
        include_walls=True,
    )
    if any(item.storage_failed for _ref, item in assembly.sheets.values()):
        raise StorageUnavailableError("Лист АР не прочитан: хранилище не ответило")
    ar_unread, ar_present = ar_notes(assembly.sheets.values())
    notes += ar_unread
    known = {volume.revision.id for volume in volumes}
    refs = [ref for ref, _item in assembly.sheets.values()]
    captions = await _captions(session, known)
    texts = [
        (row.revision_id, row.storage_key)
        for row in await session.scalars(
            select(RevisionPageText).where(
                RevisionPageText.revision_id.in_(known | {ref.revision_id for ref in refs}),
                RevisionPageText.format == PAGE_TEXT_FORMAT,
            )
        )
    ]
    await session.close()

    lines = await _kr_lines(storage, [*refs, *(e.sheet for e in assembly.excluded)], known)
    dates = await _dates(storage, settings, texts)
    groups = assembly.building.groups
    floors = await asyncio.to_thread(
        ar_floors,
        assembly.building.floors,
        assembly.sheets,
        dates,
        frozenset(group.key for group in groups if group.placement_axes_confirmed),
    )
    # Стены этажей в контракте 3D больше не нужны: у сверки свои контуры.
    del assembly, refs
    views: list[KrView] = []
    for volume in volumes:
        own = {page: rows for (rid, page), rows in lines.items() if rid == volume.revision.id}
        try:
            views += await _views(storage, volume, own, dates, captions)
        except (ValueError, DomainError, ObjectNotFoundError) as error:
            if isinstance(error, DomainError) and error.code == ErrorCode.STORAGE_UNAVAILABLE:
                raise
            name = volume.revision.source_filename
            logger.warning("Маски КР ревизии %s не читаются", volume.revision.id, exc_info=True)
            notes.append(f"{name}: контуры тома не читаются, перезапустите разбор")
            unread.append(name)
    if not ar_present:
        notes.append("В расчёте нет планов АР: монолит этажей и так считается по КР")
    elif not floors and not ar_unread:
        notes.append("Конструкции планов АР не посчитаны: сравнивать не с чем")
    return await asyncio.to_thread(
        monolith_source.resolve, floors, views, [*notes, *_group_note(groups), _WALL_NOTE], unread
    )
