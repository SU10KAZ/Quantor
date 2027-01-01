"""Типовой лист с одной отметкой: «План 11-14 этажей на примере 11 этажа на отм. +34,950».

Заголовок (или знаки самого плана) даёт отметку одного этажа - первого в перечне, остальные ставить
не от чего. Разность отметок берётся:

1. из схем КР корпуса: «Ведомость отметок» и марки плит (`plan_evidence.tops_mm` масок монолита).
   Верх плиты КР отличается от чистого пола АР на пирог пола, поэтому берутся только разности от
   этажа листа, а сам этаж листа обязан сойтись с КР в пределах `KR_ANCHOR_TOLERANCE_MM`;
2. нет в КР - от отметки следующего плана корпуса, если этажи делят расстояние на равные шаги и
   такой шаг у корпуса уже есть. Высокий последний этаж шаг не проходит: он не усредняется.

Иначе этаж не ставится, предупреждение называет его. Объёмы от этого не зависят: копии - для 3D.
"""

from __future__ import annotations

import dataclasses
import logging
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from itertools import pairwise
from typing import Final

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dWarningRead
from app.contracts.cad_constructions import CadSheetFloorTitle
from app.contracts.cad_monolith import MonolithPagesFile
from app.models import Document, DocumentRevision
from app.services import cad, cad_monolith, cad_project_levels, sheet_passports
from app.services import cad_building3d as b3d
from app.services.cad_floor_title import floors_text, format_floor_title
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

logger = logging.getLogger(__name__)

# (корпус, этаж) -> верх плиты по КР, мм.
Tops = Mapping[tuple[str, int], int]

# Сдвиг этажа по высоте вместе со стенами, окнами и участками плиты.
Lift = Callable[[CadBuilding3dFloorRead, int], CadBuilding3dFloorRead]

# Пирог пола: чистый пол АР выше верха плиты КР не больше этого.
KR_ANCHOR_TOLERANCE_MM: Final = 400
STEP_MIN_MM: Final = 2400
STEP_MAX_MM: Final = 6000
_CACHE_MAX: Final = 32
_cache: OrderedDict[str, dict[tuple[str, int], int]] = OrderedDict()


def tops_of(document: MonolithPagesFile) -> dict[tuple[str, int], int]:
    """Верх плит этажей тома КР. Спорная отметка (два листа пишут разное) не берётся."""
    found: dict[tuple[str, int], set[int]] = {}
    for page in document.pages:
        evidence = page.diagnostics.plan_evidence
        if evidence is None or evidence.conflict:
            continue
        grids = {
            grid
            for c in page.diagnostics.region_candidates
            if c.roi == evidence.roi and c.axes is not None
            for grid in c.building_axes
        }
        corps = cad_project_levels.corps_key(next(iter(grids))) if len(grids) == 1 else None
        if corps is None:
            continue
        for floor, top_mm in evidence.tops_mm.items():
            found.setdefault((corps, int(floor)), set()).add(top_mm)
    return {key: next(iter(tops)) for key, tops in found.items() if len(tops) == 1}


@dataclasses.dataclass(frozen=True)
class MaskPages:
    """Страницы опубликованных масок тома КР в хранилище: входят в ключ готового ответа «Здания»."""

    sha256: str
    key: str


async def mask_pages(
    session: AsyncSession, *, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> tuple[MaskPages, ...]:
    """Опубликованные маски КР последних ревизий томов, включённых в расчёт."""
    revisions = [
        r.id for r in await sheet_passports.latest_pdf_revisions(session, project_id=project_id)
    ]
    rows = (
        await session.execute(
            select(DocumentRevision, Document)
            .join(Document, Document.id == DocumentRevision.document_id)
            .where(DocumentRevision.id.in_(revisions), Document.project_id == project_id)
        )
    ).all()
    found: set[tuple[str, str]] = set()
    for revision, document in rows:
        if not document.include_in_calc:
            continue
        job = await cad_monolith.published_masks(
            session,
            await cad_monolith.latest_job(
                session,
                workspace_id=workspace_id,
                project_id=project_id,
                revision_id=revision.id,
            ),
        )
        artifact = cad.find_artifact(job, cad_monolith.MONOLITH_PAGES_JSON) if job else None
        digest, key = (artifact or {}).get("sha256"), (artifact or {}).get("key")
        if isinstance(digest, str) and isinstance(key, str):
            found.add((digest, key))
    return tuple(MaskPages(digest, key) for digest, key in sorted(found))


async def load_tops(
    storage: ObjectStorage, pages: Sequence[MaskPages]
) -> tuple[dict[tuple[str, int], int], bool]:
    """Отметки плит по маскам КР и признак, что прочитаны все тома."""
    merged: dict[tuple[str, int], set[int]] = {}
    complete = True
    for item in pages:
        tops = await _page_tops(storage, item)
        if tops is None:
            complete = False
            continue
        for key, top_mm in tops.items():
            merged.setdefault(key, set()).add(top_mm)
    return {key: next(iter(tops)) for key, tops in merged.items() if len(tops) == 1}, complete


async def _page_tops(storage: ObjectStorage, item: MaskPages) -> dict[tuple[str, int], int] | None:
    digest = item.sha256
    if digest in _cache:
        _cache.move_to_end(digest)
        return _cache[digest]
    try:
        raw = b"".join([chunk async for chunk in storage.iter_stream(item.key)])
        tops = tops_of(MonolithPagesFile.model_validate_json(raw))
    except (ObjectNotFoundError, StorageUnavailableError, ValidationError):
        # Без КР здание строится по прежним правилам: типовые этажи назовёт предупреждение.
        logger.warning("cad_building3d_kr_levels_unreadable", extra={"sha256": digest})
        return None
    _cache[digest] = tops
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return tops


def typical_label(floor: CadBuilding3dFloorRead, number: int, sheet_floors: str) -> str:
    title = CadSheetFloorTitle(
        corps=floor.corps, section=floor.section, floors=[str(number)], kind=floor.kind
    )
    return f"{format_floor_title(title, floor.label)} (по листу «{sheet_floors} эт.»)"


def needed(loaded: Sequence[b3d._SheetFloor]) -> bool:
    """Есть ли неразнесённый типовой лист или лист без отметки в заголовке: иначе КР не читаются."""
    return any(
        item.floor is not None
        and item.title_floors
        and (not item.title_marked or (len(item.title_floors) > 1 and item.typical is None))
        for item in loaded
    )


def _numbers(item: b3d._SheetFloor) -> list[int]:
    return [int(f) for f in item.title_floors if f.lstrip("-").isdigit()]


def _steps(levels: Mapping[int, int]) -> set[int]:
    return {levels[b] - levels[a] for a, b in pairwise(sorted(levels)) if b == a + 1}


def floor_deltas(
    floors: Sequence[int], own_z: int, tops: Mapping[int, int], marks: Mapping[int, int]
) -> dict[int, int]:
    """Разность отметки с этажом листа (первым в заголовке) для остальных этажей, мм.

    `tops` - верх плит корпуса по КР, `marks` - отметки этажей планов этого корпуса.
    """
    own = floors[0]
    out: dict[int, int] = {}
    if own in tops and abs(own_z - tops[own]) <= KR_ANCHOR_TOLERANCE_MM:
        out = {f: tops[f] - tops[own] for f in floors[1:] if f in tops}
    left = [f for f in floors[1:] if f not in out]
    above = min((f for f in marks if f > max(floors)), default=None)
    if left and above is not None:
        gap = marks[above] - own_z
        count = above - own
        step = gap // count
        even = gap % count == 0 and STEP_MIN_MM <= step <= STEP_MAX_MM
        if even and step in _steps(tops) | _steps(marks):
            out.update({f: step * (f - own) for f in left})
    return {f: d for f, d in out.items() if (d > 0) == (f > own) and d != 0}


def anchored(loaded: Sequence[b3d._SheetFloor], tops: Tops, lift: Lift) -> list[b3d._SheetFloor]:
    """Отметка по знакам плана сверяется с КР: знак площадки лестницы стоит на полэтажа ниже.

    Лист с отметкой в заголовке не трогается: её дал сам лист. Нет этажа в КР - остаётся как было.
    """
    out: list[b3d._SheetFloor] = []
    for item in loaded:
        floors, floor = _numbers(item), item.floor
        corps = None if floor is None else cad_project_levels.corps_key(floor.corps)
        if floor is None or corps is None or item.title_marked or not floors:
            out.append(item)
            continue
        top = tops.get((corps, floors[0]))
        if top is None or (
            floor.elevation_known and abs(floor.base_z_mm - top) <= KR_ANCHOR_TOLERANCE_MM
        ):
            out.append(item)
            continue
        text = f"{floor.label}: отметка этажа {top / 1000:+.3f} по схемам КР"
        if floor.elevation_known:
            text += f" вместо {floor.base_z_mm / 1000:+.3f} по знакам отметок плана"
        moved = lift(floor, top - floor.base_z_mm).model_copy(update={"elevation_known": True})
        warning = CadBuilding3dWarningRead(code="floor_elevation_project", message=f"{text}.")
        out.append(dataclasses.replace(item, floor=moved, warnings=(*item.warnings, warning)))
    return out


def spread(loaded: Sequence[b3d._SheetFloor], tops: Tops) -> list[b3d._SheetFloor]:
    """Типовые листы с одной отметкой в заголовке: этажи листа на своих отметках."""
    marks: dict[str, dict[int, int]] = {}
    for item in loaded:
        floors = _numbers(item)
        if item.floor is None or not item.floor.elevation_known:
            continue
        corps = cad_project_levels.corps_key(item.floor.corps)
        if corps is not None and floors:
            marks.setdefault(corps, {}).setdefault(floors[0], item.floor.base_z_mm)
    out: list[b3d._SheetFloor] = []
    for item in loaded:
        floors, floor = _numbers(item), item.floor
        corps = None if floor is None else cad_project_levels.corps_key(floor.corps)
        if (
            floor is None
            or corps is None
            or item.typical is not None
            or not floor.elevation_known
            or len(floors) < 2
        ):
            out.append(item)
            continue
        deltas = floor_deltas(
            floors,
            floor.base_z_mm,
            {f: z for (c, f), z in tops.items() if c == corps},
            marks.get(corps, {}),
        )
        sheet = floors_text([str(f) for f in floors]) or ""
        warnings = [w for w in item.warnings if w.code != "typical_floors_unplaced"]
        missing = [str(f) for f in floors[1:] if f not in deltas]
        if missing:
            warnings.append(
                CadBuilding3dWarningRead(
                    code="typical_floors_unplaced",
                    message=f"{floor.label}: этажи {', '.join(missing)} не показаны: их отметок "
                    "нет ни в заголовке плана, ни в схемах КР.",
                )
            )
        typical = b3d.TypicalPlan(
            typical_label(floor, floors[0], sheet),
            tuple((typical_label(floor, f, sheet), d) for f, d in sorted(deltas.items())),
        )
        out.append(
            dataclasses.replace(item, typical=typical if deltas else None, warnings=tuple(warnings))
        )
    return out
