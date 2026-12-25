"""Какие листы CAD складываются в объёмы проекта и в «Здание».

Конструкции считаются по листам любого документа, но этаж в объёмы входит один раз: стены и плиты
того же этажа есть и на планах ВК, ОВ, ЭОМ, и в КР. Правило отбора:

- документ, убранный из расчёта человеком, не участвует;
- складывается один раздел проекта - первый из `SECTION_PRIORITY`, у которого есть посчитанные планы
  (АР, без него КР, затем документы без опознанного раздела, затем остальные);
- документ без опознанного раздела, который человек сам включил в расчёт, складывается всегда.

Отсеянный лист не пропадает молча: причина уходит в список пропущенных листов ВОР и в служебные
листы «Здания». Повторный план того же раздела находит сборка здания (`find_superseded`), общий план
этажа рядом с планами его частей «в осях» - `cad_building3d_overviews` (ADR-0065).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from app.services.consistency.dictionaries import SheetKind
from app.services.document_sections import SectionId

if TYPE_CHECKING:
    from app.services.cad_building3d import SheetRef

ExclusionReason = Literal["not_in_calc", "other_section"]

SECTION_PRIORITY: Final[tuple[SectionId, ...]] = (
    "ar",
    "kr",
    "other",
    "ios1",
    "ios2",
    "ios3",
    "ios4",
    "ios5",
    "ios6",
    "ios7",
    "general",
    "pb",
    "odi",
    "ee",
    "pos",
    "pzu",
    "oos",
    "surveys",
    "sm",
    "tables",
    "bim",
    "packages",
)
SECTION_LABELS: Final[dict[SectionId, str]] = {
    "ar": "АР",
    "kr": "КР",
    "other": "без раздела",
    "ios1": "ИОС1 (ЭОМ)",
    "ios2": "ИОС2 (водоснабжение)",
    "ios3": "ИОС3 (водоотведение)",
    "ios4": "ИОС4 (ОВиК)",
    "ios5": "ИОС5 (СС)",
    "ios6": "ИОС6",
    "ios7": "ИОС7",
    "general": "ПЗ",
    "pb": "ПБ",
    "odi": "ОДИ",
    "ee": "ЭЭ",
    "pos": "ПОС",
    "pzu": "ПЗУ",
    "oos": "ООС",
    "surveys": "изыскания",
    "sm": "сметы",
    "tables": "таблицы",
    "bim": "BIM",
    "packages": "пакеты распознавания",
}


@dataclass(frozen=True, slots=True)
class ExcludedSheet:
    """Лист, не вошедший в объёмы, и причина для человека."""

    sheet: SheetRef
    reason: ExclusionReason
    message: str


@dataclass(frozen=True, slots=True)
class CalcSelection:
    sheets: list[SheetRef]
    excluded: list[ExcludedSheet]


def _may_be_plan(sheet: SheetRef) -> bool:
    """По паспорту лист - план этажа либо паспорта нет: разрез не делает раздел основным."""
    return sheet.passport_kind in (None, SheetKind.FLOOR_PLAN.value)


def is_forced(sheet: SheetRef) -> bool:
    """Документ без опознанного раздела, который человек сам включил: складывается всегда."""
    return sheet.section == "other" and sheet.include_override is True


def main_section(sheets: Sequence[SheetRef]) -> SectionId | None:
    """Раздел, по которому считаются этажи; листов нет - `None`.

    Сначала планы с посчитанными конструкциями: раздел, чьи листы ещё в очереди или упали, не
    оставляет проект без объёмов, пока другой раздел посчитан.
    """
    plans = [s for s in sheets if _may_be_plan(s)]
    ready = [s for s in plans if s.walls_key is not None]
    present = {s.section for s in ready or plans or sheets}
    return next((section for section in SECTION_PRIORITY if section in present), None)


def select_calc_sheets(sheets: Sequence[SheetRef]) -> CalcSelection:
    """Листы для объёмов в исходном порядке и отсеянные с причиной."""
    main = main_section([s for s in sheets if s.include_override is not False])
    kept: list[SheetRef] = []
    excluded: list[ExcludedSheet] = []
    for sheet in sheets:
        if sheet.include_override is False:
            message = f"{sheet.label}: документ убран из расчёта"
            excluded.append(ExcludedSheet(sheet, "not_in_calc", message))
        elif main is None or sheet.section == main or is_forced(sheet):
            kept.append(sheet)
        else:
            message = (
                f"{sheet.label}: раздел {SECTION_LABELS[sheet.section]}, "
                f"конструкции этажей считаются по разделу {SECTION_LABELS[main]}"
            )
            excluded.append(ExcludedSheet(sheet, "other_section", message))
    return CalcSelection(kept, excluded)
