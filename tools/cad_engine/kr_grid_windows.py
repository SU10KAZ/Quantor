"""Уточнение границ по рядам составных марок и подписи обзорной схемы."""

import re
from collections import defaultdict

import pymupdf
from kr_plan_gutters import detect as gutters
from kr_plan_gutters import headings

_MARK = re.compile(
    r"(?:(?:[А-Я]|\d{1,2})[а-я](?:/\d{1,2})?|\d{1,2}[/\.](?:[А-Я]|\d{1,2}))"
)


def evidence(page):
    marks = []
    insets = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            s = " ".join("".join(i["text"] for i in line["spans"]).split())
            r = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            x, y = (
                (r.x0 + r.x1) / 2 / page.rect.width,
                (r.y0 + r.y1) / 2 / page.rect.height,
            )
            if re.match("компоновочная схема", s, re.IGNORECASE):
                insets.append((x, r.y0 / page.rect.height, r.width / page.rect.width))
            if _MARK.fullmatch(s):
                marks.append((x, y, s))
    return marks, insets


def tighten(box, marks, insets):
    l, t, r, b = box
    for x, y, w in insets:
        if l < x < r and y < b and y >= t - 0.15:
            if y > t + 0.36 * (b - t):
                b = min(b, y - 0.005)
            elif x > l + 0.63 * (r - l):
                r = min(r, x - w * 1.08)
    xs = defaultdict(list)
    ys = defaultdict(list)
    for x, y, label in marks:
        if l < x < r and t < y < b:
            xs[round(x, 2)].append((x, y, label))
            ys[round(y, 2)].append((x, y, label))
    rows = [
        row
        for row in ys.values()
        if len({p[2] for p in row}) >= 3
        and max(p[0] for p in row) - min(p[0] for p in row) > 0.24 * (r - l)
    ]
    cols = [
        col
        for col in xs.values()
        if len({p[2] for p in col}) >= 3
        and max(p[1] for p in col) - min(p[1] for p in col) > 0.23 * (b - t)
    ]
    if rows and cols:
        pts = [p for track in rows + cols for p in track]
        bottom = max(p[1] for p in pts)
        right = max(p[0] for p in pts)
        if bottom > t + 0.45 * (b - t):
            b = min(b, bottom + 0.055)
        if right > l + 0.53 * (r - l):
            r = min(r, right + 0.062)
    return [l, t, r, b]


def detect(page):
    boxes = gutters(page)
    if not boxes and len(headings(page)) == 1:
        boxes = [[0.01, 0.003, 0.996, 0.99]]
    if not boxes:
        return []
    marks, insets = evidence(page)
    return [tighten(b, marks, insets) for b in boxes]
