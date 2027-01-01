"""Окна этажей в общем 3D здания (ADR-0048 п. 6): подоконная часть, стекло и перемычка.

Высоты окон листа - тот же общий расчёт, что в 3D этажа и в объёме кладки
(`cad_facade_windows.sheet_window_heights`): принятый вид фасада, ручной ввод листа, вид-кандидат
(`accepted = false`), иначе высоты нет и окно не выдаётся. Окно живёт в этаже в мм системы DXF
листа и вместе с этажом проходит совмещение, поворот и постановку на объект (как стены).

Две стадии: `floor_windows` - до совмещения этажей (высоты от чистого пола листа, абсолютные z,
верх окна не обрезан), `finalize_windows` - после высот по стопке: верх стены этажа известен, окно
обрезается по нему, перемычка получает верх стены (как в 3D этажа). Чистый расчёт без I/O;
виды фасадов проекта грузятся один раз на запрос здания.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dWindowRead
from app.contracts.cad_facades_v2 import FacadeBindingRead, FacadeElementV2
from app.services import cad_building3d as b3d
from app.services import cad_facade_geometry as geo
from app.services import cad_facade_windows as facades

# Контур окна в ответе: открытое кольцо (контур перемычки - четыре точки).
MAX_WINDOW_POINTS = 16
CODE_WITHOUT_HEIGHT = "building_windows_without_height"
CODE_ABOVE_WALL = "building_windows_above_wall"
CODE_UNACCEPTED = "building_windows_unaccepted"
CODE_FAILED = "building_windows_failed"
CODE_NO_CONTOUR = "building_windows_no_contour"
CODE_WALL_HEIGHT_UNKNOWN = "building_windows_wall_height_unknown"
CODE_VIEWS_FAILED = "building_windows_views_failed"
# Верх стены этажа не ниже этого от верха плиты: то же, что `wallHeightMm` в просмотрщике.
MIN_WALL_HEIGHT_MM = 100


@dataclass(frozen=True, slots=True)
class FloorWindows:
    """Окна этажа с высотой, число окон без высоты и замечания сопоставления с фасадами."""

    windows: list[CadBuilding3dWindowRead]
    without_height: int = 0
    issues: tuple[facades.MatchIssue, ...] = ()
    # Окна с высотой, у которых нет пригодного контура проёма (нет `lintel`, вырожденное кольцо).
    no_contour: int = 0
    # Расчёт окон этажа не удался: окон нет, причина - в журнале.
    failed: bool = False


def _axes_of(source: b3d.WindowSource) -> facades.SheetAxes:
    if source.frame_problem is not None:
        return facades.SheetAxes(
            issue=facades.MatchIssue(
                "facade_windows_no_frame",
                f"Окна по фасадам не сопоставлены: {source.frame_problem}",
            )
        )
    if not source.axes.vertical and not source.axes.horizontal:
        return facades.SheetAxes(
            issue=facades.MatchIssue(
                "facade_windows_no_axes",
                "Окна по фасадам не сопоставлены: на плане нет осей "
                f"({source.axes.message or 'нет осей'}).",
            )
        )
    return facades.SheetAxes(source.axes.vertical, source.axes.horizontal)


def _shell(ring: Sequence[Sequence[float]] | None) -> list[list[int]] | None:
    if ring is None:
        return None
    points = b3d._open_ring(ring)
    if not 3 <= len(points) <= MAX_WINDOW_POINTS:
        return None
    return [[b3d._round_mm(x), b3d._round_mm(y)] for x, y in points]


def floor_windows(
    source: b3d.WindowSource,
    base_z_mm: int,
    loaded: facades.LoadedViews,
    *,
    elements_v2: Sequence[FacadeElementV2] = (),
    binding: FacadeBindingRead | None = None,
) -> FloorWindows:
    """Окна этажа с высотой; верх стекла пока не обрезан по верху стены (`finalize_windows`)."""
    match = facades.sheet_window_heights(
        loaded=loaded,
        openings=source.openings,
        extras=source.extras,
        slab_rings=source.slab_rings,
        axes=_axes_of(source) if loaded.views else None,
        corps=source.corps,
        section=source.section,
        level=source.level,
        manual_sill_mm=source.manual_sill_mm,
        manual_head_mm=source.manual_head_mm,
    )
    lintel_by_id = {item.id: item.lintel for item in source.extras}
    reads: list[CadBuilding3dWindowRead] = []
    linked = _linked_panes(binding, elements_v2, base_z_mm) if elements_v2 else {}
    without_height = 0
    no_contour = 0
    for opening in source.openings:
        if opening.id in source.skipped_openings:
            continue
        element = linked.get(opening.id)
        height = match.heights.get(opening.id)
        if element and element.element_kind == "curtain_wall" and opening.host_id is None:
            shell = _shell(opening.lintel or lintel_by_id.get(opening.id))
            if not shell:
                no_contour += 1
                continue
            # Верх уточняется по стопке. При отсутствии высоты листа есть верх самого витража.
            if element.z_top_mm is None or element.z_top_mm <= base_z_mm:
                without_height += 1
                continue
            top = round(element.z_top_mm)
            reads.append(
                CurtainWallRead(
                    opening_id=opening.id,
                    shell=shell,
                    accepted=element.status == "accepted",
                    source="facade",
                    sill_z_bottom_mm=base_z_mm,
                    glass_z_bottom_mm=base_z_mm,
                    glass_z_top_mm=top,
                    lintel_z_top_mm=top,
                )
            )
            continue
        if opening.opening_height_mm is not None:
            continue
        # Внутреннему окну лоджии даём только его собственные отметки, не высоту экрана.
        if (
            element
            and element.element_kind == "window"
            and opening.host_id is not None
            and element.z_bottom_mm is not None
            and element.z_top_mm is not None
            and element.z_top_mm > element.z_bottom_mm >= source.opening_floor_z_mm
            and (not height or not height.accepted or element.status == "accepted")
        ):
            glass_bottom, head = round(element.z_bottom_mm), round(element.z_top_mm)
            has_sill = glass_bottom > max(base_z_mm, source.opening_floor_z_mm)
            accepted = element.status == "accepted"
            origin: Literal["facade", "manual"] = "facade"
            shell = _shell(opening.lintel or lintel_by_id.get(opening.id))
        elif height:
            glass_bottom = source.opening_floor_z_mm + height.sill_mm
            head = source.opening_floor_z_mm + height.head_mm
            has_sill = height.sill_mm > 0 and glass_bottom > base_z_mm
            accepted, origin = height.accepted, height.source
            shell = _shell(lintel_by_id.get(opening.id))
        else:
            without_height += 1
            continue
        if shell is None:
            no_contour += 1
            continue
        reads.append(
            CadBuilding3dWindowRead(
                opening_id=opening.id,
                shell=shell,
                sill_z_bottom_mm=base_z_mm if has_sill else glass_bottom,
                glass_z_bottom_mm=glass_bottom,
                glass_z_top_mm=head,
                lintel_z_top_mm=head,
                accepted=accepted,
                source=origin,
            )
        )
    return FloorWindows(reads, without_height, match.issues, no_contour)


def wall_top_mm(floor: CadBuilding3dFloorRead) -> int:
    """Верх стен этажа, мм: верх плиты плюс высота этажа без плиты (как у просмотрщика)."""
    return floor.base_z_mm + max(
        MIN_WALL_HEIGHT_MM, floor.floor_height_mm - floor.slab_thickness_mm
    )


def wall_height_known(floor: CadBuilding3dFloorRead) -> bool:
    """Верх стены этажа определён: высота этажа и толщина плиты не типовые по умолчанию.

    Высота, выведенная из отметок соседних этажей (`derived_stack`), определена.
    """
    height_known = floor.floor_height_known or floor.floor_height_source == "derived_stack"
    return height_known and floor.slab_thickness_known


def finalize_windows(floor: CadBuilding3dFloorRead) -> CadBuilding3dFloorRead:
    """Окна этажа по верху стены: выше верха - окна нет, верх окна обрезается, перемычка - до верха.

    Окно с верхом не ниже верха стены перемычки не имеет: `lintel_z_top_mm = glass_z_top_mm`.
    Вызывается один раз, когда высота этажа уже определена (после высот по стопке).
    """
    if not floor.windows:
        return floor
    known = wall_height_known(floor)
    top = wall_top_mm(floor)
    result: list[CadBuilding3dWindowRead] = []
    for window in floor.windows:
        if isinstance(window, CurtainWallRead):
            if floor.floor_height_known or floor.floor_height_source == "derived_stack":
                glass = floor.base_z_mm + floor.floor_height_mm
                result.append(
                    window.model_copy(update={"glass_z_top_mm": glass, "lintel_z_top_mm": glass})
                )
            continue
        if not known or window.glass_z_bottom_mm >= top:
            continue
        glass_top = min(window.glass_z_top_mm, top)
        lintel_top = top if window.glass_z_top_mm < top else glass_top
        result.append(
            window.model_copy(update={"glass_z_top_mm": glass_top, "lintel_z_top_mm": lintel_top})
        )
    return floor.model_copy(update={"windows": result})


def lift_windows(
    windows: Sequence[CadBuilding3dWindowRead] | None, dz: int
) -> list[CadBuilding3dWindowRead] | None:
    """Окна этажа типового листа на другой отметке: все z сдвигаются на `dz`."""
    if windows is None:
        return None
    return [
        window.model_copy(
            update={
                "sill_z_bottom_mm": window.sill_z_bottom_mm + dz,
                "glass_z_bottom_mm": window.glass_z_bottom_mm + dz,
                "glass_z_top_mm": window.glass_z_top_mm + dz,
                "lintel_z_top_mm": window.lintel_z_top_mm + dz,
            }
        )
        for window in windows
    ]


@dataclass(frozen=True, slots=True)
class WindowNotes:
    """Свод замечаний по окнам всех этажей: код -> (текст, число этажей)."""

    without_height: int
    floors_without_height: int
    issues: dict[str, tuple[str, int]]
    failed: int = 0
    no_contour: int = 0


def summarize(results: Sequence[FloorWindows]) -> WindowNotes:
    """Замечания сопоставления по кодам, не по строке на этаж: число этажей с каждым случаем."""
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}
    for result in results:
        for issue in result.issues:
            first.setdefault(issue.code, issue.message)
        for code in {issue.code for issue in result.issues}:
            counts[code] += 1
    return WindowNotes(
        without_height=sum(r.without_height for r in results),
        floors_without_height=sum(1 for r in results if r.without_height),
        issues={code: (first[code], counts[code]) for code in first},
        failed=sum(1 for r in results if r.failed),
        no_contour=sum(r.no_contour for r in results),
    )


class CurtainWallRead(CadBuilding3dWindowRead):
    """Внутренний признак до обрезки. Стекло перед плитой доходит до следующей плиты."""

    has_host_wall: Literal[False] = False


def _linked_panes(
    binding: FacadeBindingRead | None,
    elements: Sequence[FacadeElementV2],
    base: int,
) -> dict[str, FacadeElementV2]:
    if not binding or binding.binding_status not in ("linked", "manual"):
        return {}
    items = {e.element_id: e for e in elements if e.status != "rejected"}
    result: dict[str, FacadeElementV2] = {}
    duplicate: set[str] = set()
    for plane in binding.depth_planes or ():
        if plane.get("base_z_mm") != base:
            continue
        key, opening = plane.get("element_id"), plane.get("opening_id")
        if not isinstance(key, str) or not isinstance(opening, str) or key not in items:
            continue
        if plane.get("has_host_wall") is False or plane.get("behind_glazing_of"):
            if opening in result:
                duplicate.add(opening)
            result[opening] = items[key]
    return {k: v for k, v in result.items() if k not in duplicate}


@dataclass(frozen=True, slots=True)
class _Pane:
    opening: str
    host: bool
    left: float
    right: float
    depth: float
    segment: geo.Segment

    def overlaps(self, left: float, right: float) -> bool:
        common = min(right, self.right) - max(left, self.left)
        return common >= facades.MIN_OVERLAP * (self.right - self.left)


def _panes(fit: geo.Fit, plan: geo.Plan) -> list[_Pane]:
    """Проёмы плана, включая внутренние за остеклением. Глубина растёт наружу."""
    source = plan.windows
    if source is None:
        return []
    extras = {e.id: e for e in source.extras}
    rings = [plan.floor.outline, *plan.floor.outline_parts]
    result = []
    for op in source.openings:
        if op.id in source.skipped_openings:
            continue
        window = facades._plan_window(op, extras.get(op.id), source.slab_rings)
        if not window:
            continue
        center = plan.site(complex(*window.center))
        distances = [facades._distance_to_ring(center.real, center.imag, ring) for ring in rings]
        points = [plan.site(complex(*p)) for p in window.points]
        along = facades._contour_direction(window.points)
        if not along:
            continue
        for s in fit.segments:
            edge = s.edge
            if (
                edge.part >= len(distances)
                or distances[edge.part] != min(distances)
                or distances.count(min(distances)) > 1
            ):
                continue
            if abs(geo.dot(complex(*along) * plan.rotation, edge.direction)) < facades.SIDE_COS_MIN:
                continue
            if (
                window.outward
                and geo.dot(complex(*window.outward) * plan.rotation, edge.normal)
                < facades.SIDE_COS_MIN
            ):
                continue
            distance = geo.dot(center - edge.start, edge.normal)
            at = geo.dot(center - edge.start, edge.direction)
            if not 0 <= at < edge.length or distance < -min(distances) - geo.TOL:
                continue
            span = [s.c0 + geo.dot(p - edge.start, edge.direction) for p in points]
            result.append(_Pane(op.id, op.host_id is not None, min(span), max(span), distance, s))
    return result


def glazing_planes(
    fit: geo.Fit, plan: geo.Plan, items: Sequence[FacadeElementV2], walls: Sequence[geo.Data]
) -> list[geo.Data]:
    """Экран подтверждается пролётом плана без хозяина перед плитой и витражом вида."""
    floor = plan.floor
    if not floor.elevation_known or not plan.windows:
        return []
    base = floor.base_z_mm
    top = base + floor.floor_height_mm
    if not floor.floor_height_known and floor.floor_height_source != "derived_stack":
        return []
    spans = [
        (e, span)
        for e in items
        if e.element_kind in ("curtain_wall", "window")
        and e.z_bottom_mm is not None
        and e.z_top_mm is not None
        and e.z_bottom_mm < top
        and e.z_top_mm > max(e.z_bottom_mm, base)
        and (e.floor is None or plan.number is None or e.floor == plan.number)
        and (span := geo.horizontal_span(e, fit))
    ]
    panes = _panes(fit, plan)
    screens: list[tuple[_Pane, str]] = []
    data: dict[str, geo.Data] = {}
    for pane in panes:
        edge = pane.segment.edge
        matches = [
            e
            for e, span in spans
            if pane.overlaps(*span)
            and (e.element_kind == "window" if pane.host else e.element_kind == "curtain_wall")
        ]
        depth = next(
            float(d)
            for plane in walls
            if isinstance(ids := plane.get("edge_ids"), list)
            and edge.id in ids
            and isinstance(d := plane.get("plane_depth_mm"), float | int)
        )
        record: geo.Data = {
            "edge_id": edge.id,
            "opening_id": pane.opening,
            "base_z_mm": base,
            "plane_depth_mm": round(depth + pane.depth, 3),
            "has_host_wall": pane.host,
        }
        if len(matches) == 1 and (pane.host or pane.depth >= -geo.EPS):
            record["element_id"] = matches[0].element_id
            if not pane.host:
                screens.append((pane, matches[0].element_id))
        data[pane.opening] = record
    for inner in panes:
        if not inner.host:
            continue
        covers = [
            key
            for outer, key in screens
            if inner.segment == outer.segment
            and inner.overlaps(outer.left, outer.right)
            and outer.depth - inner.depth > facades.DEPTH_TOLERANCE_MM
        ]
        if len(covers) == 1:
            data[inner.opening]["behind_glazing_of"] = covers[0]
    return list(data.values())
