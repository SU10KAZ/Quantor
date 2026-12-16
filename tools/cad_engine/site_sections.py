"""Локальные свидетели пробной сборки: штамп, строки разреза и марки плит."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import NotRequired, TypedDict

import pymupdf
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

type Word = tuple[float, float, str]
type Line = tuple[float, float, float, float, str]
_Z = re.compile(r"[+−-]\d{1,3}[.,]\d{3}")


class Stamp(TypedDict):
    code: str
    sheet: str


class Section(Stamp):
    target: int
    quote: str


class Supplement(TypedDict):
    view_sections: NotRequired[dict[str, str]]
    foreign: NotRequired[dict[str, dict[str, list[int]]]]
    sections: list[Section]
    slabs: dict[str, list[int]]
    walls: dict[str, list[int]]
    roofs: list[str]
    stamps: dict[str, Stamp]
    compatible: dict[str, float]
    special: dict[str, list[int]]


def _mm(text: str) -> int:
    return int(text.translate(str.maketrans("−", "-", ".,")))


def stamped(page: pymupdf.Page, expected: Stamp) -> bool:
    """Номер под «Лист» и шифр в одном правом нижнем штампе PDF."""
    words = [
        (pymupdf.Rect(w[:4]) * page.rotation_matrix, w[4])
        for w in page.get_text("words")
    ]
    corner = [
        (r, s)
        for r, s in words
        if r.x0 > page.rect.width * 0.75 and r.y0 > page.rect.height * 0.85
    ]
    codes = [r for r, s in corner if s == expected["code"]]
    numbers = [
        s
        for r, label in corner
        if label == "Лист"
        for a, s in corner
        if s.isdecimal()
        and r.y1 < a.y0 < r.y1 + 3 * r.height
        and r.x0 <= (a.x0 + a.x1) / 2 <= r.x1
        and any(c.x0 <= r.x0 <= c.x1 and c.y1 < r.y0 for c in codes)
    ]
    return numbers == [expected["sheet"]]


def _rows(
    lines: list[Line],
    confirmed: dict[int, int],
    dimensions: list[Word],
    chains: list[dict[str, int | float]],
) -> dict[int, set[int]]:
    """Без интерполяции: колонка должна совпасть с известными парами на трёх этажах."""
    marks = [(x, y, _mm(t)) for x, y, _, _, t in lines if _Z.fullmatch(t)]
    columns: dict[int, list[tuple[int, int, float, float, float]]] = defaultdict(list)
    for x, y, u, v, text in lines:
        m = re.fullmatch(r"([1-9]\d{0,2})\s+этаж", text, re.IGNORECASE)
        if not m:
            continue
        h = v - y
        nearby = [
            (z, b)
            for a, b, z in marks
            if 0 < a - u < 4 * h and -1.25 * h <= b - y <= 0.25 * h
        ]
        if len(nearby) == 1:
            z, b = nearby[0]
            columns[round(x / 8)].append((int(m[1]), z, x, b, h))
    result: dict[int, set[int]] = defaultdict(set)
    for rows in columns.values():
        mapping = {f: z for f, z, *_ in rows}
        if (
            len(mapping) != len(rows)
            or len(mapping.keys() & confirmed.keys()) < 3
            or any(
                mapping[f] != confirmed[f] for f in mapping.keys() & confirmed.keys()
            )
            or [mapping[f] for f in sorted(mapping)] != sorted(set(mapping.values()))
        ):
            continue
        for floor, mark, x, y, h in rows:
            result[floor].add(mark)
            if floor + 1 not in mapping:
                continue
            # Подписи соседних цепочек у отметки. Даже при точном совпадении
            # суммы с шагом это свидетельство разреза, а не толщина плана.
            step = mapping[floor + 1] - mark
            local = [
                (a, int(t))
                for a, b, t in dimensions
                if 0 < x - a < 10 * h and abs(b - y) < h
            ]
            pairs = [
                (a, depth, clear)
                for a, depth in local
                for b, clear in local
                if 0.4 * h < abs(a - b) < 1.5 * h
                and depth < clear
                and depth + clear == step
            ]
            if len(pairs) == 1:
                a, depth, clear = pairs[0]
                chains.append(
                    {
                        "floor": floor,
                        "x_pt": round(a, 2),
                        "mark_mm": mark,
                        "short_mm": depth,
                        "long_mm": clear,
                    }
                )
    return result


def section_levels(
    pdf: pymupdf.Document,
    sections: list[Section],
    known: dict[int, int],
    chains: dict[int, list[dict[str, int | float]]],
) -> dict[int, dict[int, set[int]]]:
    result = {}
    for section in sections:
        n = section["target"]
        if not 1 <= n <= len(pdf):
            raise ValueError("invalid_section")
        page = pdf[n - 1]
        if not stamped(page, section):
            continue
        lines: list[Line] = []
        dimensions: list[Word] = []
        for block in page.get_text("dict", flags=0)["blocks"]:
            for line in block.get("lines", []):
                title = " ".join("".join(s["text"] for s in line["spans"]).split())
                if line["dir"][0] >= 0.999:
                    lines.append((*line["bbox"], title))
                elif line["dir"][1] <= -0.999 and re.fullmatch(r"\d{2,5}", title):
                    dimensions.append((*line["bbox"][:2], title))
        if any(t == section["quote"] for *_, t in lines):
            chains[n] = []
            result[n] = _rows(lines, known, dimensions, chains[n])
    return result


def paired_depths(
    words: list[Word], polygon: BaseGeometry, rotation: int
) -> list[tuple[int, int]]:
    """Обе надписи одной марки должны лежать в самой заливке."""
    result = []
    levels = [(a, b, _mm(t)) for a, b, t in words if _Z.fullmatch(t)]
    for x, y, text in words:
        m = re.fullmatch(r"[tT]=([1-9]\d{1,3})", text)
        if not m or not polygon.covers(Point(x, y)):
            continue
        matching = []
        for a, b, z in levels:
            dx, dy = (y - b, a - x) if rotation == 90 else (a - x, b - y)
            if abs(dx) <= 3 and -18 <= dy <= -6 and polygon.covers(Point(a, b)):
                matching.append(z)
        if len(matching) == 1:
            result.append((matching[0], int(m[1])))
    return result
