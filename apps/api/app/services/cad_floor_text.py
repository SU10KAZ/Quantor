"""Цитаты из готового распознавания той же ревизии КР. Только для диагностики."""

import asyncio
import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_floor_check import CadFloorTextRead
from app.contracts.cad_slab_preview import CadSlabFloorRead
from app.models import Region, Sheet

_TITLE = re.compile(r"наименование листа:\s*([^|\n]{1,250})", re.I)
_PAGE = re.compile(r"^#{1,6}\s+Page\s+\d+\b.*$", re.I | re.M)
_BUILDING = re.compile(r"\bкорпус(?:а)?\s*№?\s*([\w-]+)", re.I)
_LEVEL = r"([+-]?\d{1,3}[.,]\d{3})"
_TABLE = re.compile(rf"^\|\s*этаж\s+(\d{{1,3}})\s*\|\s*{_LEVEL}\s*\|$", re.I)
_HEADER = re.compile(r"^корпус\s*№?\s*([\w-]+)\s*(?:\([^)]{1,60}\))?\s*:?$", re.I)
_FLOORS = re.compile(
    r"(?<![\d.,+−-])\+?(\d{1,3})\s*(?:-?\s*(?:го|й|ый|ой|м))?"
    r"(?:\s*(по|до|и|[-–—])\s*\+?(\d{1,3})\s*(?:-?\s*(?:го|й|ый|ой|м))?)?"
    r"\s*этаж(?:а|ей|и|е)?\b",
    re.I,
)
_TOP = re.compile(rf"\b(?:отм\.?|отметке)\s*{_LEVEL}(?!\d)", re.I)
_THICKNESS = re.compile(r"(?:\||[-–—]|толщиной|толщина)\s*[-–—]?\s*(\d{2,4})\s*мм\s*[.;|]*$", re.I)

type Block = tuple[int, UUID, str, str]


def _mm(mark: str) -> int:
    return int(mark.replace(",", "").replace(".", ""))


def _scope(line: str) -> set[int]:
    matches = list(_FLOORS.finditer(line))
    if len(matches) != 1:
        return set()
    a, join, b = matches[0].groups()
    lo, hi = int(a), int(b or a)
    if join == "и":
        return {lo, hi}
    return set(range(lo, hi + 1))


def is_floor_plan(title: str | None, grid: str, floor: int) -> bool:
    if not title or "план" not in title.casefold() or _scope(title) != {floor}:
        return False
    grids = _BUILDING.findall(title.casefold())
    return not grids or grids == [grid.casefold()]


def _notes(block: Block, grid: str, targets: set[int]) -> list[tuple[bool, CadFloorTextRead]]:
    page, region_id, _, body = block
    found = []
    in_grid = active = False
    for raw in body.splitlines():
        line = raw.replace("**", "").strip()
        if not line or line.startswith(">") or len(line) > 400:
            continue
        heading = line.lstrip("# ").strip()
        if match := _HEADER.fullmatch(heading):
            in_grid = match[1].casefold() == grid.casefold()
            active = False
        elif in_grid and re.match(r"толщин[аы]\s+плит\b", heading, re.I):
            active = True
        elif line.startswith("#") or _BUILDING.search(line):
            in_grid = active = False
        elif active:
            entry = line.lstrip("| •-–—")
            if not re.match(r"плит[аы]\b", entry, re.I):
                if entry.strip("|:- ") and not entry.casefold().startswith(
                    ("с локальными утолщениями", "вместе с толщиной перекрытия")
                ):
                    active = False
                continue
            floors = _scope(entry)
            thickness = _THICKNESS.search(line)
            marks = _TOP.findall(line)
            if (
                not thickness
                or len(marks) > 1
                or "http" in line.casefold()
                or (re.search(r"капител|утолщен", entry, re.I) and not thickness[0].startswith("|"))
            ):
                continue
            for floor in sorted(floors & targets):
                found.append(
                    (
                        len(floors) == 1,
                        CadFloorTextRead(
                            page=page,
                            region_id=region_id,
                            kind="slab_note",
                            status="context",
                            floor=floor,
                            top_mm=_mm(marks[0]) if marks and len(floors) == 1 else None,
                            thickness_mm=int(thickness[1]),
                            quote=line,
                        ),
                    )
                )
    return found


def extract(
    blocks: Sequence[Block],
    row: CadSlabFloorRead,
    gaps: set[int] | None,
) -> list[CadFloorTextRead]:
    page = int(row.view.split(".")[0])
    found: list[CadFloorTextRead] = []
    notes: list[tuple[bool, CadFloorTextRead]] = []
    titles: dict[str, UUID] = {}
    tables: list[tuple[UUID, str]] = []
    for n, rid, kind, raw in blocks:
        # У последнего блока бывает хвост экспорта уже со следующего листа.
        body = _PAGE.split(raw, maxsplit=1)[0]
        if kind in ("text", "table"):
            targets = {row.floor} | (gaps or set())
            notes.extend(_notes((n, rid, kind, body), row.grid, targets))
            if n == page:
                tables.append((rid, body))
        if n == page:
            for match in _TITLE.finditer(body.replace("**", "")):
                if "http" not in match[1].casefold():
                    titles.setdefault(match[1].strip(), rid)
    for title, rid in titles.items():
        grids = _BUILDING.findall(title)
        floors = _scope(title)
        if len(grids) != 1 or not floors or "план" not in title.casefold():
            continue
        matches = row.grid.casefold() == grids[0].casefold() and row.floor in floors
        found.append(
            CadFloorTextRead(
                page=page,
                region_id=rid,
                kind="title",
                floor=row.floor,
                status="context" if len(titles) > 1 else "match" if matches else "conflict",
                quote=title,
            )
        )
    # Штамп дублируется в crop. Таблица на листе без однозначного штампа
    # не связывается с корпусом. Легенда и свободные описания картинок не числа.
    if len(titles) == len(found) == 1 and found[0].status == "match":
        for rid, body in tables:
            header = False
            for raw in body.splitlines():
                line = raw.replace("**", "").strip()
                if "условные обозначения" in line.casefold():
                    break
                if not line.startswith("|"):
                    header = False
                elif re.fullmatch(r"\|\s*этаж\s*\|\s*отм\.?\s+верха плиты\s*\|", line, re.I):
                    header = True
                elif header and (m := _TABLE.fullmatch(line)) and int(m[1]) == row.floor:
                    z = _mm(m[2])
                    found.append(
                        CadFloorTextRead(
                            page=page,
                            region_id=rid,
                            kind="level_table",
                            floor=row.floor,
                            status="match" if z == row.top_mm else "conflict",
                            top_mm=z,
                            quote=line,
                        )
                    )
    exact = any(single and item.floor == row.floor for single, item in notes)
    for single, item in notes:
        if item.floor != row.floor:
            if not single:
                continue
            item.kind = "gap"
        elif single or not exact:
            matches = item.thickness_mm == row.thickness_mm and item.top_mm in (None, row.top_mm)
            item.status = "match" if matches else "conflict"
        found.append(item)
    found.sort(key=lambda item: item.status != "conflict")
    return found[:16]


async def read(
    session: AsyncSession,
    revision: UUID,
    row: CadSlabFloorRead,
    gaps: set[int] | None,
) -> list[CadFloorTextRead]:
    page_index = int(row.view.split(".")[0]) - 1
    md = Region.raw_content_md
    rows = await session.execute(
        select(Sheet.page_index, Region.id, Region.block_type, func.left(md, 32768))
        .join(Region, Region.sheet_id == Sheet.id)
        .where(
            Sheet.revision_id == revision,
            Region.recognition_status == "recognized",
            md.is_not(None),
            or_(
                Sheet.page_index == page_index,
                Region.block_type.in_(["text", "table"])
                & md.ilike("%толщин%плит%")
                & md.ilike("%корпус%"),
            ),
        )
        .order_by(
            (Sheet.page_index == page_index).desc(), Sheet.page_index, Region.ordinal, Region.id
        )
        .limit(128)
    )
    blocks = [(idx + 1, rid, kind, body) for idx, rid, kind, body in rows]
    return await asyncio.to_thread(extract, blocks, row, gaps)
