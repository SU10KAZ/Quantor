"""Виды листа КР для счёта: заголовок, этажи, отметки плит, толщина каждой плиты с основанием.

Читается только напечатанное: крупный заголовок вида, столбец отметок у подписи толщины и то, что
движок записал о плитах. Не прочитано или прочитано двояко — пишется причина, число не подбирается.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Final

import pymupdf
from cad_monolith.elements import El
from cad_monolith.plan_evidence import Line
from monolith_line_sheets import depth_labels, slab_labels
from monolith_sheet_places import DISPUTED, centre_line, page_views
from shapely.geometry import Polygon

type Record = dict[str, Any]
type Box = tuple[float, float, float, float]

_HEAD: Final = re.compile(
    r"\bсхема\s+расположения\b|\bплан\s+несущих\s+конструкций\b", re.IGNORECASE
)
# Стальные конструкции монолитом не являются.
_STEEL: Final = re.compile(r"стальн|металлич", re.IGNORECASE)
_LEVELS_AT: Final = re.compile(r"\bотм\.?", re.IGNORECASE)
_LEVEL: Final = re.compile(r"(?<![\d.,])([+−–-]?)\s*(\d{1,3})[.,](\d{3})(?!\d)")
_FLOORS: Final = re.compile(
    r"(?<![\d.,+])([−–-]?\d{1,3}(?:\s*(?:,|и|[−–-])\s*\d{1,3})*)(?:\s*[−–-]\s*[а-я]{1,3})?\s+этаж",
    re.IGNORECASE,
)
# Под этими словами стоит несколько плит, даже если их число в записи не прочитано.
_PACK: Final = re.compile(
    r"\bэтаж(?:ей|и|ам|ах)\b|\bтипов[а-я]*\s+(?:[а-я]+\s+)?этаж"
    r"|\bс\s+[−–-]?\d+\S*\s+по\s+[−–-]?\d",
    re.IGNORECASE,
)
# Заголовок вида крупнее строки штампа вдвое.
_LARGE: Final = 1.5
# Заголовок стоит над рамкой вида или чуть ниже её верхнего края.
_ABOVE_PT: Final = 60.0
_SAME_MM: Final = 5
PLATES: Final = frozenset({"slab", "foundation"})


@dataclass(frozen=True)
class Heading:
    text: str
    bounds: Box


def headings(lines: Sequence[Line]) -> list[Heading]:
    """Крупные заголовки схем вместе с продолжением строкой ниже; строки штампа — мельче."""
    heads = [s for s in lines if _HEAD.search(s.text)]
    if not heads:
        return []
    size = max(s.bounds[3] - s.bounds[1] for s in heads)
    result: list[Heading] = []
    for head in heads:
        x, y, u, v = head.bounds
        high = v - y
        if high * _LARGE < size:
            continue
        text = head.text
        while True:
            below = [
                s
                for s in lines
                if s.text
                and abs((s.bounds[3] - s.bounds[1]) - high) <= 0.1 * high
                and 0.8 * high <= s.bounds[1] - y <= 1.8 * high
                and s.bounds[0] < u
                and s.bounds[2] > x
            ]
            if len(below) != 1 or _HEAD.search(below[0].text):
                break
            text = f"{text} {below[0].text}"
            _, y, _, v = below[0].bounds
        result.append(Heading(" ".join(text.split()), (x, head.bounds[1], u, v)))
    return result


def title_floors(text: str) -> list[int]:
    """«6-12 этажей», «13 и 14 этажей», «-2-го этажа». Две записи этажей — это не ответ."""
    found = list(_FLOORS.finditer(text))
    if len(found) != 1:
        return []
    raw = found[0][1].replace("−", "-").replace("–", "-")
    if span := re.fullmatch(r"(\d+)\s*-\s*(\d+)", raw):
        low, high = int(span[1]), int(span[2])
        return list(range(low, high + 1)) if 0 < low < high < low + 64 else []
    numbers = [int(n) for n in re.split(r"\s*(?:,|и)\s*", raw) if re.fullmatch(r"-?\d+", n)]
    steady = all(b == a + 1 for a, b in pairwise(numbers))
    if len(numbers) == 1 and _PACK.search(text):
        # «3-го и 4-го этажей»: прочитан один номер, а плит несколько.
        return []
    return numbers if numbers and steady and 0 not in numbers else []


def title_levels(text: str) -> tuple[list[int], bool]:
    """Отметки заголовка, мм, и признак сокращённой записи «…»."""
    at = _LEVELS_AT.search(text)
    tail = text[at.end() :] if at else ""
    marks = [
        (-1 if m[1] in ("-", "−", "–") else 1) * (int(m[2]) * 1000 + int(m[3]))
        for m in _LEVEL.finditer(tail)
    ]
    return list(dict.fromkeys(marks)), "..." in tail or "…" in tail


def level_column(lines: Sequence[Line], label: Line) -> list[int]:
    """Столбец отметок над подписью толщины, снизу вверх по зданию: по одной на плиту пачки."""
    x, y, u, v = label.bounds
    high = v - y
    marks = [
        (y - s.bounds[1], (s.bounds[0] + s.bounds[2] - x - u) / 2, s.z_mm)
        for s in lines
        if s.z_mm is not None and s.bounds[1] < y
    ]
    near = sorted(m for m in marks if m[0] <= 2 * high and abs(m[1]) <= 4.5 * high)
    if not near:
        return []
    column, shift = [near[0]], near[0][1]
    for mark in sorted(m for m in marks if abs(m[1] - shift) <= 0.3 * high):
        gap = mark[0] - column[-1][0]
        if gap > 1.6 * high:
            break
        if gap > 0:
            column.append(mark)
    values = [z for _, _, z in column if z is not None]
    if all(a < b for a, b in pairwise(values)):
        return values
    return values[::-1] if all(a > b for a, b in pairwise(values)) else []


def _tops(
    text: str, main_top: int | None, columns: Sequence[list[int]]
) -> tuple[dict[str, Any], str | None]:
    """Отметки плит вида и основание. Пачке этажей нужна отметка каждой плиты."""
    floors = title_floors(text)
    levels, short = title_levels(text)
    column = columns[0] if columns and all(c == columns[0] for c in columns) else []
    ends = not levels or not column or (column[0], column[-1]) == (min(levels), max(levels))
    several = len(floors) > 1 or (
        bool(floors) and bool(re.search(r"\bи\s+тех", text, re.IGNORECASE))
    )
    unread = not floors and bool(_FLOORS.search(text) or _PACK.search(text))
    if several or unread:
        if len(levels) == len(floors) > 1 and not short and sorted(levels) == levels:
            return {"tops_mm": levels, "source": "title"}, None
        # Отметок меньше, чем плит в заголовке: столбец неполный, лишние (техэтаж) — считаются.
        if len(column) > 1 and ends and len(column) >= max(len(floors), len(levels)):
            return {"tops_mm": column, "source": "label_column"}, None
        return {"tops_mm": [], "source": None}, "pack_levels_unread"
    if main_top is not None:
        # Плита внутри здания одна: её отметку подтверждает подпись, а не только заголовок.
        return {"tops_mm": [main_top], "source": "label"}, None
    if len(levels) == 1:
        return {"tops_mm": levels, "source": "title"}, None
    return {"tops_mm": [], "source": None}, "ambiguous_levels" if levels else "no_level"


def _visual(page: pymupdf.Page, elements: Iterable[Record]) -> Box | None:
    points = [
        pymupdf.Point(p) * page.rotation_matrix
        for e in elements
        if e["class"] != "review"
        for rings in e["polygons_pt"]
        for p in rings[0]
    ]
    if not points:
        return None
    xs, ys = [p.x for p in points], [p.y for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _owned(heads: Sequence[Heading], area: Box | None, *, framed: bool) -> list[Heading]:
    """Заголовки вида: внутри его рамки, а без рамки — ближайший над маской."""
    if area is None:
        return list(heads)
    x, y, u, v = area
    if framed:
        return [
            h
            for h in heads
            if x <= (h.bounds[0] + h.bounds[2]) / 2 <= u and y - _ABOVE_PT <= h.bounds[1] <= v
        ]
    over = [h for h in heads if h.bounds[1] < (y + v) / 2 and h.bounds[0] < u and h.bounds[2] > x]
    return [max(over, key=lambda h: h.bounds[1])] if over else []


def _evidence(record: Record, roi: int | None, elements: Sequence[Record]) -> dict[str, Record]:
    """Толщины плит, записанные движком, по именам элементов листа."""
    diag = record["diagnostics"]
    if diag.get("plates"):
        return dict(diag["plates"])
    profiles = diag.get("view_profiles") or {}
    name = str(roi) if roi is not None else next(iter(profiles), "") if len(profiles) == 1 else ""
    profile = profiles.get(name) or {}
    if named := (profile.get("log") or {}).get("plates"):
        return {f"{name}-{key}": row for key, row in named.items()}
    rows = (profile.get("parts") or {}).get("plates") or []
    slabs = {e["details"].get("index"): e["id"] for e in elements if e["class"] in PLATES}
    return {slabs[i]: row for i, row in enumerate(rows) if i in slabs}


def _contours(elements: Sequence[Record]) -> list[El]:
    found: list[El] = []
    for e in elements:
        if e["class"] in PLATES:
            found += [El(e["id"], e["class"], Polygon(r[0])) for r in e["polygons_pt"]]
        elif e["class"] == "review" and e["details"].get("reason") == DISPUTED:
            lines = [centre_line(band) for band in e["polygons_pt"]]
            found += [El(e["id"], "review", line) for line in lines if line is not None]
    return found


def _view(
    page: pymupdf.Page,
    lines: Sequence[Line],
    record: Record,
    roi: int | None,
    elements: Sequence[Record],
    heads: Sequence[Heading],
) -> Record:
    contours = _contours(elements)
    evidence = _evidence(record, roi, elements)
    labels = slab_labels(page, lines, contours)
    plates: dict[str, Record] = {}
    for contour in contours:
        row = {k: v for k, v in (evidence.get(contour.id) or {}).items() if k != "labels"}
        if contour.cls == "review":
            # Край не подтверждён: плиту в объём не берём, но толщина нужна вертикалям под ней.
            own = [t for t in labels if t["slab"] == contour.id]
            values = {t["thickness_mm"] for t in own}
            tops = {t["top_mm"] for t in own}
            row = {
                "mm": values.pop() if len(values) == 1 else None,
                "top_mm": tops.pop() if len(tops) == 1 else None,
                "confirmed": False,
            }
        plates[contour.id] = row or {
            "mm": None,
            "top_mm": None,
            "reason": "no_evidence",
        }
    built = [c for c in contours if c.cls != "review"] or contours
    main = max(built, key=lambda c: c.geom.area).id if built else None
    mm = plates[main]["mm"] if main else None
    named = {tuple(t["bounds_pt"]) for t in labels if t["slab"] == main and t["thickness_mm"] == mm}
    stacks = [(line, depth, level_column(lines, line)) for line, depth, _ in depth_labels(lines)]
    text = heads[0].text if len(heads) == 1 else None
    pack = len(title_floors(text or ""))
    # Подпись вне контура толщины не даёт, но её столбец может назвать все отметки пачки.
    columns = [c for line, _, c in stacks if line.bounds in named and c] or [
        c for _, _, c in stacks if len(c) == pack > 1
    ]
    view: Record = {"roi": roi, "title": text, "main": main, "plates": plates}
    if text is None:
        reason = "ambiguous_title" if heads else "no_title"
        return {**view, "floors": [], "tops_mm": [], "source": None, "reason": reason}
    levels, why = _tops(text, plates[main]["top_mm"] if main else None, columns)
    floors = title_floors(text)
    view |= {"floors": floors, "title_mm": title_levels(text)[0], **levels}
    if why:
        view["reason"] = why
    if floors and len(levels["tops_mm"]) not in (0, len(floors)):
        view["note"] = "count_differs"
    elif (
        levels["tops_mm"]
        and view["title_mm"]
        and not any(abs(levels["tops_mm"][0] - z) <= _SAME_MM for z in view["title_mm"])
    ):
        view["note"] = "title_differs"
    elif (
        levels["source"] == "label"
        and len(view["title_mm"]) > 1
        and not re.search("этаж", text, re.IGNORECASE)
    ):
        # Уступ той же плиты или другая плита — по листу не видно: посчитана одна, это названо.
        view["note"] = "title_levels_left"
    if main and mm is None:
        # Подпись на отметке заголовка стоит не внутри плиты или спорит с другой: только справка.
        tops = levels["tops_mm"]
        near = {d for _, d, top in depth_labels(lines) if top is not None and top in tops}
        near |= {d for _, d, column in stacks if len(column) > 1 and column == tops}
        if len(near) == 1:
            plates[main]["candidate_mm"] = near.pop()
    for row in plates.values():
        # Плита без своей подписи рядом с подписанной: толщина соседки — только справка.
        if mm is not None and row.get("reason") == "no_label":
            row["candidate_mm"] = mm
    return view


def plan_views(page: pymupdf.Page, lines: Sequence[Line], record: Record) -> Record:
    """Виды листа с масками и заголовки схем, у которых масок нет."""
    heads = headings(lines)
    title = str(record["sheet"].get("title") or "")
    if not heads and _HEAD.search(title):
        heads = [Heading(" ".join(title.split()), (0, 0, 0, 0))]
    w, h = page.rect.width, page.rect.height
    regions = {
        int(r["roi"]): r["bounds_norm"]
        for r in record["diagnostics"].get("region_candidates") or []
    }
    views: list[Record] = []
    used: list[Heading] = []
    for roi, _, _, elements in page_views(record, framed=True):
        rows = [dict(e) for e in elements]
        if roi is None or len(regions) < 2:
            own = _owned(heads, _visual(page, rows), framed=False)
        else:
            b = regions[roi]
            area = (b[0] * w, b[1] * h, b[2] * w, b[3] * h)
            own = _owned(heads, area, framed=True)
        used += own
        if any(e["class"] != "review" for e in rows) or _contours(rows):
            views.append(_view(page, lines, record, roi, rows, own))
    rest = [h.text for h in heads if h not in used and not _STEEL.search(h.text)]
    skipped = [h.text for h in used if h.text not in {v["title"] for v in views}]
    missing = list(dict.fromkeys([*rest, *(t for t in skipped if not _STEEL.search(t))]))
    return {"views": views, **({"without_masks": missing} if missing else {})}
