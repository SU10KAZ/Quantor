"""Локальные серии составных осей. Кандидат паспорта, не калибровка масок."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, pairwise
from statistics import median
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.axes import Window

type Point = tuple[float, float]
type Segment = tuple[Point, Point]
_LABEL = re.compile(r"([А-ЯA-Z]{1,3}/?)([0-9]{1,3})([₀-₉]{1,3})")


@dataclass(frozen=True)
class Mark:
    label: str
    center: Point
    angle: float  # нормаль к радиальному штриху, градусы


@dataclass(frozen=True)
class Series:
    family: str
    suffix: str
    angle: float
    positions: dict[str, float]
    controls: list[tuple[float, float, int]]


def _dot(p: Point, angle: float) -> float:
    radians = math.radians(angle)
    return p[0] * math.cos(radians) + p[1] * math.sin(radians)


def _ray(center: Point, radius: float, segments: list[Segment]) -> float | None:
    directions = set()
    for a, b in segments:
        if abs(math.dist(a, center) - radius) > 0.3:
            continue
        x, y = b[0] - a[0], b[1] - a[1]
        u, v = a[0] - center[0], a[1] - center[1]
        if x * u + y * v > 0 and abs(x * v - y * u) < 0.25 * math.hypot(x, y):
            directions.add(math.degrees(math.atan2(-x, y)) % 180)
    return directions.pop() if len(directions) == 1 else None


type Control = tuple[float, float, int]


def _separate_tracks(
    tracks: dict[int, list[Control]], angle: float, segments: list[Segment]
) -> list[Control]:
    """Чужая цепочка может иметь те же середины пролётов, но другие засечки."""
    import monolith_axis_scale as engine

    active = {t: row for t, row in tracks.items() if len({s for s, _, _ in row}) >= 2}
    controls = sorted({c for row in active.values() for c in row})
    if len(active) < 2 or len({c[:2] for c in controls}) == len(controls):
        return controls

    # Не выбирать большинство чисел. Обе спорящие подписи должны иметь
    # собственный отрезок PDF, а его концы — однозначную принадлежность.
    spans: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for start, end in segments:
        x, y = _dot(start, angle + 90), _dot(end, angle + 90)
        if abs(x - y) > 0.3:
            continue
        lo, hi = sorted((_dot(start, angle), _dot(end, angle)))
        for t in active:
            if 1 <= abs(t - x) <= 9:
                spans[t].append((lo, hi))
    confirmed: dict[tuple[float, float], set[int]] = defaultdict(set)
    other: dict[Control, list[float]] = defaultdict(list)
    for t, row in active.items():
        for a, b, mm in row:
            candidates = [(u, v) for u, v in spans[t] if abs(u + v - a - b) <= 3]
            if len(candidates) != 1:
                other[a, b, mm].append(0)
                continue
            u, v = candidates[0]
            if max(abs(u - a), abs(v - b)) <= 0.4:
                confirmed[a, b].add(mm)
            elif min(abs(u - a), abs(v - b)) > 1.5 and v > u:
                other[a, b, mm].append(mm / (v - u))
            else:
                other[a, b, mm].append(0)
    if len(confirmed) < 2 or any(len(values) != 1 for values in confirmed.values()):
        return controls
    k = median(mm / (b - a) for (a, b), values in confirmed.items() for mm in values)
    return [
        (a, b, mm)
        for a, b, mm in controls
        if (a, b) not in confirmed
        or mm in confirmed[a, b]
        or any(abs(r / k - 1) > engine.REL_AGREE_TOL for r in other[a, b, mm])
    ]


def _series(
    marks: list[Mark],
    labels: list[tuple[Point, int]],
    segments: list[Segment] | None = None,
) -> list[Series]:
    groups: dict[tuple[str, str], list[tuple[int, Mark]]] = defaultdict(list)
    for mark in marks:
        if match := _LABEL.fullmatch(mark.label):
            groups[match[1], match[3]].append((int(match[2]), mark))
    result = []
    for (family, suffix), items in sorted(groups.items()):
        if not 3 <= len(items) <= 128 or len({i for i, _ in items}) != len(items):
            continue
        start = items[0][1].angle
        angles = [start + math.remainder(m.angle - start, 180) for _, m in items]
        if max(angles) - min(angles) > 0.35:
            continue
        angle = median(angles) % 180
        ordered = [m for _, m in sorted(items, key=lambda pair: pair[0])]
        coords = {m.label: round(_dot(m.center, angle), 3) for m in ordered}
        steps = [b - a for a, b in pairwise(coords.values())]
        if min(steps) < 5 and max(steps) > -5:
            continue
        # Подписи должны лежать в центре пролёта на общей цепочке у марок.
        tracks: dict[int, list[tuple[float, float, int]]] = defaultdict(list)
        for a, b in pairwise(ordered):
            lo, hi = sorted((coords[a.label], coords[b.label]))
            offset = _dot(a.center, angle + 90)
            for point, value in labels:
                track = _dot(point, angle + 90)
                if (
                    abs(track - offset) <= 85
                    and abs(_dot(point, angle) - (lo + hi) / 2) <= 1.5
                ):
                    tracks[round(track)].append((lo, hi, value))
        controls = _separate_tracks(tracks, angle, segments or [])
        result.append(Series(family, suffix, round(angle, 4), coords, controls))
    return result


def scale_candidate(series: list[Series], printed: list[int]) -> float | None:
    """Минимум два пролёта в двух направлениях. Противоречие отменяет кандидат."""
    import monolith_axis_scale as engine

    active = [s for s in series if s.controls]
    if not any(
        a.suffix == b.suffix and abs(math.remainder(a.angle - b.angle, 180)) >= 45
        for a, b in combinations(active, 2)
    ):
        return None
    ratios = [value / (b - a) for s in active for a, b, value in s.controls]
    k = median(ratios)
    if (
        not engine.MIN_K_MM_PER_PT <= k <= engine.MAX_K_MM_PER_PT
        or any(abs(r / k - 1) > engine.REL_AGREE_TOL for r in ratios)
        or any(
            engine._matches_printed(k * engine.PT_PER_INCH / engine.MM_PER_INCH, [d])
            is not True
            for d in printed
        )
    ):
        return None
    return round(k, 6)


def split_columns(
    page: pymupdf.Page, regions: list[tuple[int, list[float]]]
) -> list[tuple[int, list[float]]]:
    """Два вида в одной рамке OCR. Разделять только по двум независимым сеткам."""
    import pymupdf

    w, h = page.rect.width, page.rect.height
    result = []
    next_id = max((roi for roi, _ in regions), default=0) + 1
    titles = [
        (pymupdf.Rect(line["bbox"]) * page.rotation_matrix)
        for block in page.get_text("dict", flags=0)["blocks"]
        for line in block.get("lines", [])
        if re.match(
            r"^схема расположения плит[ыа]? перекрыти[яй] на отм\.",
            " ".join("".join(s["text"] for s in line["spans"]).split()),
            re.IGNORECASE,
        )
    ]
    for roi, bounds in regions:
        x, y, u, v = bounds
        mid = (x + u) / 2
        heads = sorted(
            (r.x0, r.x1, r.y0, r.height)
            for r in titles
            if x * w <= r.x0 < r.x1 <= u * w
            and y * h <= r.y0 < (y + (v - y) * 0.16) * h
        )
        if (
            len(heads) != 2
            or next_id + 1 > 64
            or not heads[0][1] < mid * w < heads[1][0]
            or abs(heads[0][2] - heads[1][2]) > min(t[3] for t in heads)
        ):
            result.append((roi, bounds))
            continue
        halves = [[x, y, mid, v], [mid, y, u, v]]
        windows: list[Window] = []
        for a, b, c, d in halves:
            r = pymupdf.Rect(a * w, b * h, c * w, d * h) * page.derotation_matrix
            windows.append((r.x0, r.y0, r.x1, r.y1))
        left, right = inspect(page, windows)
        if (
            not scale_candidate(left, [])
            or not scale_candidate(right, [])
            or {tuple(s.positions) for s in left} != {tuple(s.positions) for s in right}
        ):
            result.append((roi, bounds))
            continue
        result.extend([(next_id, halves[0]), (next_id + 1, halves[1])])
        next_id += 2
    return result


def headings(page: pymupdf.Page, windows: list[Window]) -> list[str | None]:
    """Заголовок над планом, включая перенесённый список отметок."""
    import pymupdf

    rotation = page.rotation_matrix
    windows_visual = [pymupdf.Rect(win) * rotation for win in windows]
    lines = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = " ".join("".join(s["text"] for s in line["spans"]).split())
            dx, dy = line["dir"]
            if text and dx * rotation.a + dy * rotation.c > 0.999:
                x, y, u, v = pymupdf.Rect(line["bbox"]) * rotation
                lines.append(((x + u) / 2, y, v - y, text))
    result: list[list[str]] = [[] for _ in windows]
    for x, y, h, title in lines:
        if not re.match(r"^схема расположени[яе]\b", title, re.IGNORECASE):
            continue
        indices = [
            i
            for i, (a, b, c, d) in enumerate(windows_visual)
            if a < x < c and b - 2 * h <= y <= b + (d - b) * 0.16
        ]
        if len(indices) != 1:
            continue
        for _ in range(5):
            if title.endswith(","):
                pattern = r"[+−-]\d{1,3}[.,]\d{3}[\d+−., и-]*"
            elif re.search(r"вертикальных.*этаж[еах]+$", title, re.IGNORECASE):
                pattern = r"отм\.\s*[+−-]\d{1,3}[.,]\d{3}.{0,120}"
            elif title.casefold().endswith(("плит", "вертикальных")):
                pattern = r"(?:покрытия|перекрыти[яй]|несущих|элементов)\b.{1,140}"
            else:
                break
            continuation = [
                (py, text)
                for px, py, height, text in lines
                if abs(px - x) <= 2 * h
                and 0.7 * h < py - y < 1.7 * h
                and abs(height - h) <= 0.2 * h
                and re.fullmatch(pattern, text, re.IGNORECASE)
            ]
            if len(continuation) != 1:
                break
            y, tail = continuation[0]
            title += " " + tail
        if len(title) <= 500:
            result[indices[0]].append(title)
    return [items[0] if len(items) == 1 else None for items in result]


def exclusive_columns(
    page: pymupdf.Page, regions: list[tuple[int, list[float]]], printed: list[int]
) -> list[tuple[int, list[float]]]:
    """Два плана вертикалей с пересечением рамок OCR и повторными именами осей."""
    if len(regions) != 2 or page.rotation:
        return regions
    (_, left), (key, right) = sorted(regions, key=lambda row: row[1][0])
    a, b, c, d = right
    if not (a < left[2] < (a + c) / 2 and b < left[1] < left[3] < d):
        return regions
    w, h = page.rect.width, page.rect.height
    full = (a * w, b * h, c * w, d * h)
    narrow = (left[2] * w, b * h, c * w, d * h)
    other = (left[0] * w, left[1] * h, left[2] * w, left[3] * h)
    titles = headings(page, [other, narrow])
    if not all("вертикальных" in (t or "").casefold() for t in titles):
        return regions
    original, isolated, neighbor = inspect(page, [full, narrow, other])
    if (
        scale_candidate(original, printed)
        or not scale_candidate(isolated, printed)
        or not scale_candidate(neighbor, printed)
    ):
        return regions
    return [
        (roi, [left[2], b, c, d] if roi == key else bounds) for roi, bounds in regions
    ]


def inspect(page: pymupdf.Page, windows: list[Window]) -> list[list[Series]]:
    """Один векторный проход на лист. Видами не обмениваемся даже одной меткой."""
    import pymupdf

    rings: list[tuple[Point, float]] = []
    segments: list[Segment] = []
    rays: dict[tuple[int, int], list[Segment]] = defaultdict(list)
    for path in page.get_cdrawings():
        items = path["items"]
        if path["type"] == "f" and len(items) == 1 and items[0][0] == "re":
            x, y, u, v = items[0][1]
            if 10 <= u - x <= 50 and abs((u - x) - (v - y)) < 0.3:
                rings.append((((x + u) / 2, (y + v) / 2), (u - x + v - y) / 4))
        elif path["type"] == "s" and path["width"] <= 0.45:
            for item in items:
                if item[0] != "l" or math.dist(item[1], item[2]) < 12:
                    continue
                segments.append((item[1], item[2]))
                for a, b in ((item[1], item[2]), (item[2], item[1])):
                    rays[math.floor(a[0] / 32), math.floor(a[1] / 32)].append((a, b))
    result = []
    for win in windows:
        clip = pymupdf.Rect(win)
        words = [
            (((x + u) / 2, (y + v) / 2), text)
            for x, y, u, v, text, *_ in page.get_text("words", clip=clip)
        ]
        names = [(p, t) for p, t in words if _LABEL.fullmatch(t)]
        labels = [
            (p, int(t))
            for p, t in words
            if re.fullmatch("[0-9]{3,6}", t) and 500 <= int(t) <= 200000
        ]
        marks = []
        if 3 <= len(names) <= 512 and len(labels) <= 4096 and len(rings) <= 4096:
            for center, radius in rings:
                if center not in clip:
                    continue
                near = [t for p, t in names if math.dist(p, center) <= radius * 0.45]
                if len(near) != 1:
                    continue
                x, y = (math.floor(q / 32) for q in center)
                local = [
                    (a, b)
                    for i in range(x - 1, x + 2)
                    for j in range(y - 1, y + 2)
                    for a, b in rays.get((i, j), ())
                    if a in clip and b in clip
                ]
                angle = _ray(center, radius, local)
                if angle is not None:
                    marks.append(Mark(near[0], center, angle))
        local_segments = [(a, b) for a, b in segments if a in clip and b in clip]
        result.append(_series(marks, labels, local_segments))
    return result
