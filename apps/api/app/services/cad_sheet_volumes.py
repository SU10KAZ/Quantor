"""Предварительные объёмы монолита по листам и видам: чистый расчёт над комплектом масок.

Площадь — из колец маски и подтверждённого масштаба, толщина, отметки и высота — из сведений
движка. Нет основания — строка «не посчитано» с причиной; справочный объём в сумму не входит.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from pydantic import TypeAdapter

from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithPlanPlate,
    MonolithPlanRepeat,
    MonolithPlanUpright,
    MonolithPlanView,
    MonolithPlanViews,
    MonolithScaleMeta,
)
from app.contracts.cad_sheet_volumes import (
    CadSheetVolumeGapRead,
    CadSheetVolumeRowRead,
    CadSheetVolumeSheetRead,
    CadSheetVolumesRead,
    SheetVolumeKind,
)
from app.contracts.cad_slab_preview import CadSheetBuildingRead, CadSheetFloorRead
from app.errors import ErrorCode
from app.services import cad_monolith_regions, cad_slab_preview

_PARTS = TypeAdapter(list[cad_slab_preview.Part])
_PLATES = frozenset({"slab", "foundation"})
_UPRIGHTS = frozenset({"vertical", "wall", "column", "pillar", "core_candidate"})
_PARTS_OF_PLATE: dict[str, SheetVolumeKind] = {
    "zone": "zone",
    "unresolved_zone": "zone",
    "beam": "beam",
    "capital": "capital",
}
# Площадь повтора движок округляет до 0,001 м²: остаток меньше — тот же повтор.
_ROUNDING_M2 = 0.001
# Как в сведениях движка о высотах: отметки одного уровня сходятся до 50 мм, а ближе полуметра
# другого перекрытия не бывает.
_SAME_MM = 50
_STOREY_MM = 500
_PLATE_TITLE = re.compile(r"\bпл[иа]т", re.IGNORECASE)
_ZONE_NUMBER = re.compile(r"^(?:\d+-)?(u?z)(\d+)$")

_BASIS = {
    "region": "подпись и контуры участков",
    "label": "подпись внутри плиты",
    "same_fill": "толщина принята по соседней заливке того же пути",
}
_NOTES = {
    "count_differs": "Число отметок у подписи толщины не равно числу этажей в заголовке",
    "title_differs": "Отметка плиты расходится с заголовком листа",
    "title_levels_left": "В заголовке несколько отметок, посчитана одна плита: сверьте остальные",
    "stamp": "Своего заголовка у плана нет: этаж и отметка взяты из штампа листа",
    "part_unknown": "Корпус листа не назван: высоты и повторы сверены с листами разных корпусов",
    "parts_shared": "Лист общий для корпусов: высоты и повторы сверены с листами каждого",
}
_REASONS = {
    # Отметки и число плит вида.
    "ambiguous_title": "К виду относится несколько заголовков: этаж и отметки не определены",
    "no_title": "Не прочитан заголовок вида: этаж и отметки не определены",
    "stamp_disputed": "Своего заголовка у плана нет, а штамп листа спорит с подписями плит "
    "или таблицей этажей",
    "pack_levels_unread": "Не прочитаны отметки всех плит пачки этажей",
    "ambiguous_levels": "Отметка плиты прочитана двояко",
    "no_level": "Отметка плиты не найдена",
    # Толщина.
    "no_evidence": "Толщина плиты не прочитана с чертежа",
    "labels_conflict": "Внутри контура разные подписи без границ между ними",
    "no_label": "Внутри контура нет подписи толщины",
    "zone_labels": "Подписаны только залитые участки: толщина самой плиты не названа",
    "open_edge": "Граница участка не замкнута",
    "no_region": "У подписи нет своего участка на чертеже",
    "covered_opening": "Проём на плите начерчен, но не вырезан: площадь плиты не определена",
    # Балки.
    "no_own_label": "У балки нет своей подписи сечения",
    "composite_section": "Составное сечение балки",
    "open_end": "Конец балки без опоры",
    "outside_slab": "Балка за краем плиты",
    "no_slab": "Под балкой нет построенной плиты",
    "slab_thickness_unknown": "Толщина плиты над балкой не определена",
    "slab_top_unknown": "Отметка плиты над балкой не определена",
    "not_below_slab": "Балка не выступает ниже плиты",
    "no_height": "Высота балки не прочитана",
    # Высота вертикалей.
    "above_thickness_unknown": "Не определена толщина плиты над стеной или колонной",
    "above_plate_missing": "Плита следующего уровня не построена",
    "own_plate_missing": "Плита листа не построена: высота этажей пачки не определена",
    "no_plate_above": "Над стеной или колонной нет плиты на листах тома",
    "missing_floor": "Между листами пропущен этаж",
    "sheet_without_masks": "Между листами есть схема без контуров: её плита могла быть ближе",
    "sheet_unscaled": "Между листами есть вид с неоднозначным масштабом: "
    "его плита могла быть ближе",
    "tilt_unproved": "Угол наклона осей не подтверждён: место вида в сетке тома не определено",
    "sheet_unseated": "Осей вида не хватает, чтобы поставить его в сетку тома",
    "upright_not_drawn": "На плане этажа между низом и верхом вертикали её нет: "
    "она могла кончиться под ним",
    "sheet_unread": "Между листами есть непрочитанный лист: его плита могла быть ближе",
}
# Рамка капители найдена, но движок её не принял.
_FRAMES = {
    "capital_dimension_mismatch": "размер не сошёлся с рамкой",
    "capital_no_dimension": "нет размера",
    "capital_double_frame": "двойная рамка",
    "capital_label_conflict": "разные подписи у одной рамки",
    "capital_no_units": "в подписи нет единиц",
    "capital_outside_slab": "рамка вне плиты",
    "capital_slab_thickness_unknown": "толщина плиты не прочитана",
    "capital_not_thicker": "капитель не толще плиты",
    "capital_frame_overlap": "рамки пересекаются",
}
_SHEET_STATUS = {
    "error": "Ошибка разбора листа",
    "no_plan": "Не удалось выделить план по осям",
    "scale_unconfirmed": "Масштаб листа не подтверждён",
}
_NO_MASKS = "На плане не построено ни одного контура"
_OLD_ENGINE = "Контуры построены без сведений об отметках и толщинах: постройте контуры тома заново"
_FAILED = "Сведения листа для счёта не прочитаны: повторный разбор той же версией не поможет"
# Не выполнен сам шаг: код ставит обработчик задания, а не движок у отдельного листа.
_STEP_FAILED = (
    "Отметки и толщины не прочитаны: шаг разбора прервался. Постройте контуры тома заново"
)
_STEP_CODES = frozenset(code.value for code in ErrorCode)
_UNSCALED = "Масштаб вида неоднозначен"
_UNKNOWN = "Об этом элементе нет сведений в расчёте"


@dataclass(frozen=True)
class _Storeys:
    """Несколько плит вида: площадь каждой, сколько из неё вычтено и на каком листе посчитано."""

    plates: int
    area_m2: float
    repeated_m2: float = 0.0
    repeated_sheet: str = ""


@dataclass
class _Sheet:
    """Один вид листа: строки, пропуски и то, что нужно каждому из расчётов."""

    page: int
    name: str
    view: MonolithPlanView
    scale: float
    draft: tuple[str, str]
    rows: list[CadSheetVolumeRowRead] = field(default_factory=list)
    gaps: list[CadSheetVolumeGapRead] = field(default_factory=list)

    @property
    def plates(self) -> int:
        return len(self.view.tops_mm)

    @property
    def drawn_plates(self) -> int:
        """Для справки: без отметок у вида одного этажа плита всё равно одна, у пачки — нет."""
        single = len(self.view.floors) < 2 and self.view.reason != "pack_levels_unread"
        return self.plates or int(single)

    def area(self, element: MonolithElementFile) -> float:
        parts = _PARTS.validate_python(element.polygons_pt)
        rings = [
            [cad_slab_preview._area(p[0]), *(-cad_slab_preview._area(h) for h in p[1:])]
            for p in parts
        ]
        if not rings or min(map(math.fsum, rings)) <= 0:
            raise ValueError("Проверьте границы контура")
        return math.fsum(v for part in rings for v in part) * self.scale**2 / 1e6

    def row(
        self,
        kind: SheetVolumeKind,
        elements: list[str],
        volume_m3: float,
        basis: str,
        *,
        area_m2: float | None = None,
        size_mm: int | None = None,
        base_mm: int | None = None,
        label_pt: list[float] | None = None,
        above: str | None = None,
        plates: int | None = None,
        repeated_m2: float | None = None,
        repeated_sheet: str | None = None,
    ) -> None:
        self.rows.append(
            CadSheetVolumeRowRead(
                generator_version=self.draft[0],
                masks_sha256=self.draft[1],
                page=self.page,
                view=self.name,
                kind=kind,
                elements=elements,
                area_m2=area_m2,
                size_mm=size_mm,
                base_mm=base_mm,
                plates=self.plates if plates is None else plates,
                volume_m3=volume_m3,
                basis=basis,
                label_pt=label_pt,
                above=above,
                repeated_m2=repeated_m2 or None,
                repeated_sheet=repeated_sheet or None,
            )
        )

    def repeats(self, key: str) -> list[MonolithPlanRepeat]:
        return self.view.repeats.get(key, [])

    def storeys(self, key: str, area: float) -> list[_Storeys]:
        """Плиты вида с одинаковым вычетом повтора. Повторённых целиком в списке нет."""
        repeats = self.repeats(key)
        taken: dict[tuple[float, str], int] = defaultdict(int)
        for repeat in repeats:
            taken[min(repeat.area_m2, area), repeat.sheet] += 1
        whole = max(self.plates, 1) - len(repeats)
        rows = [_Storeys(whole, area)] if whole > 0 else []
        rows += [_Storeys(n, area - m2, m2, sheet) for (m2, sheet), n in taken.items()]
        return [row for row in rows if row.area_m2 > _ROUNDING_M2]


def _why(code: str | None) -> str:
    return _REASONS.get(code or "", _UNKNOWN)


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _confirmed(scale: MonolithScaleMeta | None) -> float | None:
    ok = scale is not None and scale.confirmed and scale.mm_per_pt
    return scale.mm_per_pt if ok and scale and 0 < (scale.mm_per_pt or 0) <= 100000 else None


def _scale(page: MonolithPageFile, roi: int | None) -> float | None:
    if roi is None:
        return _confirmed(page.scale)
    # У листа с несколькими линейными планами ключ масштаба — «вид.корпус».
    named = [
        s for key, s in page.diagnostics.view_scales.items() if key.partition(".")[0] == str(roi)
    ]
    return _confirmed(named[0]) if len(named) == 1 else None


def _repeated(sheet: _Sheet, key: str, area: float) -> dict[str, float]:
    """Площадь элемента, посчитанная на других листах, — по листам."""
    found: dict[str, float] = defaultdict(float)
    for repeat in sheet.repeats(key):
        found[repeat.sheet] += min(repeat.area_m2, area)
    return found


def _host(sheet: _Sheet, el: MonolithElementFile) -> str | None:
    """Плита, в которой лежит участок; None — не определена."""
    number = _ZONE_NUMBER.match(el.id)
    hosts = [key for key, p in sheet.view.plates.items() if number and int(number[2]) in p.zones]
    return hosts[0] if len(hosts) == 1 else None


def _alone(sheet: _Sheet, el: MonolithElementFile) -> str | None:
    """Плита, чью толщину назвали только участки: этот идёт своей строкой, если вид доказан."""
    key = _host(sheet, el)
    host = sheet.view.plates.get(key or "")
    ok = (
        el.element_class == "zone"
        and host is not None
        and host.mm is None
        and host.reason == "zone_labels"
        and not sheet.view.reason
        and sheet.plates > 0
        and (_number(el.details.get("mm")) or 0) > 0
    )
    return key if ok else None


def _on_storey(sheet: _Sheet, top: float | None) -> bool:
    """Стоит ли участок на этаже вида: у пачки — вровень с ним, у одного этажа бывает и уступ."""
    tops = sheet.view.tops_mm
    near = min((abs(top - z) for z in tops), default=math.inf) if top is not None else math.inf
    return near <= _SAME_MM or (len(tops) == 1 and near < _STOREY_MM)


def _slabs(
    sheet: _Sheet, elements: list[MonolithElementFile], parts: list[MonolithElementFile]
) -> None:
    alone: dict[str, list[list[_Storeys]]] = defaultdict(list)
    for zone in parts:
        if (key := _alone(sheet, zone)) and (own := sheet.storeys(zone.id, sheet.area(zone))):
            alone[key].append(own)
    for el in elements:
        plate = sheet.view.plates.get(el.id) or MonolithPlanPlate()
        area = sheet.area(el)
        for name, repeated in _repeated(sheet, el.id, area).items():
            sheet.gaps.append(
                CadSheetVolumeGapRead(
                    page=sheet.page,
                    view=sheet.name,
                    kind="slab",
                    elements=[el.id],
                    reason=f"Повтор: эта часть плиты показана на листе {name}",
                    area_m2=repeated,
                )
            )
        left = sheet.storeys(el.id, area)
        if not left:
            continue
        if plate.mm is None or not sheet.plates:
            reason = _why(plate.reason) if plate.mm is None else _why(sheet.view.reason)
            guess = plate.mm or plate.candidate_mm
            # У участков со своей толщиной своя строка: в остатке плиты их нет ни так, ни справкой.
            zones = alone[el.id]
            net = max(s.area_m2 for s in left) - math.fsum(
                max(s.area_m2 for s in own) for own in zones
            )
            whole = math.fsum(s.area_m2 * s.plates for s in left) - math.fsum(
                s.area_m2 * s.plates for own in zones for s in own
            )
            if zones and net <= _ROUNDING_M2:
                continue
            sheet.gaps.append(
                CadSheetVolumeGapRead(
                    page=sheet.page,
                    view=sheet.name,
                    kind="slab",
                    elements=[el.id],
                    reason=reason,
                    area_m2=net,
                    candidate_mm=guess,
                    candidate_m3=whole * guess / 1000 if guess and sheet.drawn_plates else None,
                )
            )
            continue
        for storeys in left:
            sheet.row(
                "slab",
                [el.id],
                storeys.area_m2 * plate.mm / 1000 * storeys.plates,
                _BASIS.get(plate.source or "", "данные расчёта"),
                area_m2=storeys.area_m2,
                size_mm=plate.mm,
                label_pt=plate.label_pt,
                plates=storeys.plates,
                repeated_m2=storeys.repeated_m2,
                repeated_sheet=storeys.repeated_sheet,
            )


def _zone(sheet: _Sheet, el: MonolithElementFile, left: list[_Storeys]) -> str | None:
    """Участок другой толщины: в объём идёт разница с плитой, в которой он лежит.

    Подписаны только участки — разницу брать не с чем: участок идёт всей своей толщиной, если его
    отметка стоит на этаже вида.
    """
    key = _host(sheet, el)
    if key is None:
        return "Не определено, к какой плите относится участок"
    host = sheet.view.plates[key]
    size = _number(el.details.get("mm"))
    alone = _alone(sheet, el)
    if host.mm is None and not alone:
        # Участок свою толщину знает: спорно место или отметка вида.
        spoken = host.reason == "zone_labels" and sheet.view.reason
        return _why(spoken or host.reason)
    if size is None or size <= 0:
        return _UNKNOWN
    top = _number(el.details.get("top_mm"))
    if alone and not _on_storey(sheet, top):
        if top is None:
            return "Отметка участка не названа, а толщина его плиты неизвестна"
        return "Отметка участка не совпала с этажом вида, а толщина его плиты неизвестна"
    for storeys in left:
        sheet.row(
            "zone",
            [el.id],
            storeys.area_m2 * (size - (host.mm or 0)) / 1000 * storeys.plates,
            "подпись участка, толщина самой плиты не названа" if alone else "подпись участка",
            area_m2=storeys.area_m2,
            size_mm=int(size),
            base_mm=host.mm,
            label_pt=_box(el.details.get("label_pt")),
            plates=storeys.plates,
            repeated_m2=storeys.repeated_m2,
            repeated_sheet=storeys.repeated_sheet,
        )
    return None


def _box(value: object) -> list[float] | None:
    if not isinstance(value, list):
        return None
    numbers = [n for v in value if (n := _number(v)) is not None]
    return numbers if len(numbers) == len(value) == 4 else None


def _part_volume(el: MonolithElementFile) -> float | None:
    """Объём ниже плиты, посчитанный движком на одной плите вида."""
    if el.element_class == "beam":
        return _number(el.details.get("volume_below_slab_m3"))
    evidence = el.details.get("evidence")
    return _number(evidence.get("extra_m3")) if isinstance(evidence, dict) else None


def _part_reason(sheet: _Sheet, el: MonolithElementFile) -> str:
    code = el.details.get("reason")
    if sheet.view.reason:
        return _why(sheet.view.reason)
    if code == "labels_conflict" and el.element_class == "beam":
        return "Подписи сечения балки противоречат друг другу"
    if el.element_class == "capital":
        return "Объём капители ниже плиты не определён"
    if el.element_class == "unresolved_zone":
        return f"{_why(str(code))}: участок учтён по толщине своей плиты"
    return _why(str(code))


def _undrawn(sheet: _Sheet, elements: list[MonolithElementFile]) -> None:
    """Участки, которые движок прочитал, но масками не выдал."""
    drawn = {(m[1], int(m[2])) for e in elements if (m := _ZONE_NUMBER.match(e.id))}
    for key, plate in sheet.view.plates.items():
        read = [("z", n) for n in plate.zones] + [("uz", n) for n in plate.unresolved]
        if lost := len(set(read) - drawn):
            sheet.gaps.append(
                CadSheetVolumeGapRead(
                    page=sheet.page,
                    view=sheet.name,
                    kind="zone",
                    elements=[key],
                    reason=f"Участки другой толщины без контуров, {lost} шт.: "
                    "учтены по толщине своей плиты",
                )
            )


def _plate_parts(sheet: _Sheet, elements: list[MonolithElementFile]) -> None:
    """Участки, балки и капители: добавка к плите на каждый этаж пачки."""
    _undrawn(sheet, elements)
    # Объём на одной плите, число плит с учётом повторов и вычтенная площадь.
    done: dict[tuple[SheetVolumeKind, str], list[tuple[str, float, float]]] = defaultdict(list)
    lost: dict[tuple[SheetVolumeKind, str], list[tuple[str, float, float | None]]] = defaultdict(
        list
    )
    for el in elements:
        kind = _PARTS_OF_PLATE[el.element_class]
        area = sheet.area(el)
        repeated = _repeated(sheet, el.id, area)
        for name, m2 in repeated.items():
            lost[kind, f"Повтор: показано на листе {name}"].append((el.id, m2, None))
        left = sheet.storeys(el.id, area)
        if not left:
            continue
        net = max(s.area_m2 for s in left)
        # Балка и капитель повторены долей своей площади: сечение по длине одно.
        plates = math.fsum(s.plates * s.area_m2 for s in left) / area
        guess = _number(el.details.get("volume_candidate_m3"))
        if not sheet.plates:
            lost[kind, _why(sheet.view.reason)].append((el.id, net, None))
        elif el.element_class == "zone":
            if reason := _zone(sheet, el, left):
                size = _number(el.details.get("mm")) if _alone(sheet, el) else None
                known = size and math.fsum(s.area_m2 * s.plates for s in left) * size / 1000
                lost[kind, reason].append((el.id, net, known))
        elif el.element_class != "unresolved_zone" and (volume := _part_volume(el)) is not None:
            m2 = math.fsum(repeated.values())
            if sheet.view.reason:
                # Место или отметка вида не доказаны: балка и капитель — справка, как и плита.
                lost[kind, _part_reason(sheet, el)].append((el.id, net, volume * plates))
            else:
                done[kind, ", ".join(repeated)].append((el.id, volume * plates, m2))
        else:
            known = None if guess is None else guess * plates
            lost[kind, _part_reason(sheet, el)].append((el.id, net, known))
    for (kind, name), items in done.items():
        sheet.row(
            kind,
            [key for key, _, _ in items],
            math.fsum(v for _, v, _ in items),
            "сечение и длина балки ниже плиты" if kind == "beam" else "капитель ниже плиты",
            repeated_m2=math.fsum(m2 for _, _, m2 in items),
            repeated_sheet=name,
        )
    for (kind, reason), rows in lost.items():
        guesses = [v for _, _, v in rows if v is not None]
        sheet.gaps.append(
            CadSheetVolumeGapRead(
                page=sheet.page,
                view=sheet.name,
                kind=kind,
                elements=[key for key, _, _ in rows],
                reason=reason,
                area_m2=math.fsum(a for _, a, _ in rows),
                candidate_m3=math.fsum(guesses) if guesses else None,
            )
        )


def _uprights(sheet: _Sheet, elements: list[MonolithElementFile]) -> None:
    done: dict[tuple[int, str, str, str], list[tuple[str, float, float]]] = defaultdict(list)
    lost: dict[tuple[str, bool], list[tuple[str, float, int]]] = defaultdict(list)
    for el in elements:
        area = sheet.area(el)
        repeated = _repeated(sheet, el.id, area)
        for name, m2 in repeated.items():
            lost[f"Повтор: показано на листе {name}", False].append((el.id, m2, 0))
        # Доли и высоты движок дал уже без повторённых этажей и частей.
        parts = sheet.view.uprights.get(el.id) or []
        if repeated and not parts:
            continue
        if el.outside_grid:
            reason = "Стена или колонна вне сетки осей: корпус и этаж не назначены"
            lost[reason, False].append((el.id, area, 0))
            continue
        taken = math.fsum(repeated.values())
        for part in parts or [MonolithPlanUpright()]:
            own = area * part.share
            if part.height_mm is None:
                reason = _why(part.reason) + (f" (лист {part.above})" if part.above else "")
                guess = part.candidate_mm or 0
                lost[reason, guess > 0].append((el.id, own, guess))
                continue
            basis = "до начала той же стены или колонны выше" if part.continues else "до низа плиты"
            if part.above_unconfirmed:
                basis += ", край которой не подтверждён"
            if part.above_same_fill:
                basis += ", толщина плиты принята по соседней заливке того же пути"
            place = part.height_mm, part.above or "", basis, ", ".join(repeated)
            done[place].append((el.id, own, taken))
            taken = 0.0
    for (height, above, basis, name), items in sorted(done.items()):
        area = math.fsum(a for _, a, _ in items)
        sheet.row(
            "upright",
            [key for key, _, _ in items],
            area * height / 1000,
            basis,
            area_m2=area,
            size_mm=height,
            above=above or None,
            repeated_m2=math.fsum(m2 for _, _, m2 in items),
            repeated_sheet=name,
        )
    for (reason, known), rows in lost.items():
        heights = {h for _, _, h in rows}
        sheet.gaps.append(
            CadSheetVolumeGapRead(
                page=sheet.page,
                view=sheet.name,
                kind="upright",
                elements=[key for key, _, _ in rows],
                reason=reason,
                area_m2=math.fsum(a for _, a, _ in rows),
                candidate_mm=heights.pop() if known and len(heights) == 1 else None,
                candidate_m3=math.fsum(a * h for _, a, h in rows) / 1000 if known else None,
            )
        )


def _aside(sheet: _Sheet, elements: list[MonolithElementFile], *, plate_expected: bool) -> None:
    """Чего в объёме вида нет совсем: спорные контуры, лестницы, непостроенная плита."""
    disputed = [e.id for e in elements if e.details.get("reason") == "slab_unconfirmed"]
    covered = [e.id for e in elements if e.details.get("reason") == "covered_opening"]
    others = [
        e.id
        for e in elements
        if e.element_class in ("review", "perimeter_review") and e.id not in disputed + covered
    ]
    stairs = [e for e in elements if e.element_class == "stairs"]
    built = any(e.element_class in _PLATES for e in elements)
    lines: list[tuple[SheetVolumeKind | str, list[str], str]] = []
    if disputed:
        lines.append(("slab", disputed, "Край плиты не подтверждён: в объём не вошла"))
    elif plate_expected and not built:
        lines.append(("slab", [], "Плита на листе не построена"))
    if stairs:
        lines.append(("stairs", [e.id for e in stairs], "Объём лестниц пока не считается"))
    if covered:
        # Проём лежит внутри контура плиты: посчитана плита — посчитана и его площадь.
        counted = any(row.kind == "slab" for row in sheet.rows)
        inside = "лишняя площадь вошла в объём плиты" if counted else "плита в объём не вошла"
        lines.append(("review", covered, f"Проём начерчен, но не вырезан: {inside}"))
    if others:
        lines.append(("review", others, "решает человек, в объём не вошли"))
    frames: dict[str, list[MonolithElementFile]] = defaultdict(list)
    for el in elements:
        if el.element_class == "frame":
            why = _FRAMES.get(str(el.details.get("reason")))
            frames["Капитель не подтверждена" + (f": {why}" if why else "")].append(el)
    sheet.gaps += [
        CadSheetVolumeGapRead(
            page=sheet.page,
            view=sheet.name,
            kind="capital",
            elements=[e.id for e in found],
            reason=reason,
            area_m2=math.fsum(sheet.area(e) for e in found),
        )
        for reason, found in frames.items()
    ]
    sheet.gaps += [
        CadSheetVolumeGapRead.model_validate(
            {
                "page": sheet.page,
                "view": sheet.name,
                "kind": kind,
                "elements": ids,
                "reason": reason,
            }
        )
        for kind, ids, reason in lines
    ]


def _view_of(element: MonolithElementFile) -> str:
    return str(element.details.get("view", "")).rpartition(".")[2]


def _model_beams(
    sheet: _Sheet, parts: list[MonolithElementFile], floors: list[CadSheetFloorRead]
) -> None:
    """Объём каждого тела учитывается ровно раз, даже у балки с выступом."""
    seen: dict[str, set[int]] = defaultdict(set)
    for floor in floors:
        if floor.view != sheet.name or not floor.beams:
            continue
        for slab in floor.slabs:
            if not (delta := slab.beam_deduction_m3):
                continue
            key = slab.shape.removeprefix(f"{sheet.name}:").removesuffix(f":net:{floor.top_mm}")
            row = next(
                (
                    r
                    for r in sheet.rows
                    if r.kind == "slab" and r.elements == [key] and not r.repeated_m2
                ),
                None,
            )
            if row is None or row.volume_m3 <= delta or row.area_m2 is None:
                raise ValueError("Нет соответствующей плиты для вычета")
            row.volume_m3 -= delta
            row.area_m2 -= delta * 1000 / slab.thickness_mm / row.plates
            if "без балок" not in row.basis:
                row.basis += ", без балок"
        for b in floor.beams:
            seen[b.id].add(floor.top_mm)
            sheet.row(
                "beam",
                [b.id],
                b.volume_m3,
                f"{b.width_mm}×{b.height_mm} мм, отметки {b.bottom_mm}…{b.top_mm} мм, {b.source}",
                plates=1,
            )
    for e in parts:
        if e.element_class != "beam":
            continue
        missing = set(sheet.view.tops_mm) - seen[e.id]
        if not sheet.view.tops_mm or missing:
            reason = "Не подтверждены сечение, отметки или положение балки"
            if missing:
                reason += ", уровни в мм — " + ", ".join(str(z) for z in sorted(missing))
            sheet.gaps.append(
                CadSheetVolumeGapRead(
                    page=sheet.page, view=sheet.name, kind="beam", elements=[e.id], reason=reason
                )
            )


def _count(
    page: MonolithPageFile,
    view: MonolithPlanView,
    draft: tuple[str, str],
    model: CadSheetBuildingRead | None = None,
) -> _Sheet | CadSheetVolumeGapRead:
    name = str(page.page) if view.roi is None else f"{page.page}.{view.roi}"
    own = [e for e in page.elements if view.roi is None or _view_of(e) == str(view.roi)]
    scale = _scale(page, view.roi)
    if scale is None:
        return _hold(page.page, name, "Масштаб вида не подтверждён", [e.id for e in own])
    sheet = _Sheet(page.page, name, view, scale, draft)
    try:
        parts = [e for e in own if e.element_class in _PARTS_OF_PLATE]
        _slabs(sheet, [e for e in own if e.element_class in _PLATES], parts)
        if model is not None:
            _plate_parts(sheet, [e for e in parts if e.element_class != "beam"])
            _model_beams(sheet, parts, model.floors)
        else:
            _plate_parts(sheet, parts)
        _uprights(sheet, [e for e in own if e.element_class in _UPRIGHTS])
        title = view.title or ""
        # Совмещённый лист и заголовок с плитой её обещают: без маски это пропуск.
        plate_named = page.sheet.kind == "combined" or _PLATE_TITLE.search(title) is not None
        upright_only = page.sheet.kind == "vertical" or "вертикальных" in title.lower()
        _aside(sheet, own, plate_expected=plate_named or not upright_only)
    except ValueError:
        # Одна испорченная маска — не повод выдать неполный вид за посчитанный.
        return _hold(page.page, name, "Проверьте границы контуров вида", [e.id for e in own])
    return sheet


def _hold(
    page: int, view: str, reason: str, elements: list[str] | None = None
) -> CadSheetVolumeGapRead:
    return CadSheetVolumeGapRead(
        page=page, view=view, kind="sheet", elements=elements or [], reason=reason
    )


def _by_kind(rows: Iterable[CadSheetVolumeRowRead]) -> dict[SheetVolumeKind, float]:
    found: dict[SheetVolumeKind, list[float]] = defaultdict(list)
    for row in rows:
        found[row.kind].append(row.volume_m3)
    return {kind: math.fsum(values) for kind, values in found.items()}


def calculate(
    data: MonolithPagesFile,
    masks_sha256: str,
    masked: set[int],
    planned: Collection[int] = (),
    *,
    model: CadSheetBuildingRead | None = None,
) -> CadSheetVolumesRead:
    """Объёмы видов тома. `masked` — листы с масками, `planned` — с планом по распознаванию."""
    if model is not None and (
        model.masks_sha256 != masks_sha256 or model.generator_version != data.generator_version
    ):
        raise ValueError("Модель другой публикации")
    draft = (data.generator_version, masks_sha256)
    sheets: list[_Sheet] = []
    gaps: list[CadSheetVolumeGapRead] = []
    other: list[int] = []
    unmasked: list[int] = []
    for page in sorted(data.pages, key=lambda p: p.page):
        name = str(page.page)
        plan = page.diagnostics.plan_views
        gaps += [
            _hold(page.page, name, f"Схема без контуров: {title}")
            for title in (plan.without_masks if plan else [])
        ]
        gaps += [
            _hold(page.page, f"{page.page}.{roi}", f"Вид не построен: {_skipped(why)}")
            for roi, why in page.diagnostics.view_skipped.items()
        ]
        if not page.elements:
            named = bool(page.diagnostics.view_skipped or (plan and plan.without_masks))
            reason = _why_empty(page, page.page in planned)
            if reason and not (named and reason == _NO_MASKS):
                gaps.append(_hold(page.page, name, reason))
            (unmasked if reason or named else other).append(page.page)
        elif page.page not in masked:
            gaps.append(
                _hold(page.page, name, "Контуры листа не сохранены: постройте контуры тома заново")
            )
            unmasked.append(page.page)
        elif plan is None or plan.failed:
            gaps.append(_hold(page.page, name, _OLD_ENGINE if plan is None else _unread(plan)))
        else:
            for view in plan.views:
                counted = _count(page, view, draft, model)
                if isinstance(counted, _Sheet):
                    sheets.append(counted)
                else:
                    gaps.append(counted)
            for roi, title in plan.unscaled.items():
                reason = f"{_UNSCALED}: {title}" if title else _UNSCALED
                own = [
                    e.id
                    for e in page.elements
                    if e.element_class != "review" and _view_of(e) == roi
                ]
                gaps.append(_hold(page.page, f"{page.page}.{roi}", reason, own))
            rois = {str(v.roi) for v in plan.views} | plan.unscaled.keys()
            lost = [
                e.id
                for e in page.elements
                if e.element_class != "review" and "None" not in rois and _view_of(e) not in rois
            ]
            if lost:
                gaps.append(_hold(page.page, name, _UNKNOWN, lost))
    rows = [row for sheet in sheets for row in sheet.rows]
    read = [
        CadSheetVolumeSheetRead(
            page=s.page,
            view=s.name,
            title=s.view.title,
            floors=s.view.floors,
            tops_mm=s.view.tops_mm,
            note="; ".join(
                _NOTES[n]
                for n in (s.view.title_source, s.view.note, s.view.part_note)
                if n in _NOTES
            )
            or None,
            volumes_m3=_by_kind(s.rows),
            total_m3=math.fsum(r.volume_m3 for r in s.rows) if s.rows else None,
            gaps=len(s.gaps),
        )
        for s in sheets
    ]
    gaps += [gap for sheet in sheets for gap in sheet.gaps]
    drawn = [p for p in data.pages if p.elements and p.page in masked]
    old = [p for p in drawn if p.diagnostics.plan_views is None]
    unread = [p for p in drawn if (plan := p.diagnostics.plan_views) and plan.failed]
    hold = None
    if drawn and len(old) + len(unread) == len(drawn):
        hold = _OLD_ENGINE if old else _unread(unread[0].diagnostics.plan_views)
    return CadSheetVolumesRead(
        generator_version=data.generator_version,
        masks_sha256=masks_sha256,
        hold=hold,
        sheets=read,
        rows=rows,
        not_counted=sorted(gaps, key=lambda g: (g.page, g.view)),
        unmasked_pages=unmasked,
        other_pages=other,
        volumes_m3=_by_kind(rows),
        total_m3=math.fsum(r.volume_m3 for r in rows) if rows else None,
    )


def _unread(plan: MonolithPlanViews | None) -> str:
    """Почему нет сведений для счёта: прервался весь шаг или движок не прочитал лист."""
    return _STEP_FAILED if plan and plan.failed in _STEP_CODES else _FAILED


def _why_empty(page: MonolithPageFile, planned: bool) -> str | None:
    """Почему на листе, отобранном как план, нет масок; `None` — признаков плана нет.

    Отказ прохода по видам признаком не служит: движок пишет его и на листах без плана.
    """
    if reason := _SHEET_STATUS.get(page.status):
        return reason
    diag = page.diagnostics
    if not (page.status == "no_elements" or page.sheet.kind or diag.region_candidates or planned):
        return None
    code = (diag.view_fallback or "").partition(":")[0]
    known = None if code == "no_view_masks" else cad_monolith_regions._VIEW_REASONS.get(code)
    causes = [None if page.sheet.kind else "тип плана не определён", known]
    found = ", ".join(cause for cause in causes if cause)
    return f"{_NO_MASKS}: {found}" if found else _NO_MASKS


def _skipped(why: str) -> str:
    known = cad_monolith_regions._VIEW_REASONS
    found = [known[k] for k in why.replace(":", ",").split(",") if k in known]
    return ", ".join(found) or "вид не прочитан"
