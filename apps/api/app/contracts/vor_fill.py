"""Контракты заполнения ВОР Заказчика (ADR-0055, п. 7): сравнение и выгрузка копии формы.

Количества Quantor - только от движка (конструкции, проёмы, отделка зон МОП, кровля,
гидроизоляция мокрых помещений и подземной части), с происхождением: лист, вид, задание. Количества
Заказчика ни во что не подставляются: они стоят рядом. Цен нет. Не определено - `None`, а не 0.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_clashes import Box, ClashSeverity
from app.contracts.cad_constructions import CadValueSource
from app.contracts.cad_pipeline import CadSheetState
from app.contracts.cad_vor import CadVorItemRead

# Допуск совпадения количества с ВОР, доля от количества Заказчика.
MATCH_TOLERANCE: Final = 0.02

VorObjectKind = Literal[
    "construction",
    "door",
    "finish",
    "roof",
    "waterproofing",
    "underground",
    "kr_monolith",
    "lift",
    "stair",
    "facade",
]
VorDiscipline = Literal["KR", "AR", "COMMON"]
VorVerificationStatus = Literal[
    "verified", "assumed", "review_pending", "incomplete", "clash_open", "hold_do_not_guess"
]
VorKrArStatus = Literal[
    "kr_confirmed", "ar_only", "ar_suppressed_by_kr", "conflict_hold", "not_applicable"
]
VorCompletenessFlag = Literal[
    "missing_height",
    "missing_thickness",
    "missing_material",
    "lintel_no_volume",
    "window_infill_unassigned",
    "unaccepted_sheet",
    "unapproved_view",
    "open_remark",
    "open_clash_critical",
    "open_clash_major",
    "kr_ar_conflict",
    "hold_do_not_guess",
    "skill_assumption",
    "unknown_floor_assignment",
    "overview_overlap_risk",
    "unverified_slab_hole",
    "missing_ifc_export",
    "double_allocation_risk",
    "unit_mismatch",
    "split_unavailable",
    "key_fallback_block_name",
]
# Единица количества объекта: м3, м2, м, шт.
VorQuantityUnit = Literal["m3", "m2", "m", "pcs"]
VorFillStatus = Literal["match", "differs", "no_quantor", "unit_mismatch", "no_customer"]


class VorQuantityRead(BaseModel):
    unit: VorQuantityUnit
    value: float


class VorElementContribution(BaseModel):
    """Вклад элемента в объект сверки с адресом на листе и в выгрузке IFC."""

    element_id: str
    discipline: VorDiscipline
    source_authority: str | None = None
    building_key: str | None = None
    section: str | None = None
    storey_floor: int | None = None
    storey_label: str | None = None
    elevation_mm: int | None = None
    revision_id: UUID | None = None
    job_id: UUID | None = None
    page_index: int | None = None
    view: int | None = None
    sheet_label: str | None = None
    axes_label: str | None = None
    view_key: str | None = None
    bbox_pt: Box | None = None
    evidence_id: str | None = None
    quantities: list[VorQuantityRead] = Field(default_factory=list)
    global_id: str | None = None
    ifc_entity: str | None = None
    ifc_namespace: str | None = None
    ifc_build_id: str | None = None
    resolution_source: str | None = None
    assumption_ids: tuple[str, ...] = ()
    sheet_state: CadSheetState | None = None
    view_approved: bool | None = None
    open_remark_ids: tuple[str, ...] = ()
    clash_fingerprints: tuple[str, ...] = ()
    max_clash_severity: ClashSeverity | None = None
    completeness_flags: tuple[VorCompletenessFlag, ...] = ()


class VorTraceEntryRead(BaseModel):
    """Связь позиции ВОР с конкретным элементом через группу сверки."""

    group_key: str
    kind: VorObjectKind
    title: str
    contribution: VorElementContribution
    vor_item_id: UUID | None = None
    verification_status: VorVerificationStatus | None = None
    kr_ar_status: VorKrArStatus | None = None


class VorTracePageRead(BaseModel):
    """Страница вкладов элементов. Общее число записей относится ко всей выборке."""

    total: int
    offset: int
    limit: int
    entries: list[VorTraceEntryRead]


class VorReadinessRead(BaseModel):
    """Готовность объектов к сверке. У одного объекта может быть несколько причин неполноты."""

    total_objects: int
    by_status: dict[VorVerificationStatus, int] = Field(default_factory=dict)
    by_flag: dict[VorCompletenessFlag, int] = Field(default_factory=dict)


class ProjectVolumeSplitRead(BaseModel):
    """Величина строки по приёмке листов; вместе части дают количество строки
    (с точностью до округления вклада листа до 4 знаков).

    `accepted` - листы в состоянии `done`, `review` - все остальные посчитанные листы. Пустой
    список - посчитанной величины в этой части нет; если при этом часть неполна, она не ноль, а
    неизвестна.
    """

    accepted: list[VorQuantityRead]
    accepted_incomplete: bool
    review: list[VorQuantityRead]
    review_incomplete: bool


class VorSourceFloorRead(BaseModel):
    """Этаж листа и вклад листа на нём.

    Вклад типового листа делится на его этажи поровну - так же, как он на них умножен; вместе этажи
    дают вклад листа точно. Уровень без номера (кровля, технический этаж) - `floor` пуст.
    """

    floor: int | None
    label: str
    # Пусто - этаж известен, а величина не определена.
    quantities: list[VorQuantityRead]


class VorObjectSourceRead(BaseModel):
    """Откуда количество: лист (вид), его задание и примечание (типовые этажи листа).

    Подземную часть человек проводит на листе документа: задания CAD и вида у неё нет.
    """

    label: str
    revision_id: UUID
    job_id: UUID | None
    page_index: int
    view: int | None
    note: str | None
    # `None` - запись листа не найдена.
    sheet_id: UUID | None = None
    # Состояние листа сейчас, принят - `done`; `None` - листа нет среди текущих (загружена новая
    # ревизия). У подземной части - `done`: в источники входят только принятые человеком части.
    state: CadSheetState | None = None
    # Пусто - этаж листа не определён либо неизвестно, какой из этажей посчитан на другом листе.
    # У позиции ВОР - вклад связанных с ней объектов в её единице.
    floors: list[VorSourceFloorRead] = []


class VorObjectRead(BaseModel):
    """Объект сверки Quantor с количествами, источниками и сведениями о проверке."""

    group_key: str
    kind: VorObjectKind
    title: str
    quantities: list[VorQuantityRead]
    # Часть листов дала неопределённую величину: сумма неполная.
    incomplete: bool
    sources: list[VorObjectSourceRead]
    # Допущения в количестве: завод ковра на стены, толщина, заданная по участку; у
    # гидроизоляции - основание с площадью.
    note: str | None = None
    # «Принято / на проверке»; `None` - разбить нечем.
    split: ProjectVolumeSplitRead | None = None
    discipline: VorDiscipline | None = None
    source_authority: str | None = None
    door_height_source: CadValueSource | None = None
    verification_status: VorVerificationStatus | None = None
    kr_ar_status: VorKrArStatus | None = None
    completeness_flags: tuple[VorCompletenessFlag, ...] = ()
    contributions: tuple[VorElementContribution, ...] = ()
    trace_count: int = 0


class VorKindUnavailableRead(BaseModel):
    """Почему объектов вида нет (или не по всем листам)."""

    kind: VorObjectKind
    reason: str


class VorFillItemRead(BaseModel):
    """Позиция ВОР, связанная с объектами Quantor, и сравнение количеств."""

    item: CadVorItemRead
    status: VorFillStatus
    customer_quantity: float | None
    # Единица позиции, приведённая к виду движка; `None` - единица не распознана.
    unit: VorQuantityUnit | None
    quantor_quantity: float | None
    # Части `quantor_quantity` по приёмке листов. 0 - в этой части ничего нет, `None` - количества
    # нет или эта часть не определена.
    accepted_quantity: float | None = None
    review_quantity: float | None = None
    # Есть непринятый лист или недоступна разбивка по приёмке. Разница не определена.
    awaiting: bool = False
    # Хотя бы один связанный объект неполон: количество Quantor может быть занижено.
    incomplete: bool
    difference: float | None
    difference_percent: float | None
    group_keys: list[str]
    # Связанные ключи, которых нет в текущем результате проекта.
    missing_group_keys: list[str]
    # Листы связанных объектов без повторов.
    sources: list[VorObjectSourceRead]
    # Пояснения связанных объектов.
    note: str | None = None
    disciplines: tuple[VorDiscipline, ...] = ()
    verification_status: VorVerificationStatus | None = None
    kr_ar_status: VorKrArStatus | None = None
    completeness_flags: tuple[VorCompletenessFlag, ...] = ()
    trace_count: int = 0


class VorFillRead(BaseModel):
    document_id: UUID | None
    has_vor: bool
    items: list[VorFillItemRead]
    # Объекты Quantor без связи: кандидаты в «нет в ВОР».
    unlinked: list[VorObjectRead]
    # Все объекты проекта (для выбора связи у позиции).
    objects: list[VorObjectRead]
    unavailable: list[VorKindUnavailableRead]
    warnings: list[str]
    skipped_sheets: list[str]


class VorFillExportRead(BaseModel):
    """Выгруженный файл: копия формы Заказчика с колонками Quantor."""

    file_name: str
    size: int
    created_at: datetime
    download_url: str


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
    job_id: UUID
    page_index: int
    view: int
    note: str | None = None
    floors: int = 1  # число этажей листа: количества типового листа умножаются на него
    revision_id: UUID = field(kw_only=True)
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
    found: dict[tuple[UUID, int, int | None], list[VorObjectSourceRead]] = defaultdict(list)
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
