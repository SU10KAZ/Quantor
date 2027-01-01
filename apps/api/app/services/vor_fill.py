"""Заполнение ВОР Заказчика (ADR-0055, п. 7): объекты сверки Quantor и сравнение с позициями ВОР.

Листы передаёт вызывающий. Количества Заказчика служат только для сравнения.
Типовые планы учитываются по этажам. Фасады и кровля учитываются один раз.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.contracts import cad_vor as cad_inputs
from app.contracts import vor_fill as contracts
from app.contracts.cad_constructions import CadConstructionGroupRead, CadValueSource
from app.contracts.cad_roof import CadRoofLayerRead
from app.contracts.cad_vor import CadVorLinkRead
from app.contracts.vor_fill import (
    VorCompletenessFlag,
    VorFillItemRead,
    VorFillStatus,
    VorObjectKind,
    VorObjectRead,
    VorQuantityRead,
    VorQuantityUnit,
    VorVerificationStatus,
    _in_unit,
    _part,
    _status,
    _unique_sources,
)
from app.services import cad_vor as vor_service
from app.services import vor_suggest_rules as rules
from app.services.cad_roof import rise_assumed

if TYPE_CHECKING:
    from app.services.cad_facade_takeoff import FacadeObjects, FacadeTakeoff
    from app.services.vor_fill_ar_elements import ArElements, FloorSlab
    from app.services.vor_fill_kr_monolith import FloorStatuses, KrSheet


# Сохраняем интерфейс сервиса для сборщиков листов, выгрузок и подсказок.
Level = contracts.Level
SheetSource = contracts.SheetSource
awaiting = contracts.awaiting
FinishObjects = cad_inputs.FinishObjects
Missing = cad_inputs.Missing
RoofObjects = cad_inputs.RoofObjects
SheetObjects = cad_inputs.SheetObjects
_m2 = cad_inputs._m2
missing_warning = cad_inputs.missing_warning
roof_incomplete = cad_inputs.roof_incomplete
roof_warnings = cad_inputs.roof_warnings
DOOR_WORDS = rules.DOOR_WORDS
SURFACE_WORDS = rules.SURFACE_WORDS
_digest = rules._digest
door_key = rules.door_key
finish_key = rules.finish_key
roof_key = rules.roof_key
normalize_unit = rules.normalize_unit
is_fill_key = rules.is_fill_key
suggest = rules.suggest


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
        title.append(rules.MATERIAL_LABELS.get(material, material))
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


def build_objects(
    sheets: Sequence[SheetObjects],
    finishes: Sequence[FinishObjects],
    roofs: Sequence[RoofObjects] = (),
    *,
    facades: FacadeTakeoff | Sequence[FacadeObjects] = (),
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
            entry = acc.setdefault(key, _Acc("construction", rules.construction_title(total)))
            entry.touch(sheet.source)
            for unit, value in _construction_quantities(total):
                entry.add(sheet.source, unit, value, sheet.source.floors)
            if total.element == "construction" and total.kind in sheet.missing.kinds:
                entry.incomplete = True  # толщина части конструкций вида неизвестна
        for kind, thickness, material in sheet.missing.groups:
            key = vor_service.group_key(kind, thickness, material)
            entry = acc.setdefault(
                key, _Acc("construction", rules._title(kind, thickness, material, "construction"))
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
            entry = acc.setdefault(key, _Acc("door", rules.door_title(opening, height)))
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
                    key,
                    _Acc("finish", rules.finish_title(layer.surface, layer.work, layer.material)),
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
                entry = acc.setdefault(key, _Acc("roof", rules.roof_title(*composition)))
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
    if facades:
        from app.services.vor_fill_facades import build_facade_objects

        objects.extend(build_facade_objects(facades))
    return objects


def unavailable_kinds(
    objects: Sequence[VorObjectRead],
    *,
    sheets_count: int,
    mop_zones_count: int,
    roof_areas_count: int = 0,
    facade_views_count: int = 0,
) -> list[contracts.VorKindUnavailableRead]:
    present = {obj.kind for obj in objects}
    empty = "нет листов с готовыми конструкциями"
    reasons: dict[VorObjectKind, str] = {
        "construction": empty if sheets_count == 0 else "на листах нет учтённых конструкций",
        "door": empty if sheets_count == 0 else "в результатах конструкций нет дверных проёмов",
        "finish": "зон МОП в проекте нет"
        if mop_zones_count == 0
        else "у зон МОП нет слоёв отделки: назначьте шаблоны отделки",
    }
    if roof_areas_count:
        reasons["roof"] = "участки кровли не приняты или принятым не задан состав"
    if facade_views_count:
        reasons["facade"] = "нет принятых элементов фасада с привязкой и определённой системой"
    return [
        contracts.VorKindUnavailableRead(kind=k, reason=r)
        for k, r in reasons.items()
        if k not in present
    ]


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
