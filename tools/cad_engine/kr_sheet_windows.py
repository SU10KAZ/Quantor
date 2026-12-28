"""Кандидаты рамок КР по заголовкам и просветам в векторном чертеже."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from itertools import pairwise
from statistics import median

import pymupdf
from pymupdf import Matrix, Rect

_TITLE = re.compile(
    r"^(?:опалубочный план\b|(?:схема расположени[яе]|план(?: расположения)?) "
    r"(?:вертикальн|горизонтальн|несущ|монолитн|железобетонн|сборн|конструкц|"
    r"элемент|фундамент|ростверк|сва[ий]|стен|колонн|пилон|диафрагм|плит|ж/б|"
    r"балок|балки|ригел|перекрыти|покрыти|лестниц|на отм\b))",
    re.IGNORECASE,
)


def _headings(page: pymupdf.Page) -> tuple[Matrix, list[Rect]]:
    # Направление строки задано до /Rotate. В системе заголовка план лежит
    # ниже него даже при повороте уже скомпонованного листа целиком.
    source = page.rect * page.derotation_matrix
    headings: list[tuple[str, Rect]] = []
    orientation = None
    matrix = Matrix(0)
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            raw = "".join(span["text"] for span in line["spans"])
            text = " ".join(raw.split()).casefold()
            if not _TITLE.match(text):
                continue
            dx, dy = line["dir"]
            angle = math.degrees(math.atan2(-dy, dx))
            turn = 90 * round(angle / 90)
            if abs(angle - turn) > 2:
                continue
            upright = Matrix(turn % 360)
            sheet = source * upright
            upright.e, upright.f = -sheet.x0, -sheet.y0
            box = Rect(line["bbox"]) * upright
            x = (box.x0 + box.x1) / (2 * sheet.width)
            y = (box.y0 + box.y1) / (2 * sheet.height)
            # В основной надписи заголовок часто повторяется целиком.
            if box.is_empty or y > 0.88 or (x > 0.55 and y > 0.75):
                continue
            if orientation is not None and orientation != turn % 360:
                return matrix, []
            orientation, matrix = turn % 360, upright
            if not any(
                text == other
                and (box & prev).get_area() > 0.9 * max(box.get_area(), prev.get_area())
                for other, prev in headings
            ):
                headings.append((text, box))
            if len(headings) > 64:
                return matrix, []
    return matrix, [box for _, box in headings]


def _marks(
    page: pymupdf.Page, matrix: Matrix, sheet: Rect, unit: float
) -> Iterator[Rect]:
    # Один путь PDF может охватывать сразу несколько планов. Проецируем
    # отдельные штрихи, в том числе линии нулевой высоты или ширины.
    for path in page.get_cdrawings():
        for item in path["items"]:
            if item[0] == "re":
                box = Rect(item[1])
            elif item[0] == "l":
                box = Rect(item[1], item[2]).normalize()
            elif item[0] in ("qu", "c"):
                xs, ys = zip(*(item[1] if item[0] == "qu" else item[1:]), strict=True)
                box = Rect(min(xs), min(ys), max(xs), max(ys))
            else:
                continue
            if max(box.width, box.height) < 0.12 * unit:
                continue
            r = box * matrix
            if not (
                0 <= r.x0 <= r.x1 <= sheet.width and 0 <= r.y0 <= r.y1 <= sheet.height
            ):
                continue
            # Рамка листа, в том числе собранная из четырёх отдельных линий.
            if r.width > 0.85 * sheet.width and (
                r.y0 < 0.06 * sheet.height or r.y1 > 0.94 * sheet.height
            ):
                continue
            if r.height > 0.85 * sheet.height and (
                r.x0 < 0.06 * sheet.width or r.x1 > 0.94 * sheet.width
            ):
                continue
            yield r


def _stamp(marks: list[Rect], sheet: Rect) -> Rect:
    """Верхняя и левая границы таблицы, примыкающей к правому нижнему углу."""
    w, h = sheet.width, sheet.height
    # Одной горизонтали недостаточно. От её начала до низа листа должна
    # идти граница таблицы, иначе это может быть часть нижнего плана.
    corners = {
        (round(r.x0), round(r.y0))
        for r in marks
        if r.y0 > 0.7 * h and r.y1 > 0.92 * h and r.height > 0.04 * h
    }
    left, top = w, h
    for r in marks:
        if (
            r.x0 > 0.45 * w
            and r.y0 > 0.7 * h
            and r.x1 > 0.93 * w
            and r.width > 0.12 * w
            and (round(r.x0), round(r.y0)) in corners
        ):
            left, top = min(left, r.x0), min(top, r.y0)
    return Rect(left, top, w, h)


def _bands(marks: list[Rect], axis: int, gap: float) -> Iterator[list[Rect]]:
    """Связные интервалы проекций с допуском на разрывы штрихов."""
    band: list[Rect] = []
    end = -math.inf
    for r in sorted(marks, key=lambda b: b[axis]):
        if band and r[axis] > end + gap:
            yield band
            band = []
        band.append(r)
        end = max(end, r[axis + 2])
    if band:
        yield band


def _bodies(marks: list[Rect], unit: float) -> Iterator[Rect]:
    # Сначала отделяем нижние примечания, которые могут склеить колонки.
    # Затем уточняем низ отдельно для каждого плана разной высоты.
    for strip in _bands(marks, 1, unit):
        for column in _bands(strip, 0, unit):
            for group in _bands(column, 1, unit):
                if len(group) < 4:
                    continue
                box = Rect(
                    min(r.x0 for r in group),
                    min(r.y0 for r in group),
                    max(r.x1 for r in group),
                    max(r.y1 for r in group),
                )
                if (
                    min(box.width, box.height) >= 3 * unit
                    and any(r.width >= unit for r in group)
                    and any(r.height >= unit for r in group)
                ):
                    yield box


def _row_boxes(row: list[Rect], bodies: list[Rect], unit: float) -> Iterator[Rect]:
    for title in row:
        center = (title.x0 + title.x1) / 2
        matches = [
            b
            for b in bodies
            if b.x0 <= center <= b.x1
            and title.y1 - unit / 2 <= b.y0 <= title.y1 + b.height
        ]
        if len(matches) != 1:
            continue
        body = matches[0]
        # При общей графике под двумя заголовками делить её догадкой нельзя.
        if any(t is not title and t.x0 < body.x1 and t.x1 > body.x0 for t in row):
            continue
        yield body | title


def _windows(
    headings: list[Rect], marks: list[Rect], sheet: Rect, unit: float
) -> Iterator[Rect]:
    stamp = _stamp(marks, sheet)
    marks = [r for r in marks if r.x0 < stamp.x0 or r.y0 < stamp.y0]
    rows = list(_bands(headings, 1, unit))
    pad = unit / 2
    tops = [max(0.0, min(t.y0 for t in row) - pad) for row in rows]
    tops.append(sheet.height)
    for i, row in enumerate(rows):
        top, bottom = tops[i], tops[i + 1]
        row.sort(key=lambda t: t.x0)
        if any(a.x1 >= b.x0 for a, b in pairwise(row)):
            continue
        strip = [r for r in marks if top <= r.y0 and r.y1 < bottom]
        boxes = list(_row_boxes(row, list(_bodies(strip, unit)), unit))
        if any(a.x1 >= b.x0 for a, b in pairwise(boxes)):
            continue
        edges = [0.0, *((a.x1 + b.x0) / 2 for a, b in pairwise(boxes)), sheet.width]
        for j, box in enumerate(boxes):
            window = Rect(
                max(edges[j], box.x0 - pad),
                max(top, box.y0 - pad),
                min(edges[j + 1], box.x1 + pad),
                min(bottom, box.y1 + pad),
            )
            if window.intersects(stamp):
                if box.y1 <= stamp.y0:
                    window.y1 = stamp.y0
                elif box.x1 <= stamp.x0:
                    window.x1 = stamp.x0
                else:
                    continue
            yield window


def detect(page: pymupdf.Page) -> list[list[float]]:
    """Рамки [x0, y0, x1, y1] в долях повёрнутого листа. Сетки и масштаб не проверяются."""
    matrix, headings = _headings(page)
    if not headings:
        return []
    sheet = page.rect * page.derotation_matrix * matrix
    unit = median(t.height for t in headings)
    marks = list(_marks(page, matrix, sheet, unit))
    visual = ~matrix * page.rotation_matrix
    w, h = page.rect.width, page.rect.height
    result = []
    for box in _windows(headings, marks, sheet, unit):
        r = (box * visual) & page.rect
        if not r.is_empty:
            result.append([r.x0 / w, r.y0 / h, r.x1 / w, r.y1 / h])
    return result
