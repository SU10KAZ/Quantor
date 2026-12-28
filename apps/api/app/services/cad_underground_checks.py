"""Проверки мест подземной части: повторы, пропуски вдоль плиты, потерянное за стыком (ADR-0073).

Проверки ничего не вычитают и площадь не меняют - они только говорят, где посмотреть. Сравнивать
участки можно, когда их листы связаны общей системой координат; чем дальше от точек стыка, тем
больше допуск между листами.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.services.cad_underground_geometry import Interval, Point
from app.services.cad_underground_links import SheetLinks, along_line, cut_lines
from app.services.cad_underground_measure import (
    Levels,
    SheetKey,
    SheetScale,
    UndergroundPart,
)
from app.services.cad_underground_tracks import (
    Shared,
    Track,
    gaps,
    merged,
    ring_area,
    ring_box,
    ring_overlap_mm2,
    ring_perimeter,
    shared_spans,
)

# Два участка на расстоянии до этого - одно место.
SAME_PLACE_MM: Final = 300.0
# Общая длина участков, с которой это повтор: касание концами и угол короче.
LINE_OVERLAP_MM: Final = 650.0
# Стены друг над другом: общая высота, с которой она посчитана дважды.
LEVEL_OVERLAP_MM: Final = 50.0
# Наложение плит меньше этого - неточность обводки.
SLAB_OVERLAP_MM2: Final = 1_000_000.0
# Доля меньшей из плит двух листов, с которой их наложение - одно место, а не неточность стыка.
SLAB_OVERLAP_SHARE: Final = 0.02
# Насколько контуры плиты на соседних листах могут не сойтись.
SLAB_ASIDE_MM: Final = 100.0
# Стена стоит внутри контура плиты: насколько она может отступать (полка), и мостик на углах.
WALL_ASIDE_MM: Final = 2000.0
EDGE_ASIDE_MM: Final = 500.0
EXTEND_MM: Final = 300.0
# Пропуск короче - выступ плиты без своей стены, а не забытый участок.
WALL_GAP_MM: Final = 2000.0
EDGE_GAP_MM: Final = 1000.0
# «По проекту нет» проводят по контуру плиты: дальше - уже контур соседней плиты через шов.
ABSENT_ASIDE_MM: Final = 500.0
JOINT_ASIDE_MM: Final = 1000.0
# Высоту общего куска стен смотрим через метр, но не чаще 32 раз на кусок.
SAMPLE_MM: Final = 1000.0
SAMPLES: Final = 32


@dataclass(frozen=True, slots=True)
class Placed:
    """Часть в общей системе связанных листов: линия и контур плиты - и то, что отрезал стык."""

    sheet: SheetKey
    group: int
    track: Track
    ring: list[Point]
    cut_track: Track
    cut_rings: list[list[Point]]
    # Верх и низ стены; у других видов и без отметок - пусто.
    levels: Levels | None = None


Place = tuple[UndergroundPart, Placed]


# --------------------------------------------------------------------------- повторы


def _shared_line(first: Placed, second: Placed, links: SheetLinks) -> Iterable[Shared]:
    if first.group != second.group:
        return ()
    slack = links.slack(first.sheet, second.sheet)
    return shared_spans(first.track, second.track, aside_mm=SAME_PLACE_MM, slack=slack)


def _least_mm(first: Placed, second: Placed, links: SheetLinks) -> float:
    """Общая длина, с которой участки - одно место: у разных листов больше на их расхождение."""
    if first.sheet == second.sheet or first.track.box is None:
        return LINE_OVERLAP_MM
    x0, y0, x1, y1 = first.track.box
    slack = links.slack(first.sheet, second.sheet)
    return LINE_OVERLAP_MM + slack(complex((x0 + x1) / 2, (y0 + y1) / 2))


def _covered_mm(pieces: Iterable[Shared]) -> float:
    return sum(end - start for start, end in merged(piece.first for piece in pieces))


def same_line(first: Placed, second: Placed, links: SheetLinks) -> bool:
    """Одна линия дважды; ответ ясен до конца перебора - дальше не ищем."""
    least = _least_mm(first, second, links)
    found: list[Shared] = []
    for piece in _shared_line(first, second, links):
        found.append(piece)
        if _covered_mm(found) > least:
            return True
    return False


def _both_mm2(piece: Shared, first: Levels, second: Levels) -> float:
    """Площадь общего куска, посчитанная обеими стенами, мм²."""
    (start, end), (near, far) = piece.first, piece.second
    samples = min(SAMPLES, max(1, math.ceil((end - start) / SAMPLE_MM)))
    total = 0.0
    for number in range(samples):
        share = (number + 0.5) / samples
        here, there = start + (end - start) * share, near + (far - near) * share
        top = min(first.top_at(here), second.top_at(there))
        total += max(0.0, top - max(first.bottom_at(here), second.bottom_at(there)))
    return total * (end - start) / samples


def _levels_meet(first: Levels, second: Levels) -> bool:
    shared = min(first.highest, second.highest) - max(first.lowest, second.lowest)
    return shared > LEVEL_OVERLAP_MM


def same_wall(first: Placed, second: Placed, links: SheetLinks) -> bool:
    """Стена дважды. Стены друг над другом - разные места; высоты не определены - сказать, что
    места разные, нельзя."""
    one, two = first.levels, second.levels
    if one is None or two is None:
        return same_line(first, second, links)
    if not _levels_meet(one, two):
        return False
    least = _least_mm(first, second, links)
    whole = first.track.length_mm
    pieces: list[Shared] = []
    area = 0.0
    for piece in _shared_line(first, second, links):
        pieces.append(piece)
        area += _both_mm2(piece, one, two)
        # Уже больше, чем нужно при самой большой общей длине: дальше не ищем.
        if area > LEVEL_OVERLAP_MM * whole and _covered_mm(pieces) > least:
            return True
    length = _covered_mm(pieces)
    return length > least and area > LEVEL_OVERLAP_MM * length


def walls_overlap_mm2(first: Placed, second: Placed, links: SheetLinks) -> float:
    """Площадь, посчитанная и стеной двора, и стеной под ней; высоты не определены - ноль."""
    one, two = first.levels, second.levels
    if one is None or two is None or not _levels_meet(one, two):
        return 0.0
    pieces = list(_shared_line(first, second, links))
    length = _covered_mm(pieces)
    if length <= _least_mm(first, second, links):
        return 0.0
    area = sum(_both_mm2(piece, one, two) for piece in pieces)
    return area if area > LEVEL_OVERLAP_MM * length else 0.0


def slabs_overlap(first: Placed, second: Placed) -> tuple[float, bool]:
    """Площадь наложения двух плит и считать ли это одним местом."""
    if first.group != second.group or len(first.ring) < 3 or len(second.ring) < 3:
        return 0.0, False
    area = ring_overlap_mm2(first.ring, second.ring)
    if area <= SLAB_OVERLAP_MM2:
        return 0.0, False
    if first.sheet == second.sheet:
        return area, True
    smaller = min(ring_area(first.ring), ring_area(second.ring))
    return area, area > SLAB_OVERLAP_SHARE * smaller


# --------------------------------------------------------------------------- отрезанное стыком


@dataclass(slots=True)
class Lost:
    """Отрезано стыком, а на соседнем листе не продолжено."""

    parts: list[uuid.UUID] = field(default_factory=list)
    length_mm: float = 0.0
    area_mm2: float = 0.0


def _lost_line_mm(placed: Placed, others: Sequence[Placed], links: SheetLinks) -> float:
    covered: list[Interval] = []
    for other in others:
        pieces = shared_spans(
            placed.cut_track,
            other.track,
            aside_mm=EDGE_ASIDE_MM,
            extend_mm=EXTEND_MM,
            slack=links.slack(placed.sheet, other.sheet),
        )
        covered += [piece.first for piece in pieces]
    whole = merged((span.start, span.end) for span in placed.cut_track.spans)
    least = max([LINE_OVERLAP_MM, *(_least_mm(placed, other, links) for other in others)])
    left = [end - start for start, end in gaps(whole, merged(covered))]
    return sum(length for length in left if length > least)


def _lost_area_mm2(placed: Placed, others: Sequence[Placed], links: SheetLinks) -> float:
    total = 0.0
    for ring in placed.cut_rings:
        found = sum(ring_overlap_mm2(ring, other.ring) for other in others if other.ring)
        x0, y0, x1, y1 = ring_box(ring)
        middle = complex((x0 + x1) / 2, (y0 + y1) / 2)
        aside = SLAB_ASIDE_MM + max(
            [0.0, *(links.slack(placed.sheet, other.sheet)(middle) for other in others)]
        )
        left = ring_area(ring) - found
        if left > max(SLAB_OVERLAP_MM2, ring_perimeter(ring) * aside):
            total += left
    return total


def lost_beyond_joints(places: Sequence[Place], links: SheetLinks) -> Lost:
    """`places` - части, которые не исключены."""
    lost = Lost()
    for part, placed in places:
        if not placed.cut_track.spans and not placed.cut_rings:
            continue
        others = [
            other_at
            for other, other_at in places
            if other.kind == part.kind
            # Стену не продолжает место, где её по проекту нет, - и наоборот.
            and other.absent == part.absent
            and other_at.group == placed.group
            and other_at.sheet != placed.sheet
        ]
        if part.kind == "slab":
            area, length = _lost_area_mm2(placed, others, links), 0.0
        else:
            area, length = 0.0, _lost_line_mm(placed, others, links)
        if area or length:
            lost.parts.append(part.id)
            lost.area_mm2 += area
            lost.length_mm += length
    return lost


# --------------------------------------------------------------------------- пропуски


@dataclass(slots=True)
class Coverage:
    """Сколько контура плиты осталось без стены и без края; `unlinked` - части, которые
    сравнить не с чем: их листы не связаны."""

    walls_gap_mm: float = 0.0
    edges_gap_mm: float = 0.0
    # Части, закрывающие один кусок контура вместе с «по проекту нет», и длина таких кусков.
    conflicts: dict[uuid.UUID, None] = field(default_factory=dict)
    conflict_mm: float = 0.0
    unlinked: dict[uuid.UUID, None] = field(default_factory=dict)


def _contours(
    slabs: Sequence[Placed], links: SheetLinks, scales: Mapping[SheetKey, SheetScale | None]
) -> list[Placed]:
    """Контуры плиты без кусков вдоль стыка."""
    result: list[Placed] = []
    for placed in slabs:
        scale = scales.get(placed.sheet)
        if scale is None:
            continue
        move = links.frames[placed.sheet][1]
        lines = [(move(a), move(b)) for a, b in cut_lines(links.cuts.get(placed.sheet, []), scale)]
        spans = [
            span
            for span in placed.track.spans
            if not any(along_line(span, line, JOINT_ASIDE_MM) for line in lines)
        ]
        empty = Track.of([])
        result.append(Placed(placed.sheet, placed.group, Track.of(spans), [], empty, []))
    return result


def _along(
    contour: Placed, line: Placed, links: SheetLinks, aside: float, extend: float
) -> list[Interval]:
    """Куски контура, вдоль которых идёт линия, по возрастанию."""
    if line.group != contour.group:
        return []
    pieces = shared_spans(
        contour.track,
        line.track,
        aside_mm=aside,
        extend_mm=extend,
        slack=links.slack(contour.sheet, line.sheet),
    )
    return merged(piece.first for piece in pieces)


def _gap(
    contours: Sequence[Placed],
    lines: Sequence[Placed],
    absent: Sequence[Placed],
    links: SheetLinks,
    aside: float,
    least: float,
) -> float:
    """Длина контура без линии. `absent` закрывает ровно свою длину уже найденного пропуска:
    короткое «по проекту нет» не делает из длинного пропуска два незаметных."""
    total = 0.0
    for contour in contours:
        covered = merged(
            piece for line in lines for piece in _along(contour, line, links, aside, EXTEND_MM)
        )
        whole = merged((span.start, span.end) for span in contour.track.spans)
        found = [gap for gap in gaps(whole, covered) if gap[1] - gap[0] > least]
        if found and absent:
            closed = merged(
                piece
                for line in absent
                for piece in _along(contour, line, links, ABSENT_ASIDE_MM, 0.0)
            )
            found = [gap for gap in gaps(found, closed) if gap[1] - gap[0] > LINE_OVERLAP_MM]
        total += sum(end - start for start, end in found)
    return total


def _common(first: Sequence[Interval], second: Sequence[Interval]) -> list[Interval]:
    pairs = [(max(a, c), min(b, d)) for a, b in first for c, d in second]
    return merged((start, end) for start, end in pairs if end > start)


def _conflicts(
    contours: Sequence[Placed],
    lines: Sequence[Place],
    absent: Sequence[Place],
    links: SheetLinks,
    aside: float,
    result: Coverage,
) -> None:
    """Контур закрыт и линией, и «по проекту нет». Допуски - те же, что у пропусков: стена может
    отступать от контура дальше, чем два участка одного места. Совпавшие линии - `parts_overlap`."""
    for contour in contours:
        disputed: list[Interval] = []
        for empty, empty_at in absent:
            closed = _along(contour, empty_at, links, ABSENT_ASIDE_MM, 0.0)
            shared = [
                (part.id, placed, common)
                for part, placed in lines
                if closed
                and (common := _common(closed, _along(contour, placed, links, aside, EXTEND_MM)))
                and not same_line(empty_at, placed, links)
            ]
            for start, end in merged(piece for _, _, common in shared for piece in common):
                near = [
                    (part_id, placed)
                    for part_id, placed, common in shared
                    if _common([(start, end)], common)
                ]
                if end - start > max(_least_mm(empty_at, placed, links) for _, placed in near):
                    disputed.append((start, end))
                    result.conflicts |= dict.fromkeys([empty.id, *(item[0] for item in near)])
        result.conflict_mm += sum(end - start for start, end in merged(disputed))


def _unlinked(lines: Sequence[Place], targets: set[int], links: SheetLinks) -> list[uuid.UUID]:
    """Части, чей лист не связан ни с одним листом тех, с кем их сравнивают."""
    return [
        part.id
        for part, placed in lines
        if targets
        and placed.group not in targets
        and not all(frozenset((placed.group, group)) in links.separate for group in targets)
    ]


def coverage(
    places: Sequence[Place], links: SheetLinks, scales: Mapping[SheetKey, SheetScale | None]
) -> Coverage:
    """`places` - части, которые не исключены. Часть без линии (нет масштаба, вся за стыком) ничего
    не закрывает, но проверку остальных не отменяет; «по проекту нет» закрывает только принятое."""
    result = Coverage()
    drawn = [
        (part, placed)
        for part, placed in places
        if placed.track.spans and (not part.absent or part.decision == "accepted")
    ]
    walls = [item for item in drawn if item[0].kind == "wall"]
    yards = [item for item in drawn if item[0].kind == "yard_wall"]
    edges = [item for item in drawn if item[0].kind == "edge"]
    slabs = [placed for part, placed in drawn if part.kind == "slab"]
    groups = {placed.group for placed in slabs}
    loose_walls = _unlinked(walls, groups, links)
    loose_edges = _unlinked(edges, groups, links)
    # Стене двора сверяться не с чем там, где стены под ней нет.
    below = {placed.group for part, placed in walls if not part.absent}
    loose_yards = _unlinked(yards, below, links)
    result.unlinked = dict.fromkeys([*loose_walls, *loose_edges, *loose_yards])
    contours = _contours(slabs, links, scales)
    checks = ((walls, WALL_ASIDE_MM, WALL_GAP_MM), (edges, EDGE_ASIDE_MM, EDGE_GAP_MM))
    found: list[float] = []
    for places_of, aside, least in checks:
        lines = [item for item in places_of if not item[0].absent]
        absent = [item for item in places_of if item[0].absent]
        _conflicts(contours, lines, absent, links, aside, result)
        real_at, absent_at = [at for _, at in lines], [at for _, at in absent]
        found.append(_gap(contours, real_at, absent_at, links, aside, least))
    # Несвязанный лист может закрывать пропуск: тогда сначала - связать листы.
    result.walls_gap_mm = 0.0 if loose_walls else found[0]
    result.edges_gap_mm = 0.0 if loose_edges else found[1]
    return result
