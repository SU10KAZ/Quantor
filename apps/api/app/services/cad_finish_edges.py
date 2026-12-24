"""Привязка рёбер зоны помещения к конструкциям листа (ADR-0042, п. 6): чистая геометрия без базы.

Контур зоны (мм DXF, тот же перевод, что в 3D-виде) режется на отрезки с шагом `SAMPLE_STEP_MM`;
для середины каждого отрезка ищется ближайшая граница (контур или отверстие конструкции, контур
перемычки проёма) не дальше `EDGE_TOLERANCE_MM`. Перемычка проёма приоритетнее конструкции: в
проёме граница - перемычка (при равном расстоянии побеждает перемычка). Соседние отрезки одного
класса склеиваются в участки:

- `wall` - стена с основанием `monolith` / `masonry` / `gkl` (класс `wall:<основание>:<id>`);
- `door` / `gap` - дверной проём или проём без двери (`door:<id>`, `gap:<id>`);
- `none` - стены нет (граница с соседней зоной, линия разреза).

Конструкции и перемычки лежат в сетке по отрезкам границ (ячейка `GRID_CELL_MM`): на точку смотрим
только соседние ячейки, а не все конструкции листа. Сумма длин участков зоны равна периметру её
контура. Размеры - мм; стандартная библиотека, ни Shapely, ни numpy.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal, NamedTuple

from app.contracts.cad_constructions import CadConstructionKind

SAMPLE_STEP_MM: Final = 50.0
EDGE_TOLERANCE_MM: Final = 80.0
GRID_CELL_MM: Final = 1000.0
# Отрезков зоны в одной выборке кандидатов из сетки (500 мм при шаге 50).
_CHUNK_SAMPLES: Final = 10

Base = Literal["monolith", "masonry", "gkl"]
BASES: Final[tuple[Base, ...]] = ("monolith", "masonry", "gkl")
SpanKind = Literal["wall", "door", "gap", "none"]
OpeningKind = Literal["door", "gap"]
Point = tuple[float, float]
Ring = Sequence[Point]

# Материалы, по которым конструкция считается основанием ГКЛ независимо от вида. В `CadMaterial`
# такого материала нет (ГКЛ - каркасные перегородки `frame_partition`), поэтому набор пуст.
GKL_MATERIALS: Final[frozenset[str]] = frozenset()

_MONOLITH_KINDS: Final[frozenset[CadConstructionKind]] = frozenset(
    {"monolith_wall", "monolith_pylon", "monolith_column"}
)


def construction_base(kind: CadConstructionKind, material: str | None = None) -> Base | None:
    """Основание отделки по виду конструкции и материалу; плита перекрытия - не стена (`None`)."""
    if kind == "floor_slab":
        return None
    if kind == "frame_partition" or (material is not None and material in GKL_MATERIALS):
        return "gkl"
    if kind == "masonry":
        return "masonry"
    if kind in _MONOLITH_KINDS:
        return "monolith"
    return None


@dataclass(frozen=True, slots=True)
class EdgeConstruction:
    """Стена листа: основание и контуры (внешнее кольцо и отверстия) в мм."""

    id: str
    base: Base
    rings: Sequence[Ring]


@dataclass(frozen=True, slots=True)
class EdgeOpening:
    """Проём: контур перемычки в мм, вид, ширина, толщина стены и основание стены-хозяина."""

    id: str
    kind: OpeningKind
    lintel: Ring
    width_mm: float
    thickness_mm: float | None
    host_base: Base | None
    # Решение конструкций того же вида. Отложенный проём остаётся в геометрии.
    pending: bool = False
    gap_height_known: bool = False
    gap_source: Literal["gap", "window", "marker"] = "gap"
    host_id: str | None = None
    adjacent_ids: frozenset[str] = frozenset()
    opening_height_mm: int | None = None
    # Окно с известной высотой: подоконник и верх окна от чистого пола (мм).
    window_span: tuple[float, float] | None = None
    # Основание части под окном; у окна между колоннами материал не задан - `None`.
    below_base: Base | None = None
    ambiguous_bases: frozenset[Base | None] = frozenset()
    mixed_kind: bool = False
    aliases: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class EdgeSpan:
    """Участок границы зоны одного класса; `ref` - id конструкции или проёма."""

    kind: SpanKind
    length_mm: float
    base: Base | None = None
    ref: str | None = None


@dataclass(frozen=True, slots=True)
class ZoneEdges:
    """Результат по зоне: участки по порядку обхода и длины по классам (мм)."""

    spans: tuple[EdgeSpan, ...]
    base_mm: dict[Base, float]
    door_mm: dict[str, float]
    gap_mm: dict[str, float]
    open_mm: float
    # Непрерывный контакт с перемычкой для откосов, независимо от дискретных длин door_mm.
    reveal_contacts: frozenset[str]
    # У перемычки подтверждены оба торца, не просто касание одним углом зоны.
    full_doors: frozenset[str]
    # Только группы совпавших контуров или повторных ID, общие для вида.
    duplicates: Mapping[str, EdgeOpening] = field(default_factory=dict)

    @property
    def perimeter_mm(self) -> float:
        return sum(span.length_mm for span in self.spans)


_ClassKey = tuple[SpanKind, str | None, Base | None]
_NONE_CLASS: Final[_ClassKey] = ("none", None, None)


@dataclass(slots=True)
class _Run:
    """Идущие подряд отрезки одного класса."""

    cls: _ClassKey
    length_mm: float


class _Seg(NamedTuple):
    x0: float
    y0: float
    x1: float
    y1: float
    min_x: float
    min_y: float
    max_x: float
    max_y: float
    cls: _ClassKey
    lintel: bool


def _dist2(px: float, py: float, seg: _Seg) -> float:
    dx, dy = seg.x1 - seg.x0, seg.y1 - seg.y0
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return (px - seg.x0) ** 2 + (py - seg.y0) ** 2
    t = max(0.0, min(1.0, ((px - seg.x0) * dx + (py - seg.y0) * dy) / length2))
    return (px - seg.x0 - t * dx) ** 2 + (py - seg.y0 - t * dy) ** 2


def _ring_points(ring: Ring) -> list[Point]:
    """Кольцо без повторного замыкающего узла."""
    points = [(float(p[0]), float(p[1])) for p in ring]
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def _segment(x0: float, y0: float, x1: float, y1: float, cls: _ClassKey, lintel: bool) -> _Seg:
    return _Seg(x0, y0, x1, y1, min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1), cls, lintel)


def _ring_segments(ring: Ring, cls: _ClassKey, lintel: bool) -> Iterable[_Seg]:
    points = _ring_points(ring)
    if len(points) < 2:
        return
    for index, (x0, y0) in enumerate(points):
        x1, y1 = points[(index + 1) % len(points)]
        if (x0, y0) == (x1, y1):
            continue
        yield _segment(x0, y0, x1, y1, cls, lintel)


def _cell(value: float) -> int:
    return math.floor(value / GRID_CELL_MM)


def _jambs(segments: Sequence[_Seg], width_mm: float) -> tuple[_Seg, _Seg] | None:
    """Два торца четырёхугольной перемычки; ширина должна совпасть с длинными гранями."""
    if len(segments) != 4 or not math.isfinite(width_mm) or width_mm <= 0:
        return None
    lengths = [math.hypot(s.x1 - s.x0, s.y1 - s.y0) for s in segments]
    for i in (0, 1):
        # Координаты углов и ширина в walls.json округлены независимо (до долей мм).
        if (
            abs(lengths[i] - width_mm) <= 1.0
            and abs(lengths[i + 2] - width_mm) <= 1.0
            and max(lengths[1 - i], lengths[3 - i]) < min(lengths[i], lengths[i + 2])
        ):
            return segments[1 - i], segments[3 - i]
    return None


def _touches(edge: _Seg, lintel: _Seg, tolerance: float) -> bool:
    """Минимальное расстояние между двумя непрерывными отрезками в пределах допуска."""
    limit = (tolerance + 1e-8) ** 2
    if (
        _dist2(edge.x0, edge.y0, lintel) <= limit
        or _dist2(edge.x1, edge.y1, lintel) <= limit
        or _dist2(lintel.x0, lintel.y0, edge) <= limit
        or _dist2(lintel.x1, lintel.y1, edge) <= limit
    ):
        return True
    # У пересекающихся отрезков все четыре конца могут быть далеко от места пересечения.
    dx, dy = edge.x1 - edge.x0, edge.y1 - edge.y0
    ux, uy = lintel.x1 - lintel.x0, lintel.y1 - lintel.y0
    det = dx * uy - dy * ux
    if not det:
        return False
    x, y = lintel.x0 - edge.x0, lintel.y0 - edge.y0
    return 0 <= (x * uy - y * ux) / det <= 1 and 0 <= (x * dy - y * dx) / det <= 1


def _door_side(ring: Ring, jambs: tuple[_Seg, _Seg], tolerance: float) -> tuple[int, bool] | None:
    """Сечение зоны нормалью через центр двери: сторона и прямое примыкание к грани.

    Ищем внутренние интервалы зоны вне толщины стены. При обходе створки допускаем
    отступ не более ширины проёма. Направление обхода зоны не участвует в выборе.
    """
    a, b = jambs
    ax, ay = (a.x0 + a.x1) / 2, (a.y0 + a.y1) / 2
    bx, by = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
    width = math.hypot(bx - ax, by - ay)
    if width <= 2 * tolerance:
        return None
    ux, uy = (bx - ax) / width, (by - ay) / width
    cx, cy = (ax + bx) / 2, (ay + by) / 2
    half = abs((a.x1 - a.x0) * uy - (a.y1 - a.y0) * ux) / 2
    cuts: list[float] = []
    prev_x, prev_y = ring[-1]
    prev = (prev_x - cx) * ux + (prev_y - cy) * uy
    for x, y in ring:
        cur = (x - cx) * ux + (y - cy) * uy
        if (prev > 0) != (cur > 0):
            t = prev / (prev - cur)
            px, py = prev_x + t * (x - prev_x), prev_y + t * (y - prev_y)
            cuts.append((py - cy) * ux - (px - cx) * uy)
        prev_x, prev_y, prev = x, y, cur
    cuts.sort()
    sides: dict[int, bool] = {}
    for lo, hi in zip(cuts[::2], cuts[1::2], strict=True):
        for side, start, end in ((1, lo, hi), (-1, -hi, -lo)):
            # Дуга может войти в зону или выйти из неё. Сторона определяется тем,
            # куда от границы продолжается интерьер, а не знаком координаты дуги.
            if end > max(start, half) + 1e-8 and abs(start) <= half + width + tolerance:
                sides[side] = sides.get(side, False) or abs(start) <= half + tolerance + 1e-8
    # В узком помещении дальняя стенка тоже может попасть в радиус створки.
    # Она не отменяет единственное прямое примыкание у грани.
    direct = [side for side, touches in sides.items() if touches]
    if len(direct) == 1:
        return direct[0], True
    return next(iter(sides.items())) if len(sides) == 1 else None


def _physical_openings(openings: Iterable[EdgeOpening]) -> dict[str, EdgeOpening]:
    """Один контур — один контакт. Никакого округления и объединения по близости."""
    groups: dict[tuple[tuple[Point, Point], ...], list[EdgeOpening]] = {}
    seen: set[str] = set()
    reused: set[str] = set()
    for opening in openings:
        points = _ring_points(opening.lintel)
        # Мультимножество неориентированных рёбер сохраняет связность, в отличие от
        # габарита или набора вершин. Старт, обход и нулевое ребро замыкания несущественны.
        key = tuple(
            sorted(
                (min(a, b), max(a, b))
                for a, b in zip(points, points[1:] + points[:1], strict=True)
                if a != b
            )
        )
        groups.setdefault(key, []).append(opening)
    for group in groups.values():
        ids = {o.id for o in group}
        reused.update(seen.intersection(ids))
        seen.update(ids)

    result: dict[str, EdgeOpening] = {}
    serial = 0
    for group in groups.values():
        first = group[0]
        if len(group) == 1 and first.id not in reused:
            result[first.id] = first
            continue
        aliases = frozenset(o.id for o in group)
        ref = min(aliases)
        if ref in reused:
            # Внутренний ключ, не ID документа. Не теряем ни одну из разных геометрий.
            while (ref := f"@finish:{serial}") in seen:
                serial += 1
            serial += 1
        # При конфликте door/gap сохраняем геометрический контакт для отказа по
        # откосам, но не выдаём определённую длину ни двери, ни разрыва.
        representative = min(group, key=lambda o: (o.kind, o.id, o.width_mm, o.gap_source))
        ambiguous = not aliases.isdisjoint(reused) or any(
            o.ambiguous_bases or replace(o, id=first.id, lintel=first.lintel) != first
            for o in group
        )
        result[ref] = replace(
            representative,
            id=ref,
            aliases=aliases,
            pending=any(o.pending for o in group),
            gap_height_known=all(o.gap_height_known for o in group),
            ambiguous_bases=(
                frozenset(o.host_base for o in group if o.kind == "door")
                if ambiguous
                else frozenset()
            ),
            mixed_kind=any(o.mixed_kind or o.kind != first.kind for o in group),
        )
    return result


class EdgeIndex:
    """Сетка отрезков границ конструкций и перемычек листа; строится один раз на лист."""

    def __init__(
        self,
        constructions: Iterable[EdgeConstruction],
        openings: Iterable[EdgeOpening],
        *,
        tolerance_mm: float = EDGE_TOLERANCE_MM,
    ) -> None:
        self._tolerance = tolerance_mm
        self._segments: list[_Seg] = []
        self._cells: dict[tuple[int, int], list[int]] = {}
        self._jambs: dict[str, tuple[_Seg, _Seg]] = {}
        for item in constructions:
            for ring in item.rings:
                for seg in _ring_segments(ring, ("wall", item.id, item.base), False):
                    self._add(seg)
        self.openings = _physical_openings(openings)
        self._duplicates = {key: o for key, o in self.openings.items() if o.aliases}
        for opening in self.openings.values():
            segments = list(_ring_segments(opening.lintel, (opening.kind, opening.id, None), True))
            if opening.kind == "door":
                jambs = _jambs(segments, opening.width_mm)
                if jambs is not None:
                    self._jambs[opening.id] = jambs
            for seg in segments:
                self._add(seg)

    def _add(self, seg: _Seg) -> None:
        index = len(self._segments)
        self._segments.append(seg)
        # Идём по отрезку шагом в полъячейки: запрос точки не дальше допуска от отрезка попадёт в
        # ячейки, покрытые запасом `допуск + четверть ячейки` вокруг одной из точек обхода.
        step = GRID_CELL_MM / 2.0
        count = max(1, math.ceil(math.hypot(seg.x1 - seg.x0, seg.y1 - seg.y0) / step))
        margin = self._tolerance + GRID_CELL_MM / 4.0
        seen: set[tuple[int, int]] = set()
        for k in range(count + 1):
            px = seg.x0 + (seg.x1 - seg.x0) * k / count
            py = seg.y0 + (seg.y1 - seg.y0) * k / count
            for cx in range(_cell(px - margin), _cell(px + margin) + 1):
                for cy in range(_cell(py - margin), _cell(py + margin) + 1):
                    if (cx, cy) not in seen:
                        seen.add((cx, cy))
                        self._cells.setdefault((cx, cy), []).append(index)

    def _candidates(self, lo_x: float, lo_y: float, hi_x: float, hi_y: float) -> list[_Seg]:
        """Отрезки, чей габарит пересекает прямоугольник, расширенный на допуск."""
        tol = self._tolerance
        found: set[int] = set()
        for cx in range(_cell(lo_x - tol), _cell(hi_x + tol) + 1):
            for cy in range(_cell(lo_y - tol), _cell(hi_y + tol) + 1):
                found.update(self._cells.get((cx, cy), ()))
        result: list[_Seg] = []
        for index in sorted(found):
            seg = self._segments[index]
            if (
                seg.max_x >= lo_x - tol
                and seg.min_x <= hi_x + tol
                and seg.max_y >= lo_y - tol
                and seg.min_y <= hi_y + tol
            ):
                result.append(seg)
        return result

    def _classify(self, px: float, py: float, candidates: Sequence[_Seg]) -> _ClassKey:
        limit = self._tolerance * self._tolerance
        best_lintel: tuple[float, _ClassKey] | None = None
        best_wall: tuple[float, _ClassKey] | None = None
        for seg in candidates:
            d2 = _dist2(px, py, seg)
            if d2 > limit:
                continue
            if seg.lintel:
                if best_lintel is None or d2 < best_lintel[0]:
                    best_lintel = (d2, seg.cls)
            elif best_wall is None or d2 < best_wall[0]:
                best_wall = (d2, seg.cls)
        # Перемычка приоритетнее конструкции при равном расстоянии: в проёме граница - перемычка.
        # Строгий приоритет в пределах допуска растягивал бы дверь за торцы перемычки на допуск
        # (на листе 82 - до 20 % ширины), поэтому побеждает ближайшая граница.
        if best_lintel is not None and (best_wall is None or best_lintel[0] <= best_wall[0]):
            return best_lintel[1]
        if best_wall is not None:
            return best_wall[1]
        return _NONE_CLASS

    def link_ring(self, ring: Ring, *, step_mm: float = SAMPLE_STEP_MM) -> ZoneEdges:
        """Участки границы зоны по классам; кольцо менее чем из трёх точек - без участков."""
        points = _ring_points(ring)
        runs: list[_Run] = []
        contacts: set[str] = set()
        touched: set[_Seg] = set()
        if len(points) >= 3:
            for index, (ax, ay) in enumerate(points):
                bx, by = points[(index + 1) % len(points)]
                length = math.hypot(bx - ax, by - ay)
                if length == 0.0:
                    continue
                count = max(1, math.ceil(length / step_mm))
                piece = length / count
                edge: _Seg | None = None
                for start in range(0, count, _CHUNK_SAMPLES):
                    stop = min(start + _CHUNK_SAMPLES, count)
                    samples = [
                        (
                            ax + (bx - ax) * (k + 0.5) / count,
                            ay + (by - ay) * (k + 0.5) / count,
                        )
                        for k in range(start, stop)
                    ]
                    # Ищем кандидатов по целому участку, включая оба конца, не по серединам
                    # проб. _classify по-прежнему проверяет расстояние до каждой пробы.
                    x0, y0 = ax + (bx - ax) * start / count, ay + (by - ay) * start / count
                    x1, y1 = ax + (bx - ax) * stop / count, ay + (by - ay) * stop / count
                    eps = 1e-8
                    candidates = self._candidates(
                        min(x0, x1) - eps, min(y0, y1) - eps, max(x0, x1) + eps, max(y0, y1) + eps
                    )
                    for seg in candidates:
                        ref = seg.cls[1]
                        if seg.cls[0] != "door" or ref is None or seg in touched:
                            continue
                        if edge is None:
                            edge = _segment(ax, ay, bx, by, _NONE_CLASS, False)
                        if _touches(edge, seg, self._tolerance):
                            contacts.add(ref)
                            touched.add(seg)
                    for px, py in samples:
                        cls = self._classify(px, py, candidates)
                        if runs and runs[-1].cls == cls:
                            runs[-1].length_mm += piece
                        else:
                            runs.append(_Run(cls, piece))
        full = frozenset(
            ref for ref in contacts if ref in self._jambs and touched.issuperset(self._jambs[ref])
        )
        return _summarize(runs, frozenset(contacts), full, self._duplicates)

    def link_rooms(self, rings: Sequence[Ring | None]) -> list[ZoneEdges | None]:
        """На каждую сторону двери — не более одного владельца откосов на листе."""
        results: list[ZoneEdges | None] = []
        claims: dict[tuple[str, int], list[tuple[int, bool]]] = {}
        for i, ring in enumerate(rings):
            if ring is None:
                results.append(None)
                continue
            edges = self.link_ring(ring)
            results.append(edges)
            for ref in edges.full_doors:
                claim = _door_side(ring, self._jambs[ref], self._tolerance)
                if claim is not None:
                    side, direct = claim
                    claims.setdefault((ref, side), []).append((i, direct))

        owners: list[set[str]] = [set() for _ in rings]
        for (ref, _), candidates in claims.items():
            # Прямое примыкание сильнее обхода дуги. Равный спор не решаем порядком зон.
            winners = [i for i, direct in candidates if direct] or [i for i, _ in candidates]
            if len(winners) == 1:
                owners[winners[0]].add(ref)
        return [
            replace(edges, full_doors=frozenset(owned)) if edges is not None else None
            for edges, owned in zip(results, owners, strict=True)
        ]


def _summarize(
    runs: Sequence[_Run],
    contacts: frozenset[str],
    full_doors: frozenset[str],
    duplicates: Mapping[str, EdgeOpening],
) -> ZoneEdges:
    spans: list[EdgeSpan] = []
    base_mm: dict[Base, float] = dict.fromkeys(BASES, 0.0)
    door_mm: dict[str, float] = {}
    gap_mm: dict[str, float] = {}
    open_mm = 0.0
    for run in runs:
        kind, ref, base = run.cls
        length = run.length_mm
        spans.append(EdgeSpan(kind, length, base, ref))
        if kind == "wall" and base is not None:
            base_mm[base] += length
        elif kind == "door" and ref is not None:
            door_mm[ref] = door_mm.get(ref, 0.0) + length
        elif kind == "gap" and ref is not None:
            gap_mm[ref] = gap_mm.get(ref, 0.0) + length
        else:
            open_mm += length
    return ZoneEdges(
        tuple(spans), base_mm, door_mm, gap_mm, open_mm, contacts, full_doors, duplicates
    )
