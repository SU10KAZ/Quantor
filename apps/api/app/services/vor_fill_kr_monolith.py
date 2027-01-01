"""Монолит КР и выбор источника по этажам для ВОР (ADR-0074, ADR-0081).

На входе нормализованные количества одного этажа и готовое решение сверки.
Принадлежность листа зданию не выводится из номера этажа или названия листа.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from math import fsum, isfinite
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from app.contracts.cad_pipeline import CadSheetState
from app.contracts.vor_fill import (
    VorCompletenessFlag,
    VorDiscipline,
    VorElementContribution,
    VorKrArStatus,
    VorObjectKind,
    VorObjectRead,
    VorObjectSourceRead,
    VorQuantityRead,
    VorQuantityUnit,
    VorSourceFloorRead,
    VorVerificationStatus,
)

if TYPE_CHECKING:
    from app.services.vor_fill import SheetSource

KrKind = Literal[
    "foundation_slab",
    "floor_slab",
    "slab_thickening",
    "beam",
    "capital",
    "vertical",
    "wall",
    "pylon",
    "column",
]
FloorStatuses = Mapping[tuple[str, int], VorKrArStatus]
ViewKey = tuple[UUID, int, int | None]
Ring = Sequence[Sequence[float]]
_TITLES: Final[Mapping[KrKind, str]] = {
    "foundation_slab": "Фундаментная плита",
    "floor_slab": "Плита перекрытия",
    "slab_thickening": "Утолщение плиты",
    "beam": "Балка",
    "capital": "Капитель",
    "vertical": "Вертикальная конструкция",
    "wall": "Стена",
    "pylon": "Пилон",
    "column": "Колонна",
}
_AR_CONCRETE: Final = ("monolith_wall", "monolith_column", "monolith_pylon", "floor_slab")


@dataclass(frozen=True, slots=True)
class KrElement:
    element_id: str
    kr_kind: KrKind
    thickness_or_section_mm: float | str | None
    volume_m3: float | None
    grade: str | None = None
    area_m2: float | None = None
    length_m: float | None = None
    shell_mm: Ring = ()
    holes_mm: Sequence[Ring] = ()
    flags: tuple[VorCompletenessFlag, ...] = ()


@dataclass(frozen=True, slots=True)
class KrSheet:
    building_key: str
    floors: tuple[int, ...]
    elements: Sequence[KrElement]
    source: SheetSource | None = None
    # Граница взаимозаменяемых схем. Части плана и независимые комплекты имеют разные ключи.
    plan_key: str = ""
    state: CadSheetState | None = None


def dedupe_typical_floors(sheets: Sequence[KrSheet]) -> list[KrSheet]:
    """Более узкая схема замещает типовую только на перечисленных этажах той же части."""
    taken: dict[tuple[str, str], set[int]] = defaultdict(set)
    result: list[KrSheet] = []
    for sheet in sorted(sheets, key=lambda s: len(set(s.floors))):
        if not sheet.floors:
            raise ValueError("Для схемы КР не заданы этажи")
        used = taken[sheet.building_key, sheet.plan_key]
        floors = tuple(sorted(set(sheet.floors) - used))
        if floors:
            result.append(replace(sheet, floors=floors))
            used.update(floors)
    return result


def positive_mm(value: float | None) -> float | None:
    return value if value is not None and isfinite(value) and value > 0 else None


def key_part(value: str | float | None) -> str:
    """Числа без лишних нулей. Свободный текст вне алфавита ключа заменяется отпечатком."""
    if not isinstance(value, str):
        size = positive_mm(value)
        if size is None:
            return "n"
        return str(round(float(size), 3)).removesuffix(".0")
    text = value.strip().replace("×", "x")
    if not text:
        return "n"
    if re.fullmatch(r"[A-Za-z0-9_.:+-]{1,40}", text):
        return text
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def quantities(
    values: Mapping[VorQuantityUnit, float | None],
    *,
    flags: set[VorCompletenessFlag] | None = None,
) -> list[VorQuantityRead]:
    result: list[VorQuantityRead] = []
    for unit, value in values.items():
        if value is None:
            continue
        if not isfinite(value) or value < 0:
            if flags is not None:
                flags.add("missing_height")
            continue
        result.append(VorQuantityRead(unit=unit, value=round(value, 4)))
    return result


def contribution(
    element_id: str,
    building_key: str,
    floor: int,
    discipline: VorDiscipline,
    source: SheetSource | None,
    state: CadSheetState | None,
    values: Mapping[VorQuantityUnit, float | None],
    flags: Iterable[VorCompletenessFlag] = (),
    resolution: str | None = None,
) -> VorElementContribution:
    reasons = set(flags)
    if resolution == "skill_assumption":
        reasons.add("skill_assumption")
    reasons.add("missing_ifc_export")
    amounts = quantities(values, flags=reasons)
    return VorElementContribution(
        element_id=element_id,
        building_key=building_key,
        storey_floor=floor,
        storey_label=str(floor),
        discipline=discipline,
        source_authority=discipline,
        revision_id=source.revision_id if source else None,
        job_id=source.job_id if source else None,
        page_index=source.page_index if source else None,
        view=source.view if source else None,
        sheet_label=source.label if source else None,
        sheet_state=state,
        quantities=amounts,
        completeness_flags=tuple(sorted(reasons)),
        resolution_source=resolution,
    )


@dataclass(frozen=True, slots=True)
class ElementRow:
    key: str
    kind: VorObjectKind
    title: str
    part: VorElementContribution


def _sum(parts: Iterable[VorElementContribution]) -> list[VorQuantityRead]:
    values: dict[VorQuantityUnit, list[float]] = defaultdict(list)
    for part in parts:
        for q in part.quantities:
            values[q.unit].append(q.value)
    return quantities({unit: fsum(amounts) for unit, amounts in values.items()})


def _sources(
    parts: Sequence[VorElementContribution], originals: Sequence[VorObjectSourceRead] = ()
) -> list[VorObjectSourceRead]:
    sources = {(s.revision_id, s.page_index, s.view): s for s in originals}
    groups: dict[ViewKey, dict[int | None, list[VorElementContribution]]] = defaultdict(dict)
    for part in parts:
        if part.revision_id is None or part.page_index is None:
            continue
        key = part.revision_id, part.page_index, part.view
        if key not in sources:
            sources[key] = VorObjectSourceRead(
                label=part.sheet_label or "",
                revision_id=part.revision_id,
                job_id=part.job_id,
                page_index=part.page_index,
                view=part.view,
                note=None,
                state=part.sheet_state,
            )
        groups[key].setdefault(part.storey_floor, []).append(part)
    result: list[VorObjectSourceRead] = []
    for key, source in sources.items():
        floors = [
            VorSourceFloorRead(
                floor=number, label=items[0].storey_label or "", quantities=_sum(items)
            )
            for number, items in groups.get(key, {}).items()
        ]
        result.append(source.model_copy(update={"floors": floors}))
    return result


def group_rows(rows: Iterable[ElementRow]) -> list[VorObjectRead]:
    """Один ключ на проект. Вклады элементов и листов дают те же суммы, что строка."""
    groups: dict[str, list[ElementRow]] = defaultdict(list)
    for row in rows:
        groups[row.key].append(row)
    result: list[VorObjectRead] = []
    for key, items in sorted(groups.items()):
        first = items[0]
        parts = tuple(row.part for row in items)
        flags = {flag for part in parts for flag in part.completeness_flags}
        incomplete = bool(
            flags.intersection(
                {"missing_height", "missing_thickness", "hold_do_not_guess", "open_clash_critical"}
            )
        )
        status: VorVerificationStatus = "review_pending"
        if "hold_do_not_guess" in flags:
            status = "hold_do_not_guess"
        elif "open_clash_critical" in flags:
            status = "clash_open"
        elif incomplete:
            status = "incomplete"
        elif "skill_assumption" in flags:
            status = "assumed"
        result.append(
            VorObjectRead(
                group_key=key,
                kind=first.kind,
                title=first.title,
                discipline=first.part.discipline,
                source_authority=first.part.source_authority,
                quantities=_sum(parts),
                incomplete=incomplete,
                sources=_sources(parts),
                verification_status=status,
                completeness_flags=tuple(sorted(flags)),
                contributions=parts,
                trace_count=len(parts),
            )
        )
    return result


def build_kr_monolith(sheets: Sequence[KrSheet]) -> list[VorObjectRead]:
    """До арбитража. Объём берётся из расчёта КР, геометрия его не подменяет."""
    rows: list[ElementRow] = []
    for sheet in dedupe_typical_floors(sheets):
        for element in sheet.elements:
            size = key_part(element.thickness_or_section_mm)
            key = f"kr|{element.kr_kind}|{size}|{key_part(element.grade)}"
            title = f"КР · {_TITLES[element.kr_kind]}, {size} мм"
            if element.grade:
                title += f", {element.grade}"
            flags = set(element.flags)
            if size == "n":
                flags.add("missing_thickness")
            elif element.volume_m3 is None:
                flags.add("missing_height")
            for floor in sheet.floors:
                part = contribution(
                    element.element_id,
                    sheet.building_key,
                    floor,
                    "KR",
                    sheet.source,
                    sheet.state,
                    {"m3": element.volume_m3, "m2": element.area_m2, "m": element.length_m},
                    flags,
                )
                rows.append(ElementRow(key, "kr_monolith", title, part))
    return group_rows(rows)


def _ar_parts(
    obj: VorObjectRead, buildings: Mapping[ViewKey, str]
) -> tuple[VorElementContribution, ...]:
    """Прежняя сводка АР хранит только итог группы по виду и этажу."""
    return tuple(
        VorElementContribution(
            element_id=obj.group_key,
            discipline="AR",
            building_key=buildings.get((s.revision_id, s.page_index, s.view)),
            storey_floor=level.floor,
            storey_label=level.label,
            revision_id=s.revision_id,
            job_id=s.job_id,
            page_index=s.page_index,
            view=s.view,
            sheet_label=s.label,
            sheet_state=s.state,
            quantities=level.quantities,
        )
        for s in obj.sources
        for level in s.floors
    )


def arbitrate_kr_ar(
    objects: Sequence[VorObjectRead],
    floor_statuses: FloorStatuses,
    *,
    buildings: Mapping[ViewKey, str] | None = None,
) -> list[VorObjectRead]:
    """Убирает исключённые количества также из этажей и трассы, сохраняя адреса элементов."""
    affected = {
        key for key, value in floor_statuses.items() if value in ("kr_confirmed", "conflict_hold")
    }
    result: list[VorObjectRead] = []
    for obj in objects:
        kr = obj.kind == "kr_monolith"
        if not kr and (
            obj.kind != "construction" or obj.group_key.partition("|")[0] not in _AR_CONCRETE
        ):
            result.append(obj)
            continue
        if not kr and not affected:
            result.append(obj.model_copy(update={"discipline": "AR", "kr_ar_status": "ar_only"}))
            continue
        parts = obj.contributions or _ar_parts(obj, buildings or {})
        flags = set(obj.completeness_flags)
        active: list[VorElementContribution] = []
        decisions: set[VorKrArStatus] = set()
        if not parts or (not obj.contributions and any(not s.floors for s in obj.sources)):
            flags.update(("unknown_floor_assignment", "hold_do_not_guess"))
        for part in parts:
            building, floor = part.building_key, part.storey_floor
            decision: VorKrArStatus = "ar_only"
            reasons = set(part.completeness_flags)
            if building is None or floor is None:
                if kr or any(
                    (building is None or building == b) and (floor is None or floor == f)
                    for b, f in affected
                ):
                    reasons.update(("unknown_floor_assignment", "hold_do_not_guess"))
            else:
                decision = floor_statuses.get((building, floor), "ar_only")
            values = part.quantities
            if decision == "conflict_hold":
                reasons.update(("kr_ar_conflict", "hold_do_not_guess"))
            if "hold_do_not_guess" in reasons:
                values = []
            elif not kr and decision == "kr_confirmed":
                decision = "ar_suppressed_by_kr"
                values = [VorQuantityRead(unit=q.unit, value=0) for q in values]
            elif kr and decision != "kr_confirmed":
                continue
            decisions.add(decision)
            flags.update(reasons)
            active.append(
                part.model_copy(
                    update={
                        "source_authority": decision,
                        "quantities": values,
                        "completeness_flags": tuple(sorted(reasons)),
                    }
                )
            )
        if kr and parts and not active:
            continue
        status: VorKrArStatus = "kr_confirmed" if kr else "ar_only"
        if "conflict_hold" in decisions:
            status = "conflict_hold"
        elif decisions == {"ar_suppressed_by_kr"}:
            status = "ar_suppressed_by_kr"
        update: dict[str, object] = {
            "discipline": "KR" if kr else "AR",
            "kr_ar_status": status,
            "completeness_flags": tuple(sorted(flags)),
        }
        if active:
            update.update(contributions=tuple(active), trace_count=len(active))
        if (
            "hold_do_not_guess" in flags
            or "ar_suppressed_by_kr" in decisions
            or len(active) != len(parts)
        ):
            # Нельзя оставить прежнюю разбивку: compare восстановит из неё исключённую сумму.
            update.update(
                quantities=_sum(active),
                sources=_sources(active, obj.sources),
                split=None,
            )
        if "hold_do_not_guess" in flags:
            update.update(incomplete=True, verification_status="hold_do_not_guess")
        result.append(obj.model_copy(update=update))
    return result
