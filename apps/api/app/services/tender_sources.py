"""Листы-источники расчётов: с какого листа проекта взяты строки, места и сети (ADR-0086).

Свод листов строится по столбцу `sources` действующих версий. Открытый лист читает из хранилища
файл листа и файлы видов его планов и переносит геометрию из мм вида в кадр листа: начало — левый
верхний угол страницы, X вправо, Y вверх.
"""

from __future__ import annotations

import asyncio
import itertools
import math
import statistics
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.tender_exchange import (
    CalcDiscipline,
    CalcElement,
    CalcPolyline,
    CalcProduct,
    CalcSourcePlace,
    CalcSourceSheet,
    CalcViewFile,
    SourceKind,
    TenderQuantityRowRead,
    TenderSourceCalcRead,
    TenderSourceMarkRead,
    TenderSourcePlaceRead,
    TenderSourceSheetDetailRead,
    TenderSourceSheetRead,
    TenderSourceViewRead,
)
from app.models import TenderCalc, TenderCalcVersion
from app.models.tender_exchange import TENDER_DISCIPLINES
from app.services import tender_calc
from app.storage.base import ObjectStorage

# Запас вокруг прямоугольника плана при отборе объектов, точки PDF.
AREA_MARGIN_PT: Final = 20.0
_ID_LIMIT: Final = 128
# Запас под суффикс: по такому началу id ведётся счётчик повторов.
_ID_STEM: Final = _ID_LIMIT - 8
_DISCIPLINE: Final[TypeAdapter[CalcDiscipline]] = TypeAdapter(CalcDiscipline)
_KIND: Final[TypeAdapter[SourceKind]] = TypeAdapter(SourceKind)


def _is_sheet(entry: dict[str, Any], revision_id: uuid.UUID, page_index: int) -> bool:
    return str(entry["revision_id"]) == str(revision_id) and entry["page_index"] == page_index


# --------------------------------------------------------------------------- свод листов


@dataclass(slots=True)
class _Summary:
    title: str
    kind: SourceKind
    disciplines: set[str]
    places: dict[str, None]
    views: dict[tuple[str, str], None]
    calcs: int = 0
    rows: int = 0
    marks: int = 0


async def source_sheets(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID | None = None,
) -> list[TenderSourceSheetRead]:
    """Листы действующих расчётов проекта; хранилище не читается."""
    result = await session.execute(
        select(TenderCalc.discipline, TenderCalcVersion.sources)
        .join(TenderCalc, TenderCalcVersion.calc_id == TenderCalc.id)
        .where(
            TenderCalc.workspace_id == workspace_id,
            TenderCalc.project_id == project_id,
            TenderCalcVersion.status == "active",
        )
        .order_by(TenderCalc.discipline, TenderCalc.system, TenderCalc.title)
    )
    found: dict[tuple[uuid.UUID, int], _Summary] = {}
    for discipline, sources in result.tuples().all():
        for entry in sources:
            key = (uuid.UUID(str(entry["revision_id"])), int(entry["page_index"]))
            if revision_id is not None and key[0] != revision_id:
                continue
            sheet = found.get(key)
            if sheet is None:
                sheet = found[key] = _Summary(
                    title=str(entry["title"]),
                    kind=_KIND.validate_python(entry["kind"]),
                    disciplines=set(),
                    places={},
                    views={},
                )
            sheet.disciplines.add(discipline)
            sheet.places.update(dict.fromkeys(str(place["label"]) for place in entry["places"]))
            sheet.views.update(
                dict.fromkeys(
                    (str(place["view_key"]), str(place["label"])) for place in entry["places"]
                )
            )
            sheet.calcs += 1
            sheet.rows += int(entry["codes"])
            sheet.marks += int(entry["marks"])
    return [
        TenderSourceSheetRead(
            revision_id=key[0],
            page_index=key[1],
            title=sheet.title,
            kind=sheet.kind,
            disciplines=[
                _DISCIPLINE.validate_python(name)
                for name in TENDER_DISCIPLINES
                if name in sheet.disciplines
            ],
            places=list(sheet.places),
            views=[
                TenderSourceViewRead(view_key=view_key, label=label)
                for view_key, label in sheet.views
            ],
            calcs=sheet.calcs,
            rows=sheet.rows,
            marks=sheet.marks,
        )
        for key, sheet in sorted(found.items())
    ]


# --------------------------------------------------------------------------- открытый лист


def _sheet_scale(places: Sequence[CalcSourcePlace]) -> float:
    """Мм кадра листа на точку PDF: медиана масштабов планов, без планов - 1."""
    scales: list[float] = []
    for place in places:
        a, b, _c, d, e, _f = place.mm_from_pt
        scales.append(math.sqrt(abs(a * e - b * d)))
    return statistics.median(scales) if scales else 1.0


@dataclass(frozen=True, slots=True)
class _PlaceMap:
    """Перевод мм вида в точки листа (обратный `mm_from_pt`) и в кадр листа."""

    place: CalcSourcePlace
    mm_per_pt: float

    def _inverse(self, x: float, y: float) -> tuple[float, float]:
        a, b, _c, d, e, _f = self.place.mm_from_pt
        det = a * e - b * d
        return (e * x - b * y) / det, (a * y - d * x) / det

    def to_pt(self, point: Sequence[int]) -> tuple[float, float]:
        _a, _b, c, _d, _e, f = self.place.mm_from_pt
        return self._inverse(point[0] - c, point[1] - f)

    def _area(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.place.area_pt
        return (
            x0 - AREA_MARGIN_PT,
            y0 - AREA_MARGIN_PT,
            x1 + AREA_MARGIN_PT,
            y1 + AREA_MARGIN_PT,
        )

    def in_area(self, point: Sequence[int]) -> bool:
        x, y = self.to_pt(point)
        x0, y0, x1, y1 = self._area()
        return x0 <= x <= x1 and y0 <= y <= y1

    def crosses_area(self, points: Sequence[Sequence[int]]) -> bool:
        """Хотя бы один отрезок линии задевает план, даже без вершин внутри него."""
        area = self._area()
        return any(
            _segment_crosses(start, end, area)
            for start, end in itertools.pairwise(self.to_pt(point) for point in points)
        )

    def turned(self) -> bool:
        """План повёрнут ближе к 90° или 270°: оси вида на листе поменялись местами."""
        x, y = self._inverse(1, 0)
        return abs(y) > abs(x)

    def point(self, point: Sequence[int]) -> list[int]:
        x, y = self.to_pt(point)
        return [round(x * self.mm_per_pt), round(-y * self.mm_per_pt), point[2]]

    def vector(self, vector: Sequence[int]) -> list[int]:
        """Направление в кадре листа: поворот без масштаба, длина сохраняется."""
        x, y = self._inverse(vector[0], vector[1])
        length = math.hypot(x, y)
        scale = math.hypot(vector[0], vector[1]) / length if length else 0.0
        return [round(x * scale), round(-y * scale), vector[2]]

    def shows(self, floors: list[str] | None) -> bool:
        return floors is None or not set(floors).isdisjoint(self.place.floors)


def _segment_crosses(
    start: tuple[float, float], end: tuple[float, float], area: tuple[float, float, float, float]
) -> bool:
    """Отрезок и прямоугольник пересекаются (отсечение Лянга - Барски); точка - тоже отрезок."""
    (x, y), (x0, y0, x1, y1) = start, area
    dx, dy = end[0] - x, end[1] - y
    enter, leave = 0.0, 1.0
    for step, room in ((-dx, x - x0), (dx, x1 - x), (-dy, y - y0), (dy, y1 - y)):
        if step == 0:
            if room < 0:
                return False
        elif step < 0:
            enter = max(enter, room / step)
        else:
            leave = min(leave, room / step)
    return enter <= leave


def _unique_id(item_id: str, used: set[str], counters: dict[str, int]) -> str:
    """Объект, показанный на листе дважды, получает суффикс `#2`, `#3`...

    Счётчик продолжается с прошлого номера, а не перебирает занятые с начала.
    """
    candidate = item_id
    if candidate in used:
        stem = item_id[:_ID_STEM]
        number = counters.get(stem, 1)
        while candidate in used:
            number += 1
            suffix = f"#{number}"
            candidate = item_id[: _ID_LIMIT - len(suffix)] + suffix
        counters[stem] = number
    used.add(candidate)
    return candidate


# Старый ключ изделия -> ключ в ответе листа; по `view_key` в нижнем регистре.
ProductRenames = dict[str, dict[str, str]]
_KEY_STEM = 56


def _renamed_line(line: CalcPolyline, keys: dict[str, str]) -> CalcPolyline:
    """Линия вида со ссылками на переименованные изделия."""
    if not keys:
        return line

    def new(key: str | None) -> str | None:
        return None if key is None else keys.get(key, key)

    return line.model_copy(
        update={
            "product": new(line.product),
            "cover": new(line.cover),
            "clip": new(line.clip),
            "contents": [
                c.model_copy(update={"product": keys.get(c.product, c.product)})
                for c in line.contents
            ],
            "joints": [
                j.model_copy(update={"product": keys.get(j.product, j.product)})
                for j in line.joints
            ],
        }
    )


def _sheet_geometry(
    places: Sequence[CalcSourcePlace],
    files: dict[str, CalcViewFile],
    mm_per_pt: float,
    renames: ProductRenames,
) -> tuple[list[CalcPolyline], list[CalcElement]]:
    """Геометрия планов листа в кадре листа; `files` - по `view_key` в нижнем регистре."""
    polylines: list[CalcPolyline] = []
    elements: list[CalcElement] = []
    used: set[str] = set()
    counters: dict[str, int] = {}
    for place in places:
        file = files.get(place.view_key.lower())
        if file is None:
            continue
        frame = _PlaceMap(place, mm_per_pt)
        turned = frame.turned()
        keys = renames.get(place.view_key.lower(), {})
        for line in file.polylines:
            if frame.shows(line.floors) and frame.crosses_area(line.pts):
                polylines.append(
                    _renamed_line(line, keys).model_copy(
                        update={
                            "id": _unique_id(line.id, used, counters),
                            "pts": [frame.point(point) for point in line.pts],
                            "up": None if line.up is None else frame.vector(line.up),
                            "floors": None,
                        }
                    )
                )
        for element in file.elements:
            if frame.shows(element.floors) and frame.in_area(element.pos):
                # У опоры `w_mm` идёт вдоль `axis`, а ось уже повёрнута: стороны не меняются.
                swap = turned and element.type != "support"
                elements.append(
                    element.model_copy(
                        update={
                            "id": _unique_id(element.id, used, counters),
                            "pos": frame.point(element.pos),
                            "axis": None if element.axis is None else frame.vector(element.axis),
                            "w_mm": element.length_mm if swap else element.w_mm,
                            "length_mm": element.w_mm if swap else element.length_mm,
                            "product": None
                            if element.product is None
                            else keys.get(element.product, element.product),
                            "floors": None,
                        }
                    )
                )
    return polylines, elements


def _sheet_products(
    places: Sequence[CalcSourcePlace], files: dict[str, CalcViewFile]
) -> tuple[list[CalcProduct], ProductRenames]:
    """Справочники изделий видов листа в порядке планов и переименования ключей.

    Одинаковое изделие - один раз. Тот же ключ с другим содержимым получает новый ключ.
    """
    found: dict[str, CalcProduct] = {}
    renames: ProductRenames = {}
    for place in places:
        view = place.view_key.lower()
        file = files.get(view)
        if file is None or view in renames:
            continue
        keys = renames[view] = {}
        for product in file.products:
            candidate, number = product, 1
            while found.setdefault(candidate.key, candidate) != candidate:
                number += 1
                key = f"{product.key[:_KEY_STEM]}.{number}"
                candidate = product.model_copy(update={"key": key})
            if candidate.key != product.key:
                keys[product.key] = candidate.key
    return list(found.values()), renames


async def source_sheet(
    session: AsyncSession,
    storage: ObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    page_index: int,
) -> TenderSourceSheetDetailRead | None:
    """Что взято с листа каждым действующим расчётом; `None` - с листа ничего не взято."""
    # Только версии с этим листом: остальные (объёмы, вопросы) из базы не читаются.
    rows = await session.execute(
        select(TenderCalcVersion, TenderCalc)
        .join(TenderCalc, TenderCalcVersion.calc_id == TenderCalc.id)
        .where(
            TenderCalc.workspace_id == workspace_id,
            TenderCalc.project_id == project_id,
            TenderCalcVersion.status == "active",
            TenderCalcVersion.sources.contains(
                [{"revision_id": str(revision_id), "page_index": page_index}]
            ),
        )
        .order_by(TenderCalc.discipline, TenderCalc.system, TenderCalc.title)
    )
    found: list[tuple[TenderCalcVersion, TenderCalc, dict[str, Any]]] = [
        (
            version,
            calc,
            next(e for e in version.sources if _is_sheet(e, revision_id, page_index)),
        )
        for version, calc in rows.tuples().all()
    ]
    if not found:
        return None

    gate = asyncio.Semaphore(tender_calc.READ_CONCURRENCY)

    async def load_sheet(entry: dict[str, Any]) -> CalcSourceSheet:
        async with gate:
            return await tender_calc.read_package_file(
                storage,
                str(entry["object_key"]),
                CalcSourceSheet,
                invalid="Файл листа расчёта вне контракта",
            )

    async def load_view(entry: dict[str, Any]) -> CalcViewFile:
        async with gate:
            return await tender_calc.read_view_file(storage, entry)

    sheets = await asyncio.gather(*(load_sheet(entry) for _version, _calc, entry in found))

    # Каждый вид каждой версии читается один раз, сколько бы планов листа на него ни ссылалось.
    wanted: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
    for (version, _calc, _entry), sheet in zip(found, sheets, strict=True):
        for place in sheet.places:
            view = tender_calc.find_view(version, place.view_key)
            if view is not None:
                wanted[(version.id, place.view_key.lower())] = view
    views = dict(
        zip(wanted, await asyncio.gather(*(load_view(v) for v in wanted.values())), strict=True)
    )
    flags = await tender_calc.stale_flags(
        session,
        workspace_id=workspace_id,
        project_id=project_id,
        versions=[version for version, _calc, _entry in found],
    )

    mm_per_pt = _sheet_scale([place for sheet in sheets for place in sheet.places])
    calcs: list[TenderSourceCalcRead] = []
    for (version, calc, _entry), sheet in zip(found, sheets, strict=True):
        codes = set(sheet.codes).union(*(mark.codes for mark in sheet.marks))
        files = {key: file for (version_id, key), file in views.items() if version_id == version.id}
        # Тысячи объектов переводятся вне цикла событий.
        products, renames = _sheet_products(sheet.places, files)
        polylines, elements = await asyncio.to_thread(
            _sheet_geometry, sheet.places, files, mm_per_pt, renames
        )
        calcs.append(
            TenderSourceCalcRead(
                version_id=version.id,
                calc_id=calc.id,
                discipline=_DISCIPLINE.validate_python(calc.discipline),
                system=calc.system,
                title=calc.title,
                number=version.number,
                label=version.label,
                # Лист без планов (схема, текст) от базы не зависит: false.
                base_stale=any(
                    flags[(version.id, str(wanted[(version.id, key)]["view_key"]))] for key in files
                ),
                rows=[
                    TenderQuantityRowRead.model_validate(row)
                    for row in version.quantities
                    if row["code"] in codes
                ],
                marks=[TenderSourceMarkRead.model_validate(m.model_dump()) for m in sheet.marks],
                places=[
                    TenderSourcePlaceRead(
                        view_key=place.view_key,
                        floors=place.floors,
                        label=place.label,
                        area_pt=place.area_pt,
                        max_mm=place.max_mm,
                    )
                    for place in sheet.places
                ],
                polylines=polylines,
                elements=elements,
                products=products,
            )
        )
    return TenderSourceSheetDetailRead(
        revision_id=revision_id,
        page_index=page_index,
        title=sheets[0].title,
        kind=sheets[0].kind,
        mm_per_pt=mm_per_pt,
        calcs=calcs,
    )
