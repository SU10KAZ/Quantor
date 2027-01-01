"""Контракты ВОР Заказчика в контуре «Конструкции CAD» (ADR-0038 п. 5).

ВОР - объект сверки: количества строк отдаются только для показа рядом и с количествами CAD не
сравниваются (ВОР на весь объект, лист - его часть). Не определено - `None`, а не 0.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_constructions import (
    CadConstructionGroupRead,
    CadConstructionKind,
    CadGroupElement,
    CadMaterial,
    CadOpeningRead,
    CadValueSource,
)
from app.contracts.cad_finishes import CadFinishZoneRead
from app.contracts.cad_roof import CadRoofSheetRead
from app.models.cad_vor import GROUP_KEY_MAX as GROUP_KEY_MAX

EXTENDED_GROUP_PREFIXES: Final = (
    "kr",
    "infill",
    "lift_door",
    "lift_shaft",
    "stair_flight",
    "stair_landing",
    "facade",
)
# Pydantic не поддерживает опережающую проверку длины. Вычитаем из лимита префикс и разделитель.
_EXTENDED_GROUP_PATTERN: Final = "|".join(
    rf"{prefix}\|[A-Za-z0-9_.:|+-]{{1,{GROUP_KEY_MAX - len(prefix) - 1}}}"
    for prefix in EXTENDED_GROUP_PREFIXES
)

# Вид, толщина (мм, целая или с долей), материал (может быть пустым): `masonry|100|brick_solid`.
# Монолитные перемычки над проёмами — с суффиксом: `monolith_wall|200|monolith_concrete|lintel`.
# Двери, отделка МОП и кровля (заполнение ВОР): `door|<хеш типа>|900x2100`,
# `finish|walls|<хеш слоя>`, `roof|<хеш слоя>`, мокрые помещения - `wet|<хеш состава и основания>`,
# подземная гидроизоляция - `underground|<вид части>|<хеш состава и основания>`;
# человекочитаемое название лежит в объекте сверки, а не в ключе (ключ - ASCII и короткий).
GROUP_KEY_PATTERN: Final = (
    r"^(?:(?:masonry|monolith_wall|monolith_pylon|monolith_column|frame_partition|floor_slab)"
    r"\|[0-9]{1,4}(?:\.[0-9]{1,3})?\|[a-z_]{0,40}(?:\|lintel)?"
    r"|door\|[0-9a-f]{0,12}\|[0-9]{1,5}x(?:[0-9]{1,5}|n)"
    r"|finish\|(?:floor|walls|ceiling)\|[0-9a-f]{10}"
    r"|(?:roof|wet)\|[0-9a-f]{10}"
    r"|underground\|(?:slab|slope|step|edge|shelf|wall|yard_wall|deck_step)\|[0-9a-f]{10}"
    rf"|{_EXTENDED_GROUP_PATTERN})$"
)
MAX_LINKED_ITEMS: Final = 200
MAX_SUGGESTIONS: Final = 10

CadVorKindHint = Literal["masonry", "monolith"]
CadVorCoverageStatus = Literal["linked", "not_in_vor"]
# Почему строка предложена: совпала толщина, вид или слова материала.
CadVorSuggestReason = Literal["thickness", "kind", "material"]


class CadVorSheetColumnsRead(BaseModel):
    """Какие колонки распознаны на листе: роль -> номер колонки с единицы."""

    sheet: str
    header_row: int
    rows_count: int
    columns: dict[str, int]


class CadVorItemRead(BaseModel):
    """Строка ВОР; `quantity` - справочно."""

    id: UUID
    document_id: UUID
    row_no: int
    sheet: str
    code: str | None
    name: str
    unit: str | None
    quantity: float | None
    section: str | None
    thickness_hint_mm: int | None
    kind_hint: CadVorKindHint | None


class CadVorLostLinkRead(BaseModel):
    """Связь прежнего ВОР, которую на новый перенести нельзя: позицию выбирает человек."""

    group_key: str
    # Строка прежнего ВОР.
    item: CadVorItemRead
    # Такой позиции в новом ВОР нет; либо одинаковых позиций несколько и выбрать между ними нечем.
    reason: Literal["not_found", "ambiguous"]


class CadVorLinksCarryRead(BaseModel):
    """Что стало со связями прежнего ВОР при загрузке нового."""

    from_document_id: UUID
    carried: int
    lost: list[CadVorLostLinkRead]


class CadVorDocumentRead(BaseModel):
    id: UUID
    project_id: UUID
    file_name: str
    sha256: str
    size: int
    sheet_names: list[str]
    header_row: int
    columns: list[CadVorSheetColumnsRead]
    rows_count: int
    uploaded_by: UUID | None
    created_at: datetime
    # Только в ответе на загрузку; `None` - прежнего ВОР не было.
    links_carry: CadVorLinksCarryRead | None = None


class CadVorItemsRead(BaseModel):
    total: int
    items: list[CadVorItemRead]


class CadVorLinkRead(BaseModel):
    id: UUID
    group_key: str
    item: CadVorItemRead
    created_at: datetime


class CadVorFromRevisionWrite(BaseModel):
    """ВОР из документов проекта: ревизия книги .xlsx, которую нужно разобрать."""

    revision_id: UUID


class CadVorLinksWrite(BaseModel):
    """Полный набор строк ВОР группы: прежние связи группы заменяются."""

    vor_item_ids: list[UUID] = Field(default_factory=list, max_length=MAX_LINKED_ITEMS)


class CadVorSuggestionRead(BaseModel):
    """Строка-кандидат для группы: подсказка, связь ставит человек."""

    item: CadVorItemRead
    score: int
    reasons: list[CadVorSuggestReason]


class CadVorCoverageGroupRead(BaseModel):
    """Группа итогов листа и связанные с ней строки ВОР."""

    group_key: str
    kind: CadConstructionKind
    element: CadGroupElement = "construction"
    thickness_mm: float
    material: CadMaterial | None
    status: CadVorCoverageStatus
    # Справочно: количества ВОР с количествами CAD не сравниваются.
    items: list[CadVorItemRead]


class CadVorCoverageRead(BaseModel):
    """Сверка листа с ВОР: что из конструкций листа в ВОР не вошло."""

    job_id: UUID
    page_index: int
    view: int
    # ВОР загружен? Нет - подсвечивать нечего: `not_in_vor_keys` и `thickness_not_in_vor` пусты.
    has_vor: bool
    groups: list[CadVorCoverageGroupRead]
    # id конструкций (в итоги входят только со статусом ok), чья группа не связана со строкой ВОР.
    not_in_vor_keys: list[str]
    # Толщины, встречающиеся в наименованиях текущего ВОР, по возрастанию.
    vor_thicknesses: list[int]
    # group_key групп, чья толщина в ВОР не встречается ни разу: подсказка проверки номиналов.
    thickness_not_in_vor: list[str]


# Входные данные CAD для сверки и диагностика полноты исходных листов.
if TYPE_CHECKING:
    from app.contracts.vor_fill import SheetSource
    from app.services.cad_constructions import SheetResult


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
