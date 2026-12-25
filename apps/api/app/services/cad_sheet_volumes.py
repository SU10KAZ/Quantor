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
    MonolithScaleMeta,
)
from app.contracts.cad_sheet_volumes import (
    CadSheetVolumeGapRead,
    CadSheetVolumeRowRead,
    CadSheetVolumeSheetRead,
    CadSheetVolumesRead,
    SheetVolumeKind,
)
from app.services import cad_monolith_regions, cad_slab_preview

_PARTS = TypeAdapter(list[cad_slab_preview.Part])
_PLATES = frozenset({"slab", "foundation"})
_UPRIGHTS = frozenset({"vertical", "wall", "column", "pillar"})
_PARTS_OF_PLATE: dict[str, SheetVolumeKind] = {
    "zone": "zone",
    "unresolved_zone": "zone",
    "beam": "beam",
    "capital": "capital",
}
# Площадь повтора движок округляет до 0,001 м²: остаток меньше — тот же повтор.
_ROUNDING_M2 = 0.001
_ZONE_NUMBER = re.compile(r"^(?:\d+-)?(u?z)(\d+)$")

_BASIS = {"region": "подпись и контуры участков", "label": "подпись внутри плиты"}
_NOTES = {
    "count_differs": "Число отметок у подписи толщины не равно числу этажей в заголовке",
    "title_differs": "Отметка плиты расходится с заголовком листа",
    "title_levels_left": "В заголовке несколько отметок, посчитана одна плита: сверьте остальные",
    "part_unknown": "Корпус листа не назван: высоты и повторы сверены с листами разных корпусов",
    "parts_shared": "Лист общий для корпусов: высоты и повторы сверены с листами каждого",
}
_REASONS = {
    # Отметки и число плит вида.
    "ambiguous_title": "К виду относится несколько заголовков: этаж и отметки не определены",
    "no_title": "Не прочитан заголовок вида: этаж и отметки не определены",
    "pack_levels_unread": "Не прочитаны отметки всех плит пачки этажей",
    "ambiguous_levels": "Отметка плиты прочитана двояко",
    "no_level": "Отметка плиты не найдена",
    # Толщина.
    "no_evidence": "Движок не записал толщину плиты",
    "labels_conflict": "Внутри контура разные подписи без границ между ними",
    "no_label": "Внутри контура нет подписи толщины",
    "open_edge": "Граница участка не замкнута",
    "no_region": "У подписи нет своего участка на чертеже",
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
    "above_thickness_unknown": "Не определена толщина плиты над вертикалью",
    "above_plate_missing": "Плита следующего уровня не построена",
    "own_plate_missing": "Плита листа не построена: высота этажей пачки не определена",
    "no_plate_above": "Над вертикалью нет плиты на листах тома",
    "missing_floor": "Между листами пропущен этаж",
    "sheet_without_masks": "Между листами есть схема без масок: её плита могла быть ближе",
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
_NO_MASKS = "На плане не построено ни одной маски"
_OLD_ENGINE = "Маски построены без сведений об отметках и толщинах: запустите разбор тома заново"
_FAILED = "Сведения листа для счёта не прочитаны: повторный разбор той же версией не поможет"
_UNKNOWN = "Нет сведений движка об этом элементе"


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
            raise ValueError("Проверьте кольца маски")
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


def _slabs(sheet: _Sheet, elements: list[MonolithElementFile]) -> None:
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
            whole = math.fsum(s.area_m2 * s.plates for s in left)
            sheet.gaps.append(
                CadSheetVolumeGapRead(
                    page=sheet.page,
                    view=sheet.name,
                    kind="slab",
                    elements=[el.id],
                    reason=reason,
                    area_m2=max(s.area_m2 for s in left),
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
                _BASIS.get(plate.source or "", "сведения движка"),
                area_m2=storeys.area_m2,
                size_mm=plate.mm,
                label_pt=plate.label_pt,
                plates=storeys.plates,
                repeated_m2=storeys.repeated_m2,
                repeated_sheet=storeys.repeated_sheet,
            )


def _zone(sheet: _Sheet, el: MonolithElementFile, left: list[_Storeys]) -> str | None:
    """Участок другой толщины: в объём идёт разница с плитой, в которой он лежит."""
    number = _ZONE_NUMBER.match(el.id)
    hosts = [key for key, p in sheet.view.plates.items() if number and int(number[2]) in p.zones]
    if len(hosts) != 1:
        return "Не определено, к какой плите относится участок"
    host = sheet.view.plates[hosts[0]]
    size = _number(el.details.get("mm"))
    if host.mm is None:
        return _why(host.reason)
    if size is None or size <= 0:
        return _UNKNOWN
    for storeys in left:
        sheet.row(
            "zone",
            [el.id],
            storeys.area_m2 * (size - host.mm) / 1000 * storeys.plates,
            "подпись участка",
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
    if code == "labels_conflict" and el.element_class == "beam":
        return "Подписи сечения балки противоречат друг другу"
    if el.element_class == "capital":
        return "Движок не определил объём капители ниже плиты"
    if el.element_class == "unresolved_zone":
        return f"{_why(str(code))}: участок учтён по толщине своей плиты"
    if isinstance(code, str) or not sheet.view.reason:
        return _why(str(code))
    return _why(sheet.view.reason)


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
                    reason=f"Участки другой толщины без масок, {lost} шт.: "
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
                lost[kind, reason].append((el.id, net, None))
        elif el.element_class != "unresolved_zone" and (volume := _part_volume(el)) is not None:
            m2 = math.fsum(repeated.values())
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
            reason = "Вертикаль вне сетки осей: корпус и этаж не назначены"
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
            basis = "до начала той же вертикали выше" if part.continues else "до низа плиты"
            if part.above_unconfirmed:
                basis += ", край которой не подтверждён"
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
    others = [e.id for e in elements if e.element_class == "review" and e.id not in disputed]
    stairs = [e for e in elements if e.element_class == "stairs"]
    built = any(e.element_class in _PLATES for e in elements)
    lines: list[tuple[SheetVolumeKind | str, list[str], str]] = []
    if disputed:
        lines.append(("slab", disputed, "Край плиты не подтверждён: в объём не вошла"))
    elif plate_expected and not built:
        lines.append(("slab", [], "Плита на листе не построена"))
    if stairs:
        lines.append(("stairs", [e.id for e in stairs], "Объём лестниц движок не считает"))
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


def _count(
    page: MonolithPageFile, view: MonolithPlanView, draft: tuple[str, str]
) -> _Sheet | CadSheetVolumeGapRead:
    name = str(page.page) if view.roi is None else f"{page.page}.{view.roi}"
    own = [e for e in page.elements if view.roi is None or _view_of(e) == str(view.roi)]
    scale = _scale(page, view.roi)
    if scale is None:
        return _hold(page.page, name, "Масштаб вида не подтверждён", [e.id for e in own])
    sheet = _Sheet(page.page, name, view, scale, draft)
    try:
        _slabs(sheet, [e for e in own if e.element_class in _PLATES])
        _plate_parts(sheet, [e for e in own if e.element_class in _PARTS_OF_PLATE])
        _uprights(sheet, [e for e in own if e.element_class in _UPRIGHTS])
        upright_only = page.sheet.kind == "vertical" or "вертикальных" in (view.title or "").lower()
        _aside(sheet, own, plate_expected=not upright_only)
    except ValueError:
        # Одна испорченная маска — не повод выдать неполный вид за посчитанный.
        return _hold(page.page, name, "Проверьте кольца масок вида", [e.id for e in own])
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
) -> CadSheetVolumesRead:
    """Объёмы видов тома. `masked` — листы с масками, `planned` — с планом по распознаванию."""
    draft = (data.generator_version, masks_sha256)
    sheets: list[_Sheet] = []
    gaps: list[CadSheetVolumeGapRead] = []
    other: list[int] = []
    unmasked: list[int] = []
    for page in sorted(data.pages, key=lambda p: p.page):
        name = str(page.page)
        plan = page.diagnostics.plan_views
        gaps += [
            _hold(page.page, name, f"Схема без масок: {title}")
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
            gaps.append(_hold(page.page, name, "Маски листа не опубликованы"))
            unmasked.append(page.page)
        elif plan is None or plan.failed:
            gaps.append(_hold(page.page, name, _OLD_ENGINE if plan is None else _FAILED))
        else:
            for view in plan.views:
                counted = _count(page, view, draft)
                if isinstance(counted, _Sheet):
                    sheets.append(counted)
                else:
                    gaps.append(counted)
            rois = {str(v.roi) for v in plan.views}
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
            note="; ".join(_NOTES[n] for n in (s.view.note, s.view.part_note) if n in _NOTES)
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
        hold = _OLD_ENGINE if old else _FAILED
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
