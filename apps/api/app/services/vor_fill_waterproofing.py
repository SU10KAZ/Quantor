"""Мокрые помещения в сборке проекта: объекты «Объёмов» и ВОР, неполнота, предупреждения (ADR-0072).

Величины помещений считает ведомость листа (`cad_waterproofing_sheet`), здесь они складываются по
составу и основанию. «Требование ПД», «допущение» и «решение владельца» - разные строки. Число слоёв
стоит в названии, площадь на него не умножается; на этажи типового листа - умножается. Непринятое в
количества не входит, о нём говорит только признак «неполно» с причиной. Модуль чистый: листы читает
вызывающий.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.contracts.cad_waterproofing import (
    CadWaterproofingTemplateRead,
    CadWetRoomRead,
    CadWetSheetRead,
    CadWetWarningRead,
    WaterproofingBasis,
    WetWarningCode,
)
from app.contracts.vor_fill import VorKindUnavailableRead, VorObjectRead, VorQuantityRead
from app.services import cad_vor as vor_service
from app.services import vor_fill
from app.services.vor_fill import SheetSource

BASIS_LABELS: Final[Mapping[WaterproofingBasis, str]] = {
    "requirement": "требование ПД",
    "assumption": "допущение",
    "owner": "решение владельца",
}
# Почему мокрые помещения листа неполны; порядок - порядок предупреждений проекта.
WARNING_TEXTS: Final[Mapping[WetWarningCode, str]] = {
    "rooms_not_computed": "не посчитаны, пересчитайте конструкции листов",
    "engine_skipped": "посчитаны не полностью: движок пропустил часть проверок, сверьте с планом",
    "frame_missing": "кадр листа не подтверждён, решения не определены",
    "unreviewed": "не проверены и в объёмы не входят",
    "class_unknown": "вид помещения не определён",
    "marks_unplaced": "есть марки без контура, обведите помещения вручную",
    "expl_unplaced": (
        "есть в экспликации, но на плане не найдены: обведите их или отметьте «Не считать»"
    ),
    "kitchen_zone_missing": "у кухни не найдена кухонная зона",
    "no_template": "приняты без состава",
    "template_mismatch": "состав не подходит виду или владельцу помещения",
    "decision_outdated": "помещение изменилось после решения",
    "decision_lost": "решения потеряны",
    "decision_conflict": "два решения на одно помещение",
    "rooms_overlap": "одно место принято дважды",
    "upstand_undefined": "длина завода на стены не определена",
}


@dataclass(frozen=True, slots=True)
class WetObjects:
    """Мокрые помещения вида листа; `source` - с этажностью листа."""

    source: SheetSource
    sheet: CadWetSheetRead
    # Общий план, часть конструкций которого посчитана на планах частей.
    reduced: bool = False
    # Помещения общего плана, большая часть стен которых посчитана на планах частей.
    covered: frozenset[str] = frozenset()

    @classmethod
    def on_overview(
        cls, source: SheetSource, sheet: CadWetSheetRead, excluded: frozenset[str]
    ) -> WetObjects:
        """`excluded` - конструкции общего плана, посчитанные на планах частей."""
        return cls(
            source,
            sheet,
            reduced=True,
            covered=frozenset(room.id for room in sheet.rooms if _covered(room, excluded)),
        )

    @property
    def counted(self) -> list[CadWetRoomRead]:
        return [r for r in self.sheet.rooms if r.counted and r.id not in self.covered]

    @property
    def left_out(self) -> list[CadWetRoomRead]:
        """Принятые помещения, которые должны прийти с планов частей."""
        return [r for r in self.sheet.rooms if r.counted and r.id in self.covered]

    @property
    def warnings(self) -> list[CadWetWarningRead]:
        """Предупреждения листа без помещений, которые отвечают на планах частей."""
        live: list[CadWetWarningRead] = []
        for warning in self.sheet.warnings:
            ids = [room_id for room_id in warning.room_ids if room_id not in self.covered]
            if ids or not warning.room_ids:
                live.append(warning.model_copy(update={"room_ids": ids}))
        return live

    @property
    def incomplete(self) -> bool:
        return bool(self.warnings) if self.covered else self.sheet.incomplete


def _covered(room: CadWetRoomRead, excluded: frozenset[str]) -> bool:
    """Больше половины граничных стен уже посчитано; у ручного контура стен нет - не определить."""
    walls = set(room.wall_ids)
    return 2 * len(walls & excluded) > len(walls)


def in_project(
    sheets: Sequence[WetObjects], templates: Sequence[CadWaterproofingTemplateRead]
) -> list[WetObjects]:
    """Листы, если гидроизоляцию в проекте считают: есть состав или хоть одно решение человека.

    Помещения движок находит на любом плане этажа: без этой проверки каждый проект получил бы
    «помещения не проверены», даже если гидроизоляция в нём не нужна.
    """
    started = any(item.scope == "rooms" for item in templates) or any(
        sheet.sheet.lost_decisions
        or any(room.decision is not None for room in sheet.sheet.rooms)
        or any(mark.decision is not None for mark in sheet.sheet.unplaced)
        or any(row.decision is not None for row in sheet.sheet.expl_unplaced)
        for sheet in sheets
    )
    return list(sheets) if started else []


# --------------------------------------------------------------------------- объекты


def wet_key(template: CadWaterproofingTemplateRead) -> str:
    """Состав и основание. Высота завода не входит: работу она не меняет, она - в пояснении."""
    composition = [
        template.work,
        template.material,
        template.coats,
        None
        if template.thickness_mm is None
        else vor_service.format_thickness(template.thickness_mm),
        template.basis,
    ]
    return f"wet|{vor_fill._digest(json.dumps(composition, ensure_ascii=False), 10)}"


def _coats(count: int) -> str:
    """«1 слой», «2 слоя», «5 слоёв»; больше пяти состав не допускает."""
    return "1 слой" if count == 1 else f"{count} {'слоя' if count < 5 else 'слоёв'}"


def wet_title(template: CadWaterproofingTemplateRead) -> str:
    parts = [
        f"Мокрые помещения ({BASIS_LABELS[template.basis]}): {template.work}",
        template.material,
        _coats(template.coats),
    ]
    if template.thickness_mm is not None:
        parts.append(f"{vor_service.format_thickness(template.thickness_mm)} мм")
    return ", ".join(parts)


@dataclass(slots=True)
class _Row:
    title: str
    basis: WaterproofingBasis
    area_m2: float = 0.0
    rooms: int = 0
    # Завод на стены в составе площади: высота (мм) - площадь.
    upstands: dict[float, float] = field(default_factory=dict)
    # Лист и его площадь со всеми этажами.
    sources: dict[SheetSource, float] = field(default_factory=dict)

    def note(self) -> str:
        """Основание с площадью: позиция ВОР со связями на две строки покажет, что в ней чьё."""
        parts = [
            f"{BASIS_LABELS[self.basis]}: {vor_fill._m2(self.area_m2)} м²",
            f"помещений: {self.rooms}",
        ]
        parts += [
            f"в т. ч. завод {vor_service.format_thickness(height)} мм: {vor_fill._m2(area)} м²"
            for height, area in sorted(self.upstands.items())
            if height
        ]
        return ", ".join(parts)


def build_wet_objects(
    sheets: Sequence[WetObjects], templates: Sequence[CadWaterproofingTemplateRead]
) -> list[VorObjectRead]:
    """Принятые помещения проекта по составу и основанию, с учётом этажей листа."""
    by_id: dict[uuid.UUID, CadWaterproofingTemplateRead] = {item.id: item for item in templates}
    rows: dict[str, _Row] = {}
    for sheet in sheets:
        floors = sheet.source.floors
        for room in sheet.counted:
            template = None if room.template_id is None else by_id.get(room.template_id)
            if template is None or room.total_m2 is None:
                continue
            row = rows.setdefault(wet_key(template), _Row(wet_title(template), template.basis))
            area_m2 = room.total_m2 * floors
            row.area_m2 += area_m2
            row.sources[sheet.source] = row.sources.get(sheet.source, 0.0) + area_m2
            row.rooms += floors
            if room.upstand_mm is not None and room.upstand_m2 is not None:
                row.upstands[room.upstand_mm] = (
                    row.upstands.get(room.upstand_mm, 0.0) + room.upstand_m2 * floors
                )
    # Какого состава непринятое, неизвестно: неполны все строки мокрых помещений.
    incomplete = any(sheet.incomplete for sheet in sheets)
    return [
        VorObjectRead(
            group_key=key,
            kind="waterproofing",
            title=row.title,
            quantities=[VorQuantityRead(unit="m2", value=round(row.area_m2, 4))],
            incomplete=incomplete,
            sources=[
                source.read([VorQuantityRead(unit="m2", value=round(area, 4))])
                for source, area in row.sources.items()
            ],
            note=row.note(),
        )
        for key, row in sorted(rows.items(), key=lambda pair: (pair[1].title, pair[0]))
    ]


def wet_unavailable(
    objects: Sequence[VorObjectRead], sheets: Sequence[WetObjects]
) -> list[VorKindUnavailableRead]:
    """Почему строк нет; гидроизоляцию в проекте не считают - пусто, как у кровли."""
    if not sheets or any(obj.kind == "waterproofing" for obj in objects):
        return []
    if any(s.sheet.rooms or s.sheet.unplaced or s.sheet.expl_unplaced for s in sheets):
        reason = "мокрые помещения не приняты или принятым не задан состав"
    elif any(sheet.incomplete for sheet in sheets):
        reason = "помещения посчитаны не на всех листах: пересчитайте конструкции"
    else:
        reason = "мокрых помещений на листах нет"
    return [VorKindUnavailableRead(kind="waterproofing", reason=reason)]


# --------------------------------------------------------------------------- пояснения


def _labels(found: Iterable[tuple[SheetSource, int]]) -> str:
    """«План 1 · лист 1 (3); План 2 · лист 2»; в скобках - помещений на листе."""
    return "; ".join(
        f"{source.label} ({count})" if count else source.label for source, count in found
    )


def wet_warnings(sheets: Sequence[WetObjects]) -> list[str]:
    """Что из мокрых помещений в количества не вошло или требует проверки.

    Площадь непринятого не называется: его величина - дело ведомости листа.
    """
    result: list[str] = []
    by_code: dict[WetWarningCode, list[tuple[SheetSource, int]]] = {}
    for sheet in sheets:
        for warning in sheet.warnings:
            by_code.setdefault(warning.code, []).append((sheet.source, len(warning.room_ids)))
    for code, text in WARNING_TEXTS.items():
        if code in by_code:
            result.append(f"Мокрые помещения: {text}. Листы: {_labels(by_code[code])}.")
    left_out = [(s.source, len(s.left_out)) for s in sheets if s.left_out]
    if left_out:
        result.append(
            "Мокрые помещения общего плана этажа не сложены: их стены посчитаны на планах частей, "
            f"помещения принимают там. Листы: {_labels(left_out)}."
        )
    whole = [(s.source, len(s.counted)) for s in sheets if s.reduced and s.counted]
    if whole:
        result.append(
            "Мокрые помещения общего плана этажа сложены - проверьте, что их нет на планах "
            f"частей. Листы: {_labels(whole)}."
        )
    return result


def skipped_note(sheet: CadWetSheetRead) -> str:
    """Дополнение к причине пропуска листа: принятое на нём не теряется молча."""
    accepted = sheet.totals.accepted
    if accepted is None or not accepted.rooms or accepted.total_m2 is None:
        return ""
    return (
        " Принятые мокрые помещения этого листа в объёмы не добавлены: "
        f"{accepted.rooms}, на этаж {vor_fill._m2(accepted.total_m2)} м²."
    )
