"""Заполнение ВОР Заказчика (ADR-0055, п. 7): объекты сверки Quantor и сравнение с позициями ВОР.

Все количества поступают от движка. У конструкций сохраняется ключ группы листа, заполнение
под окнами идёт отдельной строкой сводки. Двери группируются по типу, ширине и высоте, слои
отделки МОП по поверхности, работе и материалу, слои принятых участков кровли и рамп (ADR-0064)
по работе, материалу и толщине.

Количества Заказчика ни во что не подставляются: они стоят рядом с количеством Quantor. Цен нет.
Мокрые помещения складывает `vor_fill_waterproofing`, подземную часть - `vor_fill_underground`.
Модуль чистый: листы читает вызывающий (API), сюда приходят готовые результаты.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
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
    CadValueSource,
)
from app.contracts.cad_finishes import CadFinishZoneRead, FinishSurface
from app.contracts.cad_roof import CadRoofLayerRead, CadRoofSheetRead
from app.contracts.cad_vor import (
    EXTENDED_GROUP_PREFIXES,
    MAX_SUGGESTIONS,
    CadVorLinkRead,
    CadVorSuggestionRead,
)
from app.contracts.vor_fill import (
    MATCH_TOLERANCE,
    VorCompletenessFlag,
    VorFillItemRead,
    VorFillStatus,
    VorKindUnavailableRead,
    VorObjectKind,
    VorObjectRead,
    VorObjectSourceRead,
    VorQuantityRead,
    VorQuantityUnit,
    VorSourceFloorRead,
    VorVerificationStatus,
)
from app.models import CadVorItem
from app.services import cad_vor as vor_service
from app.services import vor_suggest_rules
from app.services.cad_roof import rise_assumed

if TYPE_CHECKING:
    from app.services.cad_constructions import SheetResult
    from app.services.vor_fill_ar_elements import ArElements, FloorSlab
    from app.services.vor_fill_kr_monolith import FloorStatuses, KrSheet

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

# Уровень листа: номер этажа (нет - уровень без номера) и подпись.
Level = tuple[int | None, str]
_STEP: Final = 10_000  # количества хранятся до 4 знаков


def _by_floors(
    levels: Sequence[Level], quantities: Sequence[VorQuantityRead]
) -> list[VorSourceFloorRead]:
    """Вклад листа по этажам поровну; остаток округления разнесён, чтобы сумма сошлась точно."""
    count = len(levels)
    totals = [(q.unit, round(q.value * _STEP)) for q in quantities]
    return [
        VorSourceFloorRead(
            floor=floor,
            label=label,
            quantities=[
                VorQuantityRead(
                    unit=unit,
                    value=(total * (index + 1) // count - total * index // count) / _STEP,
                )
                for unit, total in totals
                if total
            ],
        )
        for index, (floor, label) in enumerate(levels)
    ]


@dataclass(frozen=True, slots=True)
class SheetSource:
    label: str
    job_id: uuid.UUID
    page_index: int
    view: int
    note: str | None = None
    floors: int = 1  # число этажей листа: количества типового листа умножаются на него
    revision_id: uuid.UUID = field(kw_only=True)
    # Сами этажи, ровно `floors` штук; пусто - не определены.
    levels: tuple[Level, ...] = field(default=(), kw_only=True)

    def read(self, quantities: Sequence[VorQuantityRead] = ()) -> VorObjectSourceRead:
        """`quantities` - вклад листа со всеми его этажами."""
        return VorObjectSourceRead(
            label=self.label,
            revision_id=self.revision_id,
            job_id=self.job_id,
            page_index=self.page_index,
            view=self.view,
            note=self.note,
            floors=_by_floors(self.levels, quantities),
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
    infill_length_m: float = 0.0
    infill_thickness_mm: float | None = None
    infill_material: CadMaterial | None = None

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
            summary.window_infill_length_m,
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
    door_height_source: CadValueSource | None = None

    @classmethod
    def from_result(cls, source: SheetSource, result: SheetResult) -> SheetObjects:
        """Берём двери из сводки: в полных проёмах остаются и исключённые по отделке."""
        return cls(
            source,
            result.totals,
            result.counted_doors,
            result.heights.door_height.value_mm,
            Missing.from_result(result),
            result.heights.door_height.source,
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
        """Принятые кровля и рампы листа."""
        ramps = self.sheet.ramps
        return (self.sheet.accepted_m2 or 0.0) + (0.0 if ramps is None else ramps.accepted_m2)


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
        and (one.kind, one.low_mm, one.high_mm) == (other.kind, other.low_mm, other.high_mm)
        and abs(one.area_m2 - other.area_m2)
        <= DUPLICATE_AREA_TOLERANCE * max(one.area_m2, other.area_m2)
    ]


def roof_incomplete(roofs: Sequence[RoofObjects]) -> bool:
    """Часть кровли проекта в количества не вошла или под вопросом: суммы кровли неполны."""
    return any(
        roof.sheet.status in (None, "missing", "partial")
        or bool(roof.sheet.unreviewed_m2)
        or bool(roof.sheet.no_template_m2)
        or (
            roof.sheet.ramps is not None
            and bool(roof.sheet.ramps.unreviewed_m2 or roof.sheet.ramps.no_template_m2)
        )
        or bool(roof.sheet.lost_decisions)
        or any(area.conflict or area.outdated_m2 is not None for area in roof.sheet.areas)
        for roof in roofs
    )


def _labels_conflict(sheet: CadRoofSheetRead) -> str | None:
    """Чему противоречат подписи уклона: зависит от того, по чему посчитан подъём участков."""
    disputed = {
        area_id
        for warning in sheet.warnings
        if warning.code == "slope_labels_conflict"
        for area_id in warning.area_ids
    }
    if not disputed:
        return None
    bases = {area.rise.basis for area in sheet.areas if area.id in disputed and area.rise}
    if bases <= {"marks", "mixed"}:
        return "подписанный уклон не сходится с отметками, объём посчитан по отметкам"
    if bases == {"labels"}:
        return "подписи уклона противоречат друг другу"
    return "подписанный уклон не сходится с поверхностью кровли"


def roof_warnings(roofs: Sequence[RoofObjects]) -> list[str]:
    """Что из кровли в количества не вошло или требует проверки."""

    def labels(code: str) -> str:
        return "; ".join(
            roof.source.label
            for roof in roofs
            if any(warning.code == code for warning in roof.sheet.warnings)
        )

    result: list[str] = []
    accepted = [area for r in roofs for area in r.sheet.areas if area.decision == "accepted"]
    upstands = [any(p.upstand_mm is not None for p in area.layers) for area in accepted]
    if bare := upstands.count(False):
        result.append(
            f"Кровля: завод на стены и парапеты не задан и в строки не входит, участков: {bare}."
        )
    if any(upstands):
        result.append(
            "Кровля: завод на стены и парапеты посчитан по всей границе участка, в том числе там, "
            "где стены нет."
        )
    ramps = [r.sheet.ramps for r in roofs if r.sheet.ramps is not None]
    for text, value in (
        (
            "Кровля не проверена и в объёмы не входит",
            sum(r.sheet.unreviewed_m2 or 0.0 for r in roofs),
        ),
        ("Кровля принята без состава", sum(r.sheet.no_template_m2 or 0.0 for r in roofs)),
        ("Рампы не проверены и в объёмы не входят", sum(r.unreviewed_m2 for r in ramps)),
        ("Рампы приняты без состава", sum(r.no_template_m2 for r in ramps)),
    ):
        if value:
            result.append(f"{text}: {_m2(value)} м².")
    for text, code in (
        ("Кровля не посчитана на листах", "roof_not_computed"),
        ("Кровля посчитана не полностью на листах", "roof_partial"),
        ("Кровля: решения по участкам потеряны на листах", "decision_lost"),
        ("Кровля: два решения на участок на листах", "decision_conflict"),
        ("Кровля: контур изменился после решения на листах", "decision_outdated"),
        ("Кровля листов выхода на кровлю может повторять план кровли", "roof_exit_sheet"),
        ("Кровля: слой по уклону толще заданного предела на листах", "slope_over_limit"),
    ):
        if found := labels(code):
            result.append(f"{text}: {found}.")
    conflicts: dict[str, list[str]] = {}
    for roof in roofs:
        if (conflict := _labels_conflict(roof.sheet)) is not None:
            conflicts.setdefault(conflict, []).append(roof.source.label)
    result.extend(
        f"Кровля: {text}. Листы: {'; '.join(found)}." for text, found in conflicts.items()
    )
    result.extend(_duplicate_roof_warnings(roofs))
    return result


# --------------------------------------------------------------------------- объекты


@dataclass(slots=True)
class _Acc:
    kind: VorObjectKind
    title: str
    quantities: dict[VorQuantityUnit, float] = field(default_factory=dict)
    incomplete: bool = False
    completeness_flags: tuple[VorCompletenessFlag, ...] = ()
    door_height_source: CadValueSource | None = None
    # Лист - его вклад в величины объекта.
    sources: dict[SheetSource, dict[VorQuantityUnit, float]] = field(default_factory=dict)
    # Завод на стены и парапет в составе м²: высота (мм) - площадь.
    upstands: dict[float, float] = field(default_factory=dict)
    # Слой по уклону с толщиной, заданной по участку: толщина (мм) - площадь.
    lows: dict[float, float] = field(default_factory=dict)
    # Участки, чей подъём посчитан с допущением и вошёл в объём: номер листа и id участка.
    assumed: set[tuple[int, str]] = field(default_factory=set)

    def add(
        self, source: SheetSource, unit: VorQuantityUnit, value: float | None, floors: int = 1
    ) -> None:
        self.touch(source)
        if value is None:
            self.incomplete = True
            return
        for totals in (self.quantities, self.sources[source]):
            totals[unit] = totals.get(unit, 0.0) + value * floors

    def touch(self, source: SheetSource) -> None:
        self.sources.setdefault(source, {})

    def add_roof_layer(self, source: SheetSource, part: CadRoofLayerRead) -> None:
        """Площадь и объём слоя вместе с заводом на стены; допущения видны в пояснении."""
        if part.thickness_by_area and part.thickness_mm is not None:
            self.lows[part.thickness_mm] = self.lows.get(part.thickness_mm, 0.0) + part.area_m2
        self.add(source, "m2", part.area_m2)
        if part.by_slope or part.volume_m3 is not None:
            self.add(source, "m3", part.volume_m3)
        if part.upstand_mm is not None and part.upstand_area_m2 is not None:
            self.add(source, "m2", part.upstand_area_m2)
            if part.upstand_volume_m3 is not None:
                self.add(source, "m3", part.upstand_volume_m3)
            self.upstands[part.upstand_mm] = (
                self.upstands.get(part.upstand_mm, 0.0) + part.upstand_area_m2
            )

    def note(self) -> str | None:
        size = vor_service.format_thickness
        parts = [
            f"в т. ч. завод {size(height)} мм — из состава, по всей границе участка: {_m2(area)} м²"
            for height, area in sorted(self.upstands.items())
        ]
        parts += [
            f"на {_m2(area)} м² наименьшая толщина {size(low)} мм задана по участку"
            for low, area in sorted(self.lows.items())
        ]
        if self.assumed:
            parts.append(f"подъём с допущением: {_areas_count(len(self.assumed))}")
        return "; ".join(parts) or None


def _quantities(totals: Mapping[VorQuantityUnit, float]) -> list[VorQuantityRead]:
    return [VorQuantityRead(unit=unit, value=round(value, 4)) for unit, value in totals.items()]


def _areas_count(count: int) -> str:
    """«1 участок», «2 участка», «5 участков»."""
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} участок"
    few = count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14)
    return f"{count} участка" if few else f"{count} участков"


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


def _add_window_infill(acc: dict[str, _Acc], sheet: SheetObjects) -> None:
    """Заполнение из сводки листа учитывается отдельно от кладки и бетона."""
    missing = sheet.missing
    if not (missing.infill_count or missing.infill_area_m2 or missing.infill_length_m):
        return
    thickness = missing.infill_thickness_mm
    size = "n" if thickness is None else vor_service.format_thickness(thickness)
    material = missing.infill_material
    key = f"infill|window|{size}|{material or 'n'}"
    title = ["Заполнение под окнами"]
    if thickness is not None:
        title.append(f"{size} мм")
    if material is not None:
        title.append(MATERIAL_LABELS.get(material, material))
    entry = acc.setdefault(
        key,
        _Acc(
            "construction",
            ", ".join(title),
            incomplete=True,
            completeness_flags=("window_infill_unassigned",),
        ),
    )
    if missing.infill_area_m2:
        entry.add(sheet.source, "m2", missing.infill_area_m2, sheet.source.floors)
    if missing.infill_length_m:
        entry.add(sheet.source, "m", missing.infill_length_m, sheet.source.floors)
    if missing.infill_count:
        entry.add(sheet.source, "pcs", missing.infill_count, sheet.source.floors)


def finish_key(surface: FinishSurface, work: str, material: str | None) -> str:
    layer = f"{work}|{material or ''}"
    return f"finish|{surface}|{_digest(layer, 10)}"


def finish_title(surface: FinishSurface, work: str, material: str | None) -> str:
    label = SURFACE_LABELS.get(surface, surface)
    return f"{label} (МОП): {work}" + (f", {material}" if material else "")


def roof_key(
    work: str,
    material: str | None,
    thickness_mm: float | None,
    by_slope: bool = False,
    ramp: bool = False,
) -> str:
    """Завод и предел толщины в ключ не входят: они не меняют работу, связь со строкой остаётся."""
    thickness = "" if thickness_mm is None else vor_service.format_thickness(thickness_mm)
    layer = f"{work}|{material or ''}|{thickness}"
    # Слой по уклону не складывается с ровным той же толщины, слой рампы - со слоем кровли.
    if by_slope:
        layer += "|by_slope"
    if ramp:
        layer += "|ramp"
    return f"roof|{_digest(layer, 10)}"


def roof_title(
    work: str,
    material: str | None,
    thickness_mm: float | None,
    by_slope: bool = False,
    ramp: bool = False,
) -> str:
    parts = [f"{'Рампа' if ramp else 'Кровля'}: {work}"]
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
    *,
    kr_sheets: Sequence[KrSheet] | None = None,
    floor_statuses: FloorStatuses | None = None,
    ar_elements: Sequence[ArElements] | None = None,
    ar_buildings: Mapping[SheetSource, str] | None = None,
    floor_slabs: Sequence[FloorSlab] = (),
) -> list[VorObjectRead]:
    """Объекты сверки проекта: суммы по ключу группы со всех листов.

    Количества типового листа умножаются на число этажей его паспорта (`SheetSource.floors`).
    Данные модели и решения сверки передаёт вызывающий только в пилоте ADR-0081.
    """
    acc: dict[str, _Acc] = {}
    if ar_elements:
        from app.services.vor_fill_ar_elements import align_sources

        sheets, ar_elements = align_sources(sheets, ar_elements)
    modelled = {ar.source: ar.building_key for ar in ar_elements or ()}
    for sheet in sheets:
        for total in sheet.totals:
            key = vor_service.group_key(
                total.kind, total.thickness_mm, total.material, total.element
            )
            entry = acc.setdefault(key, _Acc("construction", construction_title(total)))
            entry.touch(sheet.source)
            for unit, value in _construction_quantities(total):
                entry.add(sheet.source, unit, value, sheet.source.floors)
            if total.element == "construction" and total.kind in sheet.missing.kinds:
                entry.incomplete = True  # толщина части конструкций вида неизвестна
        for kind, thickness, material in sheet.missing.groups:
            key = vor_service.group_key(kind, thickness, material)
            entry = acc.setdefault(
                key, _Acc("construction", _title(kind, thickness, material, "construction"))
            )
            entry.touch(sheet.source)
            entry.incomplete = True
        _add_window_infill(acc, sheet)
        if sheet.source in modelled:
            # Все двери этого вида разбираются вместе с лифтовыми разрывами.
            continue
        for opening in sheet.openings:
            # Проём без двери (gap, окно) и разрыв маячного ряда - не дверь.
            if opening.kind != "door" or opening.marker_row_gap or opening.status == "no_data":
                continue
            height = (
                sheet.door_height_mm if opening.door_height_mm is None else opening.door_height_mm
            )
            key = door_key(opening, height)
            entry = acc.setdefault(key, _Acc("door", door_title(opening, height)))
            # Высота зоны может отличаться от высоты листа. У всей группы источник один,
            # только если он совпадает у всех дверей.
            source = (
                sheet.door_height_source
                if height is not None and height == sheet.door_height_mm
                else None
            )
            if not entry.sources:
                entry.door_height_source = source
            elif entry.door_height_source != source:
                entry.door_height_source = None
            entry.add(sheet.source, "pcs", 1.0, sheet.source.floors)
    for finish in finishes:
        for zone in finish.zones:
            if zone.kind != "room_mop":
                continue
            for layer in zone.layers:
                key = finish_key(layer.surface, layer.work, layer.material)
                entry = acc.setdefault(
                    key, _Acc("finish", finish_title(layer.surface, layer.work, layer.material))
                )
                entry.add(finish.source, "m2", layer.area_m2, finish.source.floors)
    for sheet_no, roof in enumerate(roofs):
        # Этажность листа кровлю не умножает; участок без решения и исключённый не входят.
        for area in roof.sheet.areas:
            if area.decision != "accepted":
                continue
            for part in area.layers:
                composition = (
                    part.work,
                    part.material,
                    # Толщина по участку строку не меняет: состав тот же, она - в пояснении.
                    part.template_thickness_mm,
                    part.by_slope,
                    area.kind == "ramp",
                )
                key = roof_key(*composition)
                entry = acc.setdefault(key, _Acc("roof", roof_title(*composition)))
                entry.add_roof_layer(roof.source, part)
                if part.by_slope and part.volume_m3 is not None and rise_assumed(area):
                    entry.assumed.add((sheet_no, area.id))
    # Неизвестно, какого состава непринятая или непосчитанная площадь: неполны все слои кровли.
    if roof_incomplete(roofs):
        for entry in acc.values():
            if entry.kind == "roof":
                entry.incomplete = True
    objects = [
        VorObjectRead(
            group_key=key,
            kind=entry.kind,
            title=entry.title,
            quantities=_quantities(entry.quantities),
            incomplete=entry.incomplete,
            completeness_flags=entry.completeness_flags,
            door_height_source=entry.door_height_source,
            sources=[source.read(_quantities(own)) for source, own in entry.sources.items()],
            note=entry.note(),
        )
        for key, entry in sorted(
            acc.items(), key=lambda pair: (pair[1].kind, pair[1].title, pair[0])
        )
    ]
    if kr_sheets or floor_statuses:
        from app.services.vor_fill_kr_monolith import arbitrate_kr_ar, build_kr_monolith

        buildings: dict[tuple[uuid.UUID, int, int | None], str] = {
            (source.revision_id, source.page_index, source.view): building
            for source, building in {**(ar_buildings or {}), **modelled}.items()
        }
        objects.extend(build_kr_monolith(kr_sheets or ()))
        objects = arbitrate_kr_ar(objects, floor_statuses or {}, buildings=buildings)
    if ar_elements:
        from app.services.vor_fill_ar_elements import build_ar_elements, confirmed_slabs

        slabs = [*floor_slabs, *confirmed_slabs(kr_sheets or (), floor_statuses or {})]
        objects.extend(build_ar_elements(ar_elements, sheets, slabs))
    return objects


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


def _floors_in_unit(
    sources: Sequence[VorObjectSourceRead], unit: VorQuantityUnit | None
) -> list[VorSourceFloorRead]:
    """Этажи одного листа с суммой его объектов в единице позиции.

    Единицы нет или у части объектов этажи не определены - пусто: неполная раскладка врала бы.
    """
    if unit is None or not all(source.floors for source in sources):
        return []
    totals: dict[Level, float | None] = {}
    for floor in (floor for source in sources for floor in source.floors):
        level = (floor.floor, floor.label)
        value = _in_unit(floor.quantities, unit)
        known = totals.setdefault(level, None)
        if value is not None:
            totals[level] = (known or 0.0) + value
    return [
        VorSourceFloorRead(
            floor=number,
            label=label,
            quantities=[] if value is None else [VorQuantityRead(unit=unit, value=round(value, 4))],
        )
        for (number, label), value in totals.items()
    ]


def _unique_sources(
    objects: Sequence[VorObjectRead], unit: VorQuantityUnit | None
) -> list[VorObjectSourceRead]:
    """Листы объектов без повторов (ревизия, страница и вид); вклады объектов сложены в `unit`."""
    found: dict[tuple[uuid.UUID, int, int | None], list[VorObjectSourceRead]] = defaultdict(list)
    for obj in objects:
        for source in obj.sources:
            found[(source.revision_id, source.page_index, source.view)].append(source)
    return [
        sources[0].model_copy(update={"floors": _floors_in_unit(sources, unit)})
        for sources in found.values()
    ]


def _in_unit(quantities: Iterable[VorQuantityRead], unit: VorQuantityUnit) -> float | None:
    return next((q.value for q in quantities if q.unit == unit), None)


def _part(
    parts: Sequence[tuple[Sequence[VorQuantityRead], bool]], unit: VorQuantityUnit
) -> float | None:
    """Сумма одной части разбивки; ни одной величины, а часть неполна - неизвестна, а не 0."""
    values = [value for part, _ in parts if (value := _in_unit(part, unit)) is not None]
    if not values and any(incomplete for _, incomplete in parts):
        return None
    return round(sum(values), 4)


def awaiting(obj: VorObjectRead) -> bool:
    """Приёмка не подтверждена, если нет разбивки или есть вклад непринятого листа."""
    if obj.split is None:
        return True
    # Неполнота кровли ставится обеим частям: сама по себе она непринятого листа не означает.
    return bool(obj.split.review) or (
        obj.split.review_incomplete and any(source.state != "done" for source in obj.sources)
    )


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
        splits = [obj.split for obj in present if obj.split is not None]
        waits = any(awaiting(obj) for obj in present)
        incomplete = (
            bool(present and missing)
            or any(obj.incomplete for obj in present)
            or any(s.accepted_incomplete or s.review_incomplete for s in splits)
        )
        unit = normalize_unit(item.unit)
        quantor: float | None = None
        accepted: float | None = None
        review: float | None = None
        if unit is not None and present:
            values = [
                value for obj in present if (value := _in_unit(obj.quantities, unit)) is not None
            ]
            if len(values) == len(present):
                quantor = round(sum(values), 4)
        if unit is not None and quantor is not None and len(splits) == len(present):
            accepted = _part([(s.accepted, s.accepted_incomplete) for s in splits], unit)
            review = _part([(s.review, s.review_incomplete) for s in splits], unit)
            # Вклады листов уже округлены. Итог позиции должен сходиться с её частями.
            if accepted is not None and review is not None:
                quantor = round(accepted + review, 4)
        flags: set[VorCompletenessFlag] = {
            flag for obj in present for flag in obj.completeness_flags
        }
        if len(splits) != len(present):
            flags.add("split_unavailable")
        status: VorFillStatus
        if not present:
            status = "no_quantor"
        elif quantor is None:
            status = "unit_mismatch"
            flags.add("unit_mismatch")
        else:
            status = _status(item.quantity, quantor)
        verification: VorVerificationStatus | None = None
        if waits:
            verification = "review_pending"
        elif incomplete:
            verification = "incomplete"
        difference = None
        if not waits and not incomplete and accepted is not None and item.quantity is not None:
            difference = round(accepted - item.quantity, 4)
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
                accepted_quantity=accepted,
                review_quantity=review,
                awaiting=waits,
                incomplete=incomplete,
                verification_status=verification,
                completeness_flags=tuple(sorted(flags)),
                disciplines=tuple(sorted({o.discipline for o in present if o.discipline})),
                trace_count=sum(obj.trace_count for obj in present),
                difference=difference,
                difference_percent=percent,
                group_keys=keys,
                missing_group_keys=missing,
                sources=_unique_sources(present, None if quantor is None else unit),
                note="; ".join(obj.note for obj in present if obj.note) or None,
            )
        )
    rows.sort(key=lambda row: (row.item.sheet, row.item.row_no))
    return rows


# --------------------------------------------------------------------------- подсказки


_DOOR_KEY: Final = re.compile(r"^door\|")
_FINISH_KEY: Final = re.compile(r"^finish\|(?P<surface>floor|walls|ceiling)\|")


def is_fill_key(key: str) -> bool:
    head, separator, _ = key.partition("|")
    if separator and head in EXTENDED_GROUP_PREFIXES:
        return True
    if vor_suggest_rules.rule_for(key) is not None:
        return True
    return any(pattern.match(key) for pattern in (_DOOR_KEY, _FINISH_KEY))


async def suggest(
    session: AsyncSession, *, document_id: uuid.UUID, key: str
) -> list[CadVorSuggestionRead]:
    """Подсказка строк ВОР для двери, отделки, кровли и гидроизоляции по словам и единице."""
    found = _FINISH_KEY.match(key)
    rule = vor_suggest_rules.rule_for(key)
    words: tuple[str, ...]
    want: tuple[VorQuantityUnit, ...]
    if found is not None:
        words, want = SURFACE_WORDS[found.group("surface")], ("m2",)
    elif rule is not None:
        words, want = rule.any, rule.units
    elif _DOOR_KEY.match(key):
        words, want = DOOR_WORDS, ("pcs",)
    else:
        # Для новых видов пока нет правил подсказки.
        return []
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
        if rule is not None:
            score += rule.adjustment(item.name_norm)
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
