"""Строки подземной гидроизоляции для сборки объёмов и ВОР (ADR-0073).

Одна строка - вид части, состав и основание. «Требование ПД», «допущение» и «решение владельца» -
разные строки: признак «допущение» у части сильнее основания состава. Число слоёв стоит в названии,
площадь на него не умножается, на этажи - тоже. Части без состава в строки не входят: какой материал
считать, неизвестно, и ведомость неполна.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_underground import (
    CadUndergroundPartRead,
    CadUndergroundRead,
    CadUndergroundSheetRef,
)
from app.contracts.cad_underground_params import PartKind
from app.contracts.cad_waterproofing import CadWaterproofingTemplateRead, WaterproofingBasis

KIND_TITLES: Final[Mapping[PartKind, str]] = {
    "slab": "низ плиты",
    "slope": "скосы и приямки плиты",
    "step": "уступы низа плиты",
    "edge": "края плиты",
    "shelf": "полки плиты",
    "wall": "стены в грунте",
    "yard_wall": "стены в засыпке дворов",
    "deck_step": "уступы плиты покрытия",
}
BASIS_TITLES: Final[Mapping[WaterproofingBasis, str]] = {
    "requirement": "требование ПД",
    "assumption": "допущение",
    "owner": "решение владельца",
}


@dataclass(frozen=True, slots=True)
class UndergroundRow:
    """Готовая строка: ключ `underground|<вид>|<хеш состава и основания>`, площадь - м²."""

    group_key: str
    title: str
    kind: PartKind
    basis: WaterproofingBasis
    area_m2: float
    note: str
    part_ids: tuple[uuid.UUID, ...]
    sheets: tuple[CadUndergroundSheetRef, ...]
    # Площадь частей каждого листа в порядке `sheets`; части без листа - только в `area_m2`.
    sheet_areas_m2: tuple[float, ...]
    # В ведомости есть непринятое или не определённое: сумма может вырасти.
    incomplete: bool


def _basis(
    part: CadUndergroundPartRead, template: CadWaterproofingTemplateRead
) -> WaterproofingBasis:
    return "assumption" if part.assumption else template.basis


def _number(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0").replace(".", ",")


def _key(kind: PartKind, template: CadWaterproofingTemplateRead, basis: WaterproofingBasis) -> str:
    thickness = None if template.thickness_mm is None else _number(template.thickness_mm)
    composition = [template.work, template.material, template.coats, thickness, basis]
    digest = hashlib.sha256(json.dumps(composition, ensure_ascii=False).encode()).hexdigest()
    return f"underground|{kind}|{digest[:10]}"


def _title(
    kind: PartKind, template: CadWaterproofingTemplateRead, basis: WaterproofingBasis
) -> str:
    coats = template.coats
    words = [
        f"Подземная часть, {KIND_TITLES[kind]} ({BASIS_TITLES[basis]}): {template.work}",
        template.material,
        "1 слой" if coats == 1 else f"{coats} {'слоя' if coats < 5 else 'слоёв'}",
    ]
    if template.thickness_mm is not None:
        words.append(f"{_number(template.thickness_mm)} мм")
    return ", ".join(words)


def _note(parts: Sequence[CadUndergroundPartRead]) -> str:
    notes = [f"частей: {len(parts)}"]
    if raised := math.fsum(part.raise_m2 or 0.0 for part in parts):
        notes.append(f"в т. ч. заведение над землёй: {_number(raised)} м²")
    if doors := math.fsum(part.doors_m2 or 0.0 for part in parts):
        notes.append(f"вычтено у дверей: {_number(doors)} м²")
    if any(part.kind == "slope" for part in parts):
        notes.append("наложения соседних скосов не вычтены - допущение")
    return ", ".join(notes)


def underground_rows(
    ledger: CadUndergroundRead, templates: Sequence[CadWaterproofingTemplateRead]
) -> list[UndergroundRow]:
    """Принятые части с составом; порядок - вид, затем название."""
    by_id = {template.id: template for template in templates}
    found: dict[str, tuple[PartKind, WaterproofingBasis, str, list[CadUndergroundPartRead]]] = {}
    for part in ledger.parts:
        template = None if part.template_id is None else by_id.get(part.template_id)
        if not part.counted or template is None:
            continue
        basis = _basis(part, template)
        key = _key(part.kind, template, basis)
        title = _title(part.kind, template, basis)
        found.setdefault(key, (part.kind, basis, title, []))[3].append(part)
    order = list(KIND_TITLES)
    rows: list[UndergroundRow] = []
    for key, (kind, basis, title, parts) in found.items():
        sheets: dict[tuple[uuid.UUID, int], CadUndergroundSheetRef] = {}
        areas: dict[tuple[uuid.UUID, int], list[float]] = {}
        for part in parts:
            if part.sheet is not None:
                page = (part.sheet.revision_id, part.sheet.page_index)
                sheets[page] = part.sheet
                areas.setdefault(page, []).append(part.area_m2 or 0.0)
        rows.append(
            UndergroundRow(
                group_key=key,
                title=title,
                kind=kind,
                basis=basis,
                area_m2=math.fsum(part.area_m2 or 0.0 for part in parts),
                note=_note(parts),
                part_ids=tuple(part.id for part in parts),
                sheets=tuple(sheets.values()),
                sheet_areas_m2=tuple(math.fsum(area) for area in areas.values()),
                incomplete=ledger.incomplete,
            )
        )
    return sorted(rows, key=lambda row: (order.index(row.kind), row.title, row.group_key))
