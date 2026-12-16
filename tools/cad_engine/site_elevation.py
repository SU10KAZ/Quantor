"""Контроль Z по исходным разрезам. Без переноса плана на неизвестную линию сечения."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from statistics import median
from typing import TypedDict

import numpy as np
import pymupdf
from site_ortho import Delta, Rect, Render
from site_sections import _mm


class Storey(TypedDict):
    top_mm: int
    thickness_mm: int | None
    vertical_top_mm: int | None
    slab_view: str
    vertical_view: str | None
    label: str


@dataclass(frozen=True)
class Mark:
    z: int
    x: float
    y: float
    h: float


def lines(page: pymupdf.Page) -> list[tuple[str, Rect]]:
    return [
        (
            " ".join("".join(s["text"] for s in line["spans"]).split()),
            tuple(pymupdf.Rect(line["bbox"]) * page.rotation_matrix),
        )
        for block in page.get_text("dict", flags=0)["blocks"]
        for line in block.get("lines", [])
    ]


def marks(page: pymupdf.Page) -> list[Mark]:
    result = []
    for x, y, a, b, text, *_ in page.get_text("words"):
        if re.fullmatch(r"[+−-]\d{1,3}[.,]\d{3}", text):
            rect = pymupdf.Rect(x, y, a, b) * page.rotation_matrix
            if rect.width > rect.height > 0:
                result.append(Mark(_mm(text), rect.x0, rect.y0, rect.height))
    return result


def _axis(points: list[tuple[int, float]]) -> tuple[float, float] | None:
    """Устойчивая линейная привязка для показа по PDF, без данных сцены."""
    slopes = [
        (a - b) / (v - u)
        for (u, a), (v, b) in combinations(points, 2)
        if abs(u - v) >= 3000 and (a - b) * (v - u) > 0
    ]
    if not slopes:
        return None
    slope = median(slopes)
    if not math.isfinite(slope) or slope <= 0:
        return None
    return median(y + slope * z for z, y in points), slope


@dataclass(frozen=True)
class Profile:
    left: float
    right: float
    origin: float
    slope: float
    anchors: dict[int, float]
    strokes: list[float]
    floors: dict[int, int]

    def y(self, z: int) -> float:
        return self.origin - z * self.slope

    def region(self, z: int) -> Rect:
        return self.left, self.y(z) - 25, self.right, self.y(z) + 25

    def check(self, row: Storey) -> list[Delta]:
        top, depth = row["top_mm"], row["thickness_mm"]
        floor = re.search(r"\bэтаж\s+(\d+)$", row["label"], re.IGNORECASE)
        number = int(floor[1]) if floor else None
        expected = self.floors.get(number) if number else None
        if expected is not None and top != expected:
            return [
                Delta(
                    "section_top",
                    self.region(expected),
                    f"Разрез: {expected} мм; модель: {top} мм",
                    {
                        "expected": expected,
                        "observed": top,
                        "delta": top - expected,
                        "unit": "mm",
                    },
                )
            ]
        if top not in self.anchors:
            return [
                Delta("unmarked_z", self.region(top), f"Нет опорной марки {top} мм")
            ]
        result = []
        if depth and depth * self.slope >= 2.2:
            bottom = self.y(top - depth)
            if not any(abs(b - bottom) <= 1.0 for b in self.strokes):
                result.append(
                    Delta(
                        "section_bottom",
                        self.region(top),
                        f"Нет длинного штриха у низа {top - depth} мм (±1 pt)",
                        {
                            "nearest": round(
                                min(abs(b - bottom) for b in self.strokes), 3
                            ),
                            "unit": "pt",
                        }
                        if self.strokes
                        else None,
                    )
                )
        return result


def _profile(
    render: Render,
    group: list[Mark],
    labels: list[tuple[str, Rect]],
    side: int,
) -> Profile | None:
    x, h = median(m.x for m in group), median(m.h for m in group)
    rate = render.rate
    u, v = sorted((x + side * h * 2, x + side * h * 25))
    left = max(0, round(u * rate) - render.area.x0)
    right = min(render.area.width, round(v * rate) - render.area.x0)
    if right - left < rate * 9 * h:
        return None
    # Однородная тёмная заливка не задаёт высотную привязку.
    strip = render.gray[:, left:right].astype(np.int16)
    strength = (np.abs(np.diff(strip, axis=0, prepend=strip[:1])) >= 12).mean(axis=1)
    strokes = [
        (float(i) + render.area.y0 + 0.5) / rate
        for i in np.flatnonzero(strength >= 0.23)
    ]
    controls = []
    for mark in group:
        lo = max(0, int((mark.y + 1.1 * h) * rate) - render.area.y0)
        hi = int((mark.y + 3.25 * h) * rate) - render.area.y0
        local = strength[lo:hi]
        if local.size == 0 or local.max() < 0.34:
            continue
        pos = int(np.flatnonzero(local >= max(0.3, 0.72 * local.max()))[0])
        controls.append((mark.z, (render.area.y0 + lo + pos + 0.5) / rate))
    if len(controls) < 3 or len(dict(controls)) != len(controls):
        return None
    fitted = _axis(controls)
    if not fitted:
        return None
    origin, slope = fitted
    anchors = {z: y for z, y in controls if abs(origin - z * slope - y) <= 1.0}
    if len(anchors) < max(3, len(controls) * 0.65):
        return None
    floor_marks: dict[int, set[int]] = defaultdict(set)
    for text, (a, b, c, d) in labels:
        match = re.fullmatch(r"(\d{1,3})\s+этаж", text, re.IGNORECASE)
        if not match or not u - 3 * h < (a + c) / 2 < v + 3 * h:
            continue
        values = [z for z, y in anchors.items() if abs(d - y) <= 0.7 * (d - b)]
        if len(values) == 1:
            floor_marks[int(match[1])].add(values[0])
    return Profile(
        (render.area.x0 + left) / rate,
        (render.area.x0 + right) / rate,
        origin,
        slope,
        anchors,
        strokes,
        {n: next(iter(z)) for n, z in floor_marks.items() if len(z) == 1},
    )


def profiles(page: pymupdf.Page, known: set[int]) -> list[Profile]:
    """Три отдельные отметки связывают столбец с нужной сеткой.

    Калибровка только по подписям и горизонтальным штрихам разреза;
    координаты и толщины из сцены для неё не используются.
    """
    columns: list[list[Mark]] = []
    for mark in sorted(marks(page), key=lambda m: m.x):
        if not columns or mark.x - columns[-1][0].x > 1.8 * mark.h:
            columns.append([])
        columns[-1].append(mark)
    labels = lines(page)
    result = []
    for group in columns:
        if not 3 <= len(group) <= 250 or len({m.z for m in group} & known) < 3:
            continue
        x, h = median(m.x for m in group), median(m.h for m in group)
        crop = (
            x - 26 * h,
            min(m.y for m in group),
            x + 26 * h,
            max(m.y for m in group) + 5 * h,
        )
        render = Render.read(page, crop)
        candidates = [
            p
            for side in (-1, 1)
            if (p := _profile(render, group, labels, side))
            and len(known & p.anchors.keys()) >= 3
        ]
        if candidates:
            result.append(
                max(candidates, key=lambda p: (len(p.floors), len(p.anchors)))
            )
    return result
