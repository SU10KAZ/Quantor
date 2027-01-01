"""Тела модели тома по маскам КР: плиты и вертикали вида по этажам, без ввода-вывода.

Толщины, отметки и высоты — только подтверждённые движком. Чего нет — в `skipped` с причиной.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from itertools import pairwise

from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPagesFile,
    MonolithPlanUpright,
)
from app.contracts.cad_slab_preview import (
    CadSheetFloorRead,
    CadSheetOmittedRead,
    CadSheetSlabRead,
    CadSheetVerticalGapRead,
    CadSheetVerticalRead,
    SheetFrame,
)
from app.services import cad_mask_site, cad_sheet_volumes, cad_slab_preview
from app.services.cad_sheet_axes import Seat, SheetView, SkipError, view_of

Parts = list[list[list[tuple[float, float]]]]
# Доли движок округляет до 0,0001, а части меньше отбрасывает: у целого сечения сумма бывает 0,9999.
_SHARE_ROUNDING = 0.001
_SPLIT = "Высоту пачки этажей нельзя разложить по этажам"
# Отверстия — кольца плиты; участки, балки и капители считает `omitted`.
_ELSEWHERE = {"slab_hole", "frame", *cad_sheet_volumes._PARTS_OF_PLATE}


def areas(element: MonolithElementFile) -> list[float]:
    """Площадь каждой части маски без отверстий, в пунктах PDF."""
    areas: list[float] = []
    for part in cad_sheet_volumes._PARTS.validate_python(element.polygons_pt):
        rings = [cad_slab_preview._area(ring) for ring in part]
        net = rings[0] - math.fsum(rings[1:])
        if net <= 0:
            raise ValueError("Проверьте границы контура")
        areas.append(net)
    return areas


def _shape(view: SheetView, seat: Seat, element: MonolithElementFile) -> tuple[Parts, float, int]:
    """Кольца в метрах общей сетки, площадь в м² и число отверстий."""
    area_m2 = math.fsum(areas(element)) * view.scale**2 / 1e6
    seat = seat.part(view, element)
    placed = [[seat.ring(view, ring) for ring in part] for part in element.polygons_pt]
    holes = sum(len(part) - 1 for part in element.polygons_pt)
    return placed, area_m2, holes


def _plate_levels(view: SheetView, element: MonolithElementFile) -> tuple[int, dict[int, int]]:
    """Толщина плиты и её верх на каждом этаже вида."""
    plate = view.plan.plates.get(element.id)
    if plate is None or plate.mm is None:
        why = cad_sheet_volumes._why(plate.reason if plate else "no_evidence")
        raise SkipError(f"Плита без подтверждённой толщины. {why}")
    if not plate.confirmed:
        raise SkipError("Край плиты не подтверждён")
    tops = view.plan.tops_mm
    if len(tops) == 1:
        return plate.mm, {0: tops[0] if plate.top_mm is None else plate.top_mm}
    # Подпись плиты пачки называет любую из её отметок; чужая отметка — другой уровень.
    if plate.top_mm is not None and plate.top_mm not in tops:
        raise SkipError("Плита пачки этажей со своей отметкой: этажи не определены")
    return plate.mm, dict(enumerate(tops))


def _known(element: MonolithElementFile, view: SheetView) -> list[tuple[float, int]]:
    """Доли сечения вертикали с подтверждённой высотой. Нет ни одной — вертикаль не ставится."""
    parts = view.plan.uprights.get(element.id)
    if parts is None:
        raise SkipError("Высота стены или колонны не посчитана")
    if not parts:
        sheets = ", ".join(sorted({r.sheet for r in view.plan.repeats.get(element.id, [])}))
        raise SkipError(f"Повтор: стена или колонна показана на листе {sheets}")
    known = [(part.share, part.height_mm) for part in parts if part.height_mm is not None]
    if not known:
        why = cad_sheet_volumes._why(parts[0].reason)
        raise SkipError(f"Стена или колонна без подтверждённой высоты. {why}")
    return known


def _storeys(
    view: SheetView, element: MonolithElementFile, height: int, area_m2: float
) -> dict[int, int]:
    """Высота вертикали на каждом этаже вида. `height_mm` движка — сумма за все этажи."""
    tops = view.plan.tops_mm
    if len(tops) == 1:
        return {0: height}
    plates = {p.mm for p in view.plan.plates.values() if p.confirmed and p.mm is not None}
    if len(plates) != 1:
        raise SkipError(f"{_SPLIT}: нет единой толщины плиты вида")
    (thickness,) = plates
    gone = {
        i
        for i, top in enumerate(tops)
        if any(
            r.top_mm == top and r.area_m2 >= area_m2 - cad_sheet_volumes._ROUNDING_M2
            for r in view.plan.repeats.get(element.id, [])
        )
    }
    # Внутри пачки — от плиты до низа следующей, верхнему этажу — остаток суммы.
    rows = {i: b - a - thickness for i, (a, b) in enumerate(pairwise(tops)) if i not in gone}
    rest = height - sum(rows.values())
    last = len(tops) - 1
    if last not in gone:
        rows[last] = rest
    elif rest:
        raise SkipError(_SPLIT)
    if any(value <= 0 for value in rows.values()):
        raise SkipError(_SPLIT)
    return rows


def _gaps(
    parts: list[MonolithPlanUpright], height: int, area_m2: float
) -> list[tuple[str, float | None]]:
    """Чего не хватает вертикали, поставленной по меньшей из высот: причина и объём, м³."""
    gaps: list[tuple[str, float | None]] = []
    higher = [
        part.share * (part.height_mm - height)
        for part in parts
        if part.height_mm is not None and part.height_mm > height
    ]
    if higher:
        volume = area_m2 * math.fsum(higher) / 1000
        gaps.append(("Части разной высоты: стена или колонна поставлена по меньшей", volume))
    # Причин бывает несколько: названа каждая, порядок частей на список не влияет.
    reasons = sorted(
        {cad_sheet_volumes._why(part.reason) for part in parts if part.height_mm is None}
    )
    for why in reasons:
        gaps.append((f"У части стены или колонны высота не подтверждена. {why}", None))
    return gaps


@dataclass
class Built:
    floors: list[CadSheetFloorRead] = field(default_factory=list)
    shapes: dict[str, Parts] = field(default_factory=dict)
    verticals: dict[str, list[CadSheetVerticalRead]] = field(default_factory=dict)
    skipped: Counter[str] = field(default_factory=Counter)
    verticals_m3: float = 0.0


def _kind(view: SheetView, element: MonolithElementFile) -> str:
    if element.outside_grid:
        raise SkipError("Стена или колонна вне сетки осей")
    if element.element_class == "vertical":
        suggested = view.vertical_classes.get(element.id, {}).get("kind")
        if suggested == "perimeter_review":
            raise SkipError("Контур по краю плиты на проверке")
        if isinstance(suggested, str) and suggested in cad_mask_site.VERTICAL_CLASSES:
            return suggested
    return element.element_class


def build(view: SheetView, seat: Seat, frame: SheetFrame) -> Built:
    built = Built()
    slabs: dict[int, list[CadSheetSlabRead]] = defaultdict(list)
    uprights: dict[int, list[CadSheetVerticalRead]] = defaultdict(list)
    gaps: dict[int, dict[str, list[float | None]]] = defaultdict(lambda: defaultdict(list))
    for element in view.elements:
        cls = element.element_class
        try:
            if cls in cad_sheet_volumes._PLATES:
                thickness, levels = _plate_levels(view, element)
                shape, area, holes = _shape(view, seat, element)
                key = f"{view.key}:{element.id}"
                for storey, top in levels.items():
                    repeats = [r for r in view.plan.repeats.get(element.id, []) if r.top_mm == top]
                    repeated = math.fsum(r.area_m2 for r in repeats)
                    if repeated >= area - cad_sheet_volumes._ROUNDING_M2:
                        sheets = ", ".join(sorted({r.sheet for r in repeats}))
                        built.skipped[f"Повтор: плита этажа показана на листе {sheets}"] += 1
                        continue
                    built.shapes[key] = shape
                    # Повтор посчитан на раннем листе: контур целый, объём без него.
                    own = area - repeated
                    slabs[storey].append(
                        CadSheetSlabRead(
                            shape=key,
                            kind="foundation" if cls == "foundation" else "slab",
                            top_mm=top,
                            thickness_mm=thickness,
                            area_m2=area,
                            volume_m3=own * thickness / 1000,
                            holes=holes,
                            repeated_m2=repeated or None,
                        )
                    )
            elif cls in cad_sheet_volumes._UPRIGHTS:
                kind = _kind(view, element)
                known = _known(element, view)
                shape, area, _ = _shape(view, seat, element)
                height = min(value for _, value in known)
                storeys = _storeys(view, element, height, area)
                # Доля меньше единицы — остальное сечение на другом листе или без высоты.
                share = min(1.0, math.fsum(part for part, _ in known))
                counted = share if share < 1 - _SHARE_ROUNDING else None
                # Высоты частей расходятся у плиты над верхним этажом вида.
                last = max(storeys)
                lower = _gaps(view.plan.uprights[element.id], height, area)
                note = ". ".join(reason for reason, _ in lower) or None
                for storey, value in storeys.items():
                    built.verticals_m3 += area * share * value / 1000
                    uprights[storey].append(
                        CadSheetVerticalRead(
                            id=element.id,
                            kind=kind,
                            polygons_m=shape,
                            height_mm=value,
                            counted_share=counted,
                            height_note=note if storey == last else None,
                        )
                    )
                for reason, volume in lower:
                    gaps[last][reason].append(volume)
            elif cls in ("review", "perimeter_review"):
                if not disputed(element):
                    built.skipped["На проверке у человека"] += 1
            elif cls == "stairs":
                built.skipped["Лестница в модель не входит"] += 1
            elif cls not in _ELSEWHERE:
                built.skipped[f"Элемент «{cls}» модели не известен"] += 1
        except SkipError as exc:
            built.skipped[str(exc)] += 1
    # Одинаковые этажи пачки ссылаются на один набор вертикалей.
    sets: dict[tuple[tuple[str, int, str | None], ...], str] = {}
    for storey, top in enumerate(view.plan.tops_mm):
        if storey not in slabs and storey not in uprights:
            continue
        key_of: str | None = None
        if items := uprights.get(storey):
            signature = tuple((v.id, v.height_mm, v.height_note) for v in items)
            key_of = sets.setdefault(signature, f"{view.key}/{len(sets) + 1}" if sets else view.key)
            built.verticals[key_of] = items
        floors = view.plan.floors
        built.floors.append(
            CadSheetFloorRead(
                view=view.key,
                frame=frame,
                floor=floors[storey] if len(floors) == len(view.plan.tops_mm) else None,
                top_mm=top,
                slabs=slabs.get(storey, []),
                verticals=key_of,
                vertical_gaps=[
                    CadSheetVerticalGapRead(
                        reason=reason,
                        count=len(volumes),
                        volume_gap_m3=None
                        if None in volumes
                        else math.fsum(v for v in volumes if v is not None),
                    )
                    for reason, volumes in gaps.get(storey, {}).items()
                ],
            )
        )
    return built


def disputed(element: MonolithElementFile) -> bool:
    return element.details.get("reason") == "slab_unconfirmed"


def _unmasked_zones(document: MonolithPagesFile, masked: set[int]) -> int:
    """Участки, которые движок прочитал на плите, но масками не выдал."""
    total = 0
    for page in document.pages:
        plan = page.diagnostics.plan_views
        for view in plan.views if plan and page.page in masked else []:
            drawn = {
                (found[1], int(found[2]))
                for e in page.elements
                if view.roi is None or view_of(page, e) == str(view.roi)
                if (found := cad_sheet_volumes._ZONE_NUMBER.match(e.id))
            }
            for plate in view.plates.values():
                read = {("z", n) for n in plate.zones} | {("uz", n) for n in plate.unresolved}
                total += len(read - drawn)
    return total


def omitted(
    document: MonolithPagesFile,
    masks_sha256: str,
    masked: set[int],
    planned: Collection[int],
    floors: list[CadSheetFloorRead] | None = None,
) -> dict[str, CadSheetOmittedRead]:
    """Участки, неразмещённые балки и капители тома. Объём — как на листах, без повторов."""
    counted = cad_sheet_volumes.calculate(document, masks_sha256, masked, planned)
    parts = {
        (page.page, e.id)
        for page in document.pages
        for e in page.elements
        if e.element_class == "frame" or e.element_class in cad_sheet_volumes._PARTS_OF_PLATE
    }
    bare = {"zone": _unmasked_zones(document, masked)}
    found: dict[str, CadSheetOmittedRead] = {}
    for kind in ("zone", "beam", "capital"):
        if kind == "beam" and floors is not None:
            placed = {(int(f.view.partition(".")[0]), b.id) for f in floors for b in f.beams}
            left = {
                (p.page, e.id)
                for p in document.pages
                if p.page in masked
                for e in p.elements
                if e.element_class == "beam"
            } - placed
            found["omitted_beams"] = CadSheetOmittedRead(
                count=len(left), without_volume=len(left), volume_m3=0
            )
            continue
        rows = [row for row in counted.rows if row.kind == kind]
        known = {(row.page, key) for row in rows for key in row.elements}
        unknown = {
            (gap.page, key)
            for gap in counted.not_counted
            if gap.kind == kind and not gap.reason.startswith("Повтор")
            for key in gap.elements
        }
        without = len((unknown & parts) - known) + bare.get(kind, 0)
        found[f"omitted_{kind}s"] = CadSheetOmittedRead(
            count=len(known) + without,
            volume_m3=math.fsum(row.volume_m3 for row in rows),
            without_volume=without,
        )
    return found
