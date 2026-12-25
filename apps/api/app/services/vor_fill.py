"""Заполнение ВОР Заказчика (ADR-0055, п. 7): объекты сверки Quantor и сравнение с позициями ВОР.

Четыре вида объектов, все количества - от движка, ничего не пересчитывается:
- группы конструкций листа (`CadConstructionGroupRead`, ключ как у связей конструкций);
- двери - проёмы `kind=door` результата конструкций, группа «тип x ширина x высота»;
- отделка зон МОП - слои ведомости отделки, группа «поверхность x работа x материал»;
- кровля - слои принятых участков (ADR-0064), группа «работа x материал x толщина».

Количества Заказчика ни во что не подставляются: они стоят рядом с количеством Quantor. Цен нет.
Модуль чистый: листы читает вызывающий (API), сюда приходят готовые результаты.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import TYPE_CHECKING, Final

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import (
    CadConstructionGroupRead,
    CadConstructionKind,
    CadGroupElement,
    CadMaterial,
    CadOpeningRead,
)
from app.contracts.cad_finishes import CadFinishZoneRead, FinishSurface
from app.contracts.cad_roof import CadRoofSheetRead
from app.contracts.cad_vor import MAX_SUGGESTIONS, CadVorLinkRead, CadVorSuggestionRead
from app.contracts.vor_fill import (
    MATCH_TOLERANCE,
    VorFillItemRead,
    VorFillStatus,
    VorKindUnavailableRead,
    VorObjectKind,
    VorObjectRead,
    VorObjectSourceRead,
    VorQuantityRead,
    VorQuantityUnit,
)
from app.models import CadVorItem
from app.services import cad_vor as vor_service

if TYPE_CHECKING:
    from app.services.cad_constructions import SheetResult

KIND_LABELS: Final[Mapping[str, str]] = {
    "masonry": "Кладка",
    "monolith_wall": "Монолитная стена",
    "monolith_pylon": "Пилон",
    "monolith_column": "Колонна",
    "frame_partition": "Каркасная перегородка",
    "floor_slab": "Плита перекрытия",
}
MATERIAL_LABELS: Final[Mapping[str, str]] = {
    "aerated_concrete": "газобетон",
    "expanded_clay_block": "керамзитобетонный блок",
    "ceramic_block": "керамический блок",
    "brick_solid": "кирпич полнотелый",
    "brick_hollow": "кирпич пустотелый",
    "silicate_block": "силикатный блок",
    "gypsum_tongue_groove": "пазогребневая плита",
    "monolith_concrete": "монолитный железобетон",
    "other": "другой материал",
}
SURFACE_LABELS: Final[Mapping[str, str]] = {"floor": "Пол", "walls": "Стены", "ceiling": "Потолок"}

_UNITS: Final[Mapping[str, VorQuantityUnit]] = {
    "м3": "m3",
    "мкуб": "m3",
    "кубм": "m3",
    "куб": "m3",
    "м2": "m2",
    "мкв": "m2",
    "квм": "m2",
    "кв": "m2",
    "м": "m",
    "мп": "m",
    "погм": "m",
    "пм": "m",
    "шт": "pcs",
    "штук": "pcs",
    "штука": "pcs",
}
_UNIT_NOISE: Final = re.compile(r"[\s.,/]")

DOOR_WORDS: Final = ("двер",)
ROOF_WORDS: Final = ("кровл", "гидроизол", "утеплител", "пароизол", "мембран")
SURFACE_WORDS: Final[Mapping[str, tuple[str, ...]]] = {
    "floor": ("пол", "стяжк", "плитк", "линолеум", "ламинат"),
    "walls": ("стен", "штукатур", "окраск", "покраск", "обои", "шпатл"),
    "ceiling": ("потол",),
}
SCORE_WORD: Final = 4
SCORE_UNIT: Final = 3


def normalize_unit(raw: str | None) -> VorQuantityUnit | None:
    """Единица позиции ВОР в виде движка; не распознана - `None` (не складывается)."""
    if raw is None:
        return None
    text = _UNIT_NOISE.sub("", raw.lower().replace("ё", "е").replace("³", "3").replace("²", "2"))
    return _UNITS.get(text)


# --------------------------------------------------------------------------- входы


@dataclass(frozen=True, slots=True)
class SheetSource:
    label: str
    job_id: uuid.UUID
    page_index: int
    view: int
    note: str | None = None
    floors: int = 1  # число этажей листа: количества типового листа умножаются на него
    revision_id: uuid.UUID = field(kw_only=True)

    def read(self) -> VorObjectSourceRead:
        return VorObjectSourceRead(
            label=self.label,
            revision_id=self.revision_id,
            job_id=self.job_id,
            page_index=self.page_index,
            view=self.view,
            note=self.note,
        )


@dataclass(frozen=True, slots=True)
class Missing:
    """Что с листа в количества не вошло: у конструкции нет высоты или толщины.

    Без высоты группа известна (`groups`: вид, толщина, материал), без толщины - только вид.
    """

    groups: tuple[tuple[CadConstructionKind, float, CadMaterial | None], ...] = ()
    kinds: frozenset[CadConstructionKind] = frozenset()
    height_count: int = 0
    thickness_count: int = 0
    lintel_count: int = 0
    infill_count: int = 0
    infill_area_m2: float = 0.0

    @classmethod
    def from_result(cls, result: SheetResult) -> Missing:
        groups: dict[tuple[CadConstructionKind, float, CadMaterial | None], None] = {}
        kinds: set[CadConstructionKind] = set()
        for item in result.constructions:
            thickness = item.computed.group_thickness_mm
            if item.computed.status == "thickness_check" or thickness is None:
                kinds.add(item.kind)
            elif item.computed.status == "height_missing":
                groups[(item.kind, thickness, item.material.value)] = None
        summary = result.summary
        return cls(
            tuple(groups),
            frozenset(kinds),
            summary.height_missing_count,
            summary.thickness_check_count,
            summary.lintels_without_volume,
            summary.window_infill_count,
            summary.window_infill_area_m2,
        )

    def text(self, floors: int = 1) -> str | None:
        """«без высоты - 2, без толщины - 1»; всё вошло - `None`."""
        parts = [
            f"{label} - {count}"
            for label, count in (
                ("без высоты", self.height_count),
                ("без толщины", self.thickness_count),
                ("перемычек без объёма", self.lintel_count),
            )
            if count
        ]
        if self.infill_count:
            area = f"{self.infill_area_m2 * floors:.2f}".replace(".", ",")
            parts.append(f"под окнами без материала - {area} м²")
        return ", ".join(parts) or None


@dataclass(frozen=True, slots=True)
class SheetObjects:
    """Результат конструкций листа: итоги групп, проёмы и высота двери листа (мм)."""

    source: SheetSource
    totals: Sequence[CadConstructionGroupRead]
    openings: Sequence[CadOpeningRead]
    door_height_mm: int | None
    missing: Missing = Missing()

    @classmethod
    def from_result(cls, source: SheetSource, result: SheetResult) -> SheetObjects:
        """Берём двери из сводки: в полных проёмах остаются и исключённые по отделке."""
        return cls(
            source,
            result.totals,
            result.counted_doors,
            result.heights.door_height.value_mm,
            Missing.from_result(result),
        )


def missing_warning(sheets: Sequence[SheetObjects]) -> str | None:
    """Одна строка о листах, часть конструкций которых не вошла в количества."""
    rows = [
        f"{sheet.source.label}: {text}"
        for sheet in sheets
        if (text := sheet.missing.text(sheet.source.floors)) is not None
    ]
    if not rows:
        return None
    return f"Не вошло в количества, листов: {len(rows)}. " + "; ".join(rows) + "."


@dataclass(frozen=True, slots=True)
class FinishObjects:
    """Зоны листа из ведомости отделки (нужны только `room_mop`)."""

    source: SheetSource
    zones: Sequence[CadFinishZoneRead]


@dataclass(frozen=True, slots=True)
class RoofObjects:
    """Кровля вида листа; `source` - без множителя этажей: кровля одна."""

    source: SheetSource
    sheet: CadRoofSheetRead

    @property
    def accepted_m2(self) -> float:
        return self.sheet.accepted_m2 or 0.0


def _m2(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


# Площади участков двух листов ближе этой доли при тех же отметках - возможен повтор плана.
DUPLICATE_AREA_TOLERANCE: Final = 0.01


def _duplicate_roof_warnings(roofs: Sequence[RoofObjects]) -> list[str]:
    """Принятые участки разных листов с теми же отметками и площадью; суммы не меняются."""
    accepted = [
        (index, roof.source.label, area)
        for index, roof in enumerate(roofs)
        for area in roof.sheet.areas
        if area.decision == "accepted" and area.low_mm is not None and area.high_mm is not None
    ]
    return [
        f"Кровля: возможно, один участок принят дважды — листы {first} и {second}: "
        f"{_m2(one.area_m2)} м²."
        for (left, first, one), (right, second, other) in combinations(accepted, 2)
        if left != right
        and (one.low_mm, one.high_mm) == (other.low_mm, other.high_mm)
        and abs(one.area_m2 - other.area_m2)
        <= DUPLICATE_AREA_TOLERANCE * max(one.area_m2, other.area_m2)
    ]


def roof_incomplete(roofs: Sequence[RoofObjects]) -> bool:
    """Часть кровли проекта в количества не вошла или под вопросом: суммы кровли неполны."""
    return any(
        roof.sheet.status in (None, "missing", "partial")
        or bool(roof.sheet.unreviewed_m2)
        or bool(roof.sheet.no_template_m2)
        or bool(roof.sheet.lost_decisions)
        or any(area.conflict or area.outdated_m2 is not None for area in roof.sheet.areas)
        for roof in roofs
    )


def roof_warnings(roofs: Sequence[RoofObjects]) -> list[str]:
    """Что из кровли в количества не вошло или требует проверки."""

    def labels(code: str) -> str:
        return "; ".join(
            roof.source.label
            for roof in roofs
            if any(warning.code == code for warning in roof.sheet.warnings)
        )

    result: list[str] = []
    if any(roof.accepted_m2 for roof in roofs):
        result.append("Кровля: заходы на парапеты в строки не входят.")
    for text, value in (
        ("не проверена и в объёмы не входит", sum(r.sheet.unreviewed_m2 or 0.0 for r in roofs)),
        ("принята без состава", sum(r.sheet.no_template_m2 or 0.0 for r in roofs)),
    ):
        if value:
            result.append(f"Кровля {text}: {_m2(value)} м².")
    for text, code in (
        ("Кровля не посчитана на листах", "roof_not_computed"),
        ("Кровля посчитана не полностью на листах", "roof_partial"),
        ("Кровля: решения по участкам потеряны на листах", "decision_lost"),
        ("Кровля: два решения на участок на листах", "decision_conflict"),
        ("Кровля: контур изменился после решения на листах", "decision_outdated"),
        ("Кровля листов выхода на кровлю может повторять план кровли", "roof_exit_sheet"),
    ):
        if found := labels(code):
            result.append(f"{text}: {found}.")
    result.extend(_duplicate_roof_warnings(roofs))
    return result


# --------------------------------------------------------------------------- объекты


@dataclass(slots=True)
class _Acc:
    kind: VorObjectKind
    title: str
    quantities: dict[VorQuantityUnit, float] = field(default_factory=dict)
    incomplete: bool = False
    sources: list[SheetSource] = field(default_factory=list)

    def add(self, unit: VorQuantityUnit, value: float | None, floors: int = 1) -> None:
        if value is None:
            self.incomplete = True
            return
        self.quantities[unit] = self.quantities.get(unit, 0.0) + value * floors

    def touch(self, source: SheetSource) -> None:
        if source not in self.sources:
            self.sources.append(source)


def _digest(text: str, size: int) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:size]  # noqa: S324 - ключ, не защита


def construction_title(total: CadConstructionGroupRead) -> str:
    return _title(total.kind, total.thickness_mm, total.material, total.element)


def _title(kind: str, thickness_mm: float, material: str | None, element: CadGroupElement) -> str:
    label = KIND_LABELS.get(kind, kind)
    head = f"{label}: перемычки над проёмами" if element == "lintel" else label
    parts = [head, f"{vor_service.format_thickness(thickness_mm)} мм"]
    if material:
        parts.append(MATERIAL_LABELS.get(material, material))
    return ", ".join(parts)


def _construction_quantities(
    total: CadConstructionGroupRead,
) -> list[tuple[VorQuantityUnit, float | None]]:
    """Величины группы в единицах ВОР; неприменимые (нет у вида) не выдаются."""
    rows: list[tuple[VorQuantityUnit, float | None]] = []
    if total.element == "lintel":
        if total.volume_m3 is not None:
            rows.append(("m3", total.volume_m3))
        rows.append(("pcs", float(total.count)))
        rows.append(("m", total.length_m))
        return rows
    if total.volume_m3 is not None:
        rows.append(("m3", total.volume_m3))
    area = total.area_m2 if total.area_m2 is not None else total.wall_area_m2
    rows.append(("m2", area))
    rows.append(("m", total.length_m))
    return rows


def door_key(opening: CadOpeningRead, height_mm: int | None) -> str:
    block = (opening.block_name or "").strip().lower()
    kind = _digest(block, 8) if block else ""
    height = "n" if height_mm is None else str(height_mm)
    return f"door|{kind}|{round(opening.width_mm)}x{height}"


def door_title(opening: CadOpeningRead, height_mm: int | None) -> str:
    height = "высота не определена" if height_mm is None else f"{height_mm} мм"
    block = f", блок {opening.block_name}" if opening.block_name else ""
    return f"Дверь {round(opening.width_mm)} x {height}{block}"


def finish_key(surface: FinishSurface, work: str, material: str | None) -> str:
    layer = f"{work}|{material or ''}"
    return f"finish|{surface}|{_digest(layer, 10)}"


def finish_title(surface: FinishSurface, work: str, material: str | None) -> str:
    label = SURFACE_LABELS.get(surface, surface)
    return f"{label} (МОП): {work}" + (f", {material}" if material else "")


def roof_key(
    work: str, material: str | None, thickness_mm: float | None, by_slope: bool = False
) -> str:
    thickness = "" if thickness_mm is None else vor_service.format_thickness(thickness_mm)
    layer = f"{work}|{material or ''}|{thickness}"
    # Слой по уклону без объёма не складывается с ровным той же толщины.
    if by_slope:
        layer += "|by_slope"
    return f"roof|{_digest(layer, 10)}"


def roof_title(
    work: str, material: str | None, thickness_mm: float | None, by_slope: bool = False
) -> str:
    parts = [f"Кровля: {work}"]
    if material:
        parts.append(material)
    if thickness_mm is not None:
        parts.append(f"{vor_service.format_thickness(thickness_mm)} мм")
    if by_slope:
        parts.append("по уклону")
    return ", ".join(parts)


def build_objects(
    sheets: Sequence[SheetObjects],
    finishes: Sequence[FinishObjects],
    roofs: Sequence[RoofObjects] = (),
) -> list[VorObjectRead]:
    """Объекты сверки проекта: суммы по ключу группы со всех листов.

    Количества типового листа умножаются на число этажей его паспорта (`SheetSource.floors`).
    """
    acc: dict[str, _Acc] = {}
    for sheet in sheets:
        for total in sheet.totals:
            key = vor_service.group_key(
                total.kind, total.thickness_mm, total.material, total.element
            )
            entry = acc.setdefault(key, _Acc("construction", construction_title(total)))
            entry.touch(sheet.source)
            for unit, value in _construction_quantities(total):
                entry.add(unit, value, sheet.source.floors)
            if total.element == "construction" and total.kind in sheet.missing.kinds:
                entry.incomplete = True  # толщина части конструкций вида неизвестна
        for kind, thickness, material in sheet.missing.groups:
            key = vor_service.group_key(kind, thickness, material)
            entry = acc.setdefault(
                key, _Acc("construction", _title(kind, thickness, material, "construction"))
            )
            entry.touch(sheet.source)
            entry.incomplete = True
        for opening in sheet.openings:
            # Проём без двери (gap, окно) и разрыв маячного ряда - не дверь.
            if opening.kind != "door" or opening.marker_row_gap or opening.status == "no_data":
                continue
            height = (
                sheet.door_height_mm if opening.door_height_mm is None else opening.door_height_mm
            )
            key = door_key(opening, height)
            entry = acc.setdefault(key, _Acc("door", door_title(opening, height)))
            entry.touch(sheet.source)
            entry.add("pcs", 1.0, sheet.source.floors)
    for finish in finishes:
        for zone in finish.zones:
            if zone.kind != "room_mop":
                continue
            for layer in zone.layers:
                key = finish_key(layer.surface, layer.work, layer.material)
                entry = acc.setdefault(
                    key, _Acc("finish", finish_title(layer.surface, layer.work, layer.material))
                )
                entry.touch(finish.source)
                entry.add("m2", layer.area_m2, finish.source.floors)
    for roof in roofs:
        # Этажность листа кровлю не умножает; участок без решения и исключённый не входят.
        for area in roof.sheet.areas:
            if area.decision != "accepted":
                continue
            for part in area.layers:
                composition = (part.work, part.material, part.thickness_mm, part.by_slope)
                key = roof_key(*composition)
                entry = acc.setdefault(key, _Acc("roof", roof_title(*composition)))
                entry.touch(roof.source)
                entry.add("m2", part.area_m2)
                if part.by_slope or part.volume_m3 is not None:
                    entry.add("m3", part.volume_m3)
    # Неизвестно, какого состава непринятая или непосчитанная площадь: неполны все слои кровли.
    if roof_incomplete(roofs):
        for entry in acc.values():
            if entry.kind == "roof":
                entry.incomplete = True
    return [
        VorObjectRead(
            group_key=key,
            kind=entry.kind,
            title=entry.title,
            quantities=[
                VorQuantityRead(unit=unit, value=round(value, 4))
                for unit, value in entry.quantities.items()
            ],
            incomplete=entry.incomplete,
            sources=[source.read() for source in entry.sources],
        )
        for key, entry in sorted(
            acc.items(), key=lambda pair: (pair[1].kind, pair[1].title, pair[0])
        )
    ]


def unavailable_kinds(
    objects: Sequence[VorObjectRead],
    *,
    sheets_count: int,
    mop_zones_count: int,
    roof_areas_count: int = 0,
) -> list[VorKindUnavailableRead]:
    """Причина по виду, для которого объектов нет."""
    present = {obj.kind for obj in objects}
    result: list[VorKindUnavailableRead] = []
    if "construction" not in present:
        reason = (
            "нет листов с готовыми конструкциями"
            if sheets_count == 0
            else "на листах нет учтённых конструкций"
        )
        result.append(VorKindUnavailableRead(kind="construction", reason=reason))
    if "door" not in present:
        reason = (
            "нет листов с готовыми конструкциями"
            if sheets_count == 0
            else "в результатах конструкций нет дверных проёмов"
        )
        result.append(VorKindUnavailableRead(kind="door", reason=reason))
    if "finish" not in present:
        reason = (
            "зон МОП в проекте нет"
            if mop_zones_count == 0
            else "у зон МОП нет слоёв отделки: назначьте шаблоны отделки"
        )
        result.append(VorKindUnavailableRead(kind="finish", reason=reason))
    # Без участков кровли строки нет: кровля бывает не в каждом проекте из тех, что считаются.
    if "roof" not in present and roof_areas_count:
        reason = "участки кровли не приняты или принятым не задан состав"
        result.append(VorKindUnavailableRead(kind="roof", reason=reason))
    return result


# --------------------------------------------------------------------------- сравнение


def _status(customer: float | None, quantor: float) -> VorFillStatus:
    if customer is None:
        return "no_customer"
    if abs(quantor - customer) <= MATCH_TOLERANCE * abs(customer) + 1e-9:
        return "match"
    return "differs"


def _unique_sources(objects: Sequence[VorObjectRead]) -> list[VorObjectSourceRead]:
    """Листы объектов без повторов: лист - ревизия, страница и вид."""
    found: dict[tuple[uuid.UUID, int, int], VorObjectSourceRead] = {}
    for obj in objects:
        for source in obj.sources:
            found.setdefault((source.revision_id, source.page_index, source.view), source)
    return list(found.values())


def compare(
    links: Sequence[CadVorLinkRead], objects: Mapping[str, VorObjectRead]
) -> list[VorFillItemRead]:
    """Позиции ВОР, у которых есть связь: количество Заказчика, Quantor, разница и статус."""
    keys_by_item: dict[uuid.UUID, list[str]] = defaultdict(list)
    first: dict[uuid.UUID, CadVorLinkRead] = {}
    for link in links:
        keys_by_item[link.item.id].append(link.group_key)
        first.setdefault(link.item.id, link)
    rows: list[VorFillItemRead] = []
    for item_id, link in first.items():
        item = link.item
        keys = list(dict.fromkeys(keys_by_item[item_id]))
        present = [objects[key] for key in keys if key in objects]
        missing = [key for key in keys if key not in objects]
        unit = normalize_unit(item.unit)
        quantor: float | None = None
        status: VorFillStatus
        if not present:
            status = "no_quantor"
        elif unit is None:
            status = "unit_mismatch"
        else:
            values: list[float] = []
            for obj in present:
                found = next((q.value for q in obj.quantities if q.unit == unit), None)
                if found is None:
                    break
                values.append(found)
            if len(values) != len(present):
                status = "unit_mismatch"
            else:
                quantor = round(sum(values), 4)
                status = _status(item.quantity, quantor)
        difference = (
            None if quantor is None or item.quantity is None else round(quantor - item.quantity, 4)
        )
        percent = (
            None
            if difference is None or not item.quantity
            else round(difference / item.quantity * 100, 2)
        )
        rows.append(
            VorFillItemRead(
                item=item,
                status=status,
                customer_quantity=item.quantity,
                unit=unit,
                quantor_quantity=quantor,
                incomplete=any(obj.incomplete for obj in present),
                difference=difference,
                difference_percent=percent,
                group_keys=keys,
                missing_group_keys=missing,
                sources=_unique_sources(present),
            )
        )
    rows.sort(key=lambda row: (row.item.sheet, row.item.row_no))
    return rows


# --------------------------------------------------------------------------- подсказки


_DOOR_KEY: Final = re.compile(r"^door\|")
_FINISH_KEY: Final = re.compile(r"^finish\|(?P<surface>floor|walls|ceiling)\|")
_ROOF_KEY: Final = re.compile(r"^roof\|")


def is_fill_key(key: str) -> bool:
    return any(pattern.match(key) for pattern in (_DOOR_KEY, _FINISH_KEY, _ROOF_KEY))


async def suggest(
    session: AsyncSession, *, document_id: uuid.UUID, key: str
) -> list[CadVorSuggestionRead]:
    """Подсказка строк ВОР для двери, отделки или кровли по словам и единице; без моделей."""
    found = _FINISH_KEY.match(key)
    words: tuple[str, ...]
    want: tuple[VorQuantityUnit, ...]
    if found is not None:
        words, want = SURFACE_WORDS[found.group("surface")], ("m2",)
    elif _ROOF_KEY.match(key) is not None:
        words, want = ROOF_WORDS, ("m2", "m3")
    else:
        words, want = DOOR_WORDS, ("pcs",)
    rows = await session.scalars(
        select(CadVorItem).where(
            CadVorItem.document_id == document_id,
            or_(*(CadVorItem.name_norm.contains(word, autoescape=True) for word in words)),
        )
    )
    ranked: list[tuple[int, str, int, CadVorSuggestionRead]] = []
    for item in rows:
        score = SCORE_WORD
        if normalize_unit(item.unit) in want:
            score += SCORE_UNIT
        ranked.append(
            (
                score,
                item.sheet,
                item.row_no,
                CadVorSuggestionRead(
                    item=vor_service.item_read(item), score=score, reasons=["kind"]
                ),
            )
        )
    ranked.sort(key=lambda entry: (-entry[0], entry[1], entry[2]))
    return [entry[3] for entry in ranked[:MAX_SUGGESTIONS]]
