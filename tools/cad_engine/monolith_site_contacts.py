"""Подтверждения для условного замыкания площадки. Только вариант просмотра."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from monolith_zones import _center
from shapely import union_all
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry

if TYPE_CHECKING:
    from cad_monolith.plan_evidence import Line, Rect
    from monolith_site import Patch


def _mm(mark: str) -> int:
    return int(mark.replace(",", "").replace(".", ""))


def section_marks(lines: list[Line], plan: Rect | None = None) -> dict[str, set[int]]:
    """Локальные отметки под заголовком сечения. Не смешивать соседние узлы."""
    headings = [
        (m[1], line)
        for line in lines
        if (not plan or not line.overlaps(plan))
        and (m := re.fullmatch(r"Сечение\s+([\w.]+)\s*[-–—]\s*\1", line.text, re.IGNORECASE))
    ]
    if not headings or len(headings) * len(lines) > 2_000_000:
        return {}
    found: dict[str, set[int]] = {}
    for line in lines:
        mark = line.z_mm
        if mark is None or (plan and line.overlaps(plan)):
            continue
        x, y = _center(line)
        candidates = []
        for name, heading in headings:
            u, v = _center(heading)
            height = heading.bounds[3] - heading.bounds[1]
            if abs(x - u) < height * 7 and 0 < y - v < height * 12:
                candidates.append(name)
        if len(candidates) == 1:
            found.setdefault(candidates[0], set()).add(mark)
    return {k: v for k, v in found.items() if sum(n == k for n, _ in headings) == 1}


def paired_detail(lines: list[Line], plan: Rect, bounds: Rect) -> str | None:
    """Парные ссылки на сечение по сторонам одной рамки, в координатах PDF."""
    left, top, right, bottom = bounds
    labels = [s for s in lines if s.inside(plan) and re.fullmatch(r"по \d+\.\d+", s.text)]
    if len(labels) > 512:
        return None
    pairs = []
    for label in labels:
        x, y = _center(label)
        if not (top < y < bottom and 0 < left - x < right - left):
            continue
        for other in labels:
            u, v = _center(other)
            if (
                other.text == label.text
                and abs(y - v) < 1
                and top < v < bottom
                and 0 < u - right < right - left
            ):
                pairs.append(label.text.split()[1])
                if len(pairs) > 1:
                    return None
    return pairs[0] if len(pairs) == 1 else None


def technical_islands(
    zones: list[Patch], verticals: list[BaseGeometry], sections: dict[str, set[int]], probe: dict
) -> None:
    """Отдельный остаток под штриховкой колонны может принадлежать местной заливке."""
    for rest in list(zones):
        if rest.source != "remainder_assumed" or not rest.thickness:
            continue
        islands = [rest.shape] if isinstance(rest.shape, Polygon) else list(rest.shape.geoms)
        if len(islands) * len(verticals) > 500_000:
            continue
        for island in islands:
            if not isinstance(island, Polygon) or island.interiors:
                continue
            matches = [
                g
                for g in verticals
                if g.intersects(island)
                and g.intersection(island).area >= 0.9 * max(g.area, island.area)
            ]
            if len(matches) != 1:
                continue
            band = island.buffer(0.25).difference(island)
            neighbors = [z for z in zones if z.source == "fill" and z.shape.intersects(band)]
            if len(neighbors) != 1:
                continue
            owner = neighbors[0]
            if (
                owner.top == rest.top
                or owner.thickness != rest.thickness
                or band.intersection(owner.shape).area < 0.6 * band.area
            ):
                continue
            names = [
                name
                for name, marks in sections.items()
                if marks == {owner.top, owner.top - rest.thickness}
            ]
            if len(names) != 1:
                continue
            rest.shape = rest.shape.difference(island)
            zones.append(replace(rest, shape=island, top=owner.top))
            note = (
                f"Под штриховкой опоры условно продолжена заливка {owner.top / 1000:+.3f} м "
                f"по сечению {names[0]} и записке."
            )
            if note not in probe["notes"]:
                probe["notes"].append(note)
    zones[:] = [z for z in zones if z.shape.area]


def foundation_depth(text: dict, top: int, labels: set[int], probe: dict) -> int | None:
    """Минимальная общая часть плиты. Не интерполируем приямки или границы утолщений."""
    levels = set()
    bottoms = set()
    schedule: set[int] = set()
    pages = set()
    for note in text["notes"]:
        q = note["quote"].casefold()
        if m := re.match(r"отметка верха фундаментных плит\s+([+-]\d+[.,]\d{3})\b", q):
            levels.add(_mm(m[1]))
        elif m := re.match(r"-\s*([+-]\d+[.,]\d{3}) .*для плиты толщиной (\d+)мм", q):
            if top - _mm(m[1]) != int(m[2]):
                return None
            bottoms.add(int(m[2]))
        elif m := re.match(r"толщина фундаментной плиты\s*[-–—]\s*([\d, и]+)мм", q):
            schedule.update(int(t) for t in re.findall(r"\d+", m[1]))
        else:
            continue
        pages.add(note["page"])
    if levels != {top} or not schedule or not schedule <= labels <= bottoms:
        return None
    thickness = min(schedule)
    sections = text["sections"]
    paired = set(sections.get(str(top), [])) & set(sections.get(str(top - thickness), []))
    if not paired or min(bottoms) != thickness:
        return None
    probe["pages"] = sorted(pages | paired | set(probe["pages"]))
    probe["notes"].append(
        f"ФП: в неразделённых зонах показан условный минимум {thickness} мм по плану, "
        "записке и разрезу. Местные утолщения, швы и приямки требуют сверки."
    )
    return thickness


def perimeter(walls: list[list[BaseGeometry]], text: dict) -> tuple[BaseGeometry, float] | None:
    """Наружное кольцо двух независимых планов, без использования внутренних стен."""
    widths = {
        int(m[1])
        for n in text["notes"]
        if (m := re.match(r"Наружная стена\s*[-–—]\s*толщина\s*(\d+)мм", n["quote"], re.IGNORECASE))
    }
    if len(widths) != 1 or len(walls) != 2:
        return None
    width = widths.pop() / 1000
    contours = []
    for items in walls:
        candidates = [
            p
            for p in items
            if isinstance(p, Polygon)
            and p.interiors
            and max(Polygon(h).area for h in p.interiors) > 0.9 * Polygon(p.exterior).area
            and 0.7 * width <= p.area / p.exterior.length <= 1.4 * width
        ]
        if len(candidates) != 1:
            return None
        contours.append(candidates[0])
    a, b = contours
    if a.exterior.hausdorff_distance(b.exterior) > 0.025:
        return None
    return union_all(contours), width


def align_edge(
    slab: BaseGeometry, boundary: tuple[BaseGeometry, float], mm_per_pt: float
) -> BaseGeometry:
    """Только наружная кромка в пределах линии PDF. Вырезы и острова не расширяем."""
    wall, width = boundary
    if not isinstance(wall, Polygon) or not isinstance(slab, Polygon):
        return slab
    tolerance = min(width * 0.55, mm_per_pt * 0.0025)
    if slab.exterior.hausdorff_distance(wall.exterior) > tolerance:
        return slab
    addition = Polygon(wall.exterior).difference(Polygon(slab.exterior))
    if addition.area > slab.area * 0.004 or addition.difference(wall).area > 1e-8:
        return slab
    result = slab.union(addition)
    if not isinstance(result, Polygon) or len(result.interiors) != len(slab.interiors):
        return slab
    return result


def technical_ceiling(
    row: dict, above: dict, levels: list[Patch], text: dict, probe: dict
) -> int | None:
    """Ближайшее основное перекрытие того же корпуса, не кровля стилобата."""
    grid = row.get("grid")
    key = row["slab_view"].split(".")[0]
    top = above["top_mm"]
    titles = text["titles"].get(key, [])
    if not grid or len(titles) != 1 or not re.search(rf"корпус\s+{re.escape(grid)}\b", titles[0]):
        return None
    if not text["sections"].get(str(top)):
        return None
    base = set()
    depths = set()
    pages = set()
    for note in text["notes"]:
        if note.get("grid") != grid:
            continue
        q = note["quote"].casefold().replace(",", ".")
        match = re.search(r"-\s*(\d+)мм\s*[|; ]*$", q)
        if not match:
            continue
        thickness = int(match[1])
        if "плита технического подполья на отм" in q and f"{row['top_mm'] / 1000:+.3f}" in q:
            base.add(thickness)
        elif (
            re.search(r"плита в уровне \+?2го этажа", q) and f"{top / 1000:+.3f}" in q
        ) or re.search(r"плиты перекрытия с \+?2го по", q):
            depths.add(thickness)
        else:
            continue
        pages.add(note["page"])
    if base != {row["thickness_mm"]} or len(depths) != 1:
        return None
    thickness = depths.pop()
    if not any(z.top == top and z.thickness == thickness and z.source == "fill" for z in levels):
        return None
    probe["pages"] = sorted(
        set(probe["pages"])
        | pages
        | set(text["sections"][str(top)])
        | {int(above["slab_view"].split(".")[0])}
    )
    return top - thickness


def basement_depth(title: str, text: dict, top: int, zones: list[Patch], probe: dict) -> int | None:
    """Минимум для остатка обычного перекрытия, не для ступенчатого покрытия."""
    m = re.fullmatch(r"план плиты перекрытия над -(\d+)-?м этажом", title)
    if not m or not text["sections"].get(str(top)):
        return None
    sizes: set[int] = set()
    pages = set()
    for note in text["notes"]:
        q = note["quote"].casefold()
        if not re.search(rf"толщина плиты перекрытия над -{m[1]}-?м этажом", q):
            continue
        dims = re.search(r"-\s*([\d, и]+)мм\s*[;| ]*$", q)
        if not dims:
            return None
        sizes.update(int(s) for s in re.findall(r"\d+", dims[1]))
        pages.add(note["page"])
    if not sizes or sizes != {z.thickness for z in zones if z.top == top and z.source == "fill"}:
        return None
    probe["pages"] = sorted(pages | set(probe["pages"]))
    return min(sizes)
