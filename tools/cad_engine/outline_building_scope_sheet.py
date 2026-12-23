"""Автономный поиск основной надписи и конкурирующих заголовков."""

import re
from itertools import pairwise

from outline_building_scope import Bounds, Plan, compare, inside, touches
from outline_building_scope_graphics import Segment

Text = tuple[Bounds, str]


def title_pages(texts: dict[int, str]) -> tuple[int, ...]:
    return tuple(
        n
        for n, s in texts.items()
        if all(
            re.search(pattern, s, re.IGNORECASE)
            for pattern in (
                r"\bпроектная\s+документация\b",
                r"\bраздел\s*№?\s*\d+",
                r"\bтом\s*№?\s*\d+",
            )
        )
    )


def stamp_box(text: list[Text], lines: list[Segment]) -> Bounds | None:
    """Границы таблицы по разделителю, поперечным линиям и полям стадии и листа."""

    def center(r: Bounds) -> tuple[float, float]:
        return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2

    fields = {
        s: [center(b) for b, t in text if t.strip().casefold() == s]
        for s in ("стадия", "лист", "листов")
    }
    if not all(fields.values()):
        return None
    verticals = {(x, min(y, v), max(y, v)) for (x, y), (u, v) in lines if x == u and y != v}
    horizontals = [(min(x, u), max(x, u), y) for (x, y), (u, v) in lines if y == v and x != u]
    boxes = set()
    for sx, sy in fields["стадия"]:
        for left, top, bottom in verticals:
            if not (left < sx and top < sy < bottom):
                continue
            crossings = [
                (end, y)
                for start, end, y in horizontals
                if start <= left + 0.25 and end > sx and top - 0.25 <= y <= bottom + 0.25
            ]
            for right in {end for end, _ in crossings}:
                ys = sorted({y for end, y in crossings if abs(end - right) <= 0.25})
                if len(ys) < 4 or abs(ys[0] - top) > 0.25:
                    continue
                bands = [(a, b) for a, b in pairwise(ys) if a < sy < b]
                if len(bands) != 1:
                    continue
                a, b = bands[0]
                if sum(t < a for t in ys) < 2:
                    continue
                if not any(
                    sx < lx < ux < right and a < ly < b and a < uy < b
                    for lx, ly in fields["лист"]
                    for ux, uy in fields["листов"]
                ):
                    continue
                boxes.add((left, top, right, bottom))
    return next(iter(boxes)) if len(boxes) == 1 else None


_TITLE = re.compile(r"\b(?:планы?|схема)\b", re.I)
_LEVEL = re.compile(r"[+−-]\s*\d+[.,]\d{3}\b")


def _below(a: Bounds, b: Bounds) -> bool:
    """Соседняя строка в той же колонке; единица расстояния — высота строки."""
    return (
        a[1] < b[1]
        and b[1] - a[3] <= max(a[3] - a[1], b[3] - b[1])
        and max(a[0], b[0]) < min(a[2], b[2])
    )


def _logical(rows: list[Text], start: int, stamp: Bounds | None) -> Text:
    box, s = rows[start]
    current = start
    while True:
        last = rows[current][0]
        below = [i for i, (b, _) in enumerate(rows) if _below(last, b)]
        if not below:
            break
        top = min(rows[i][0][1] for i in below)
        next_rows = [i for i in below if rows[i][0][1] == top]
        k = next_rows[0]
        b, t = rows[k]
        merged = (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
        if _LEVEL.search(s) and not any(
            re.search(r"[+−-]\s*\d|отм\b", rows[i][1], re.I) for i in below
        ):
            break
        if (
            len(next_rows) != 1
            or any(i != k and rows[i][0][1] < b[3] for i in below)
            or any(
                i != current and _below(other, b) and other[1] >= last[1]
                for i, (other, _) in enumerate(rows)
            )
            or (stamp and touches(merged, stamp))
        ):
            return merged, ""
        if _TITLE.search(t):
            break
        if not re.search(r"[+−-]\s*\d|отм\b", t, re.I) and not re.match(
            r"^\s*(?:на|этаж\w*|перекрыти\w*|конструкци\w*|расположения|отметк\w*)\b", t, re.I
        ):
            return merged, ""
        box, s, current = merged, f"{s} {t}", k
    return box, s


def headers(text: list[Text], stamp: Bounds | None) -> list[Text]:
    """Основные заголовки всего листа, включая частично распознанные строки."""
    result = []
    contents = any(re.search(r"\bсодержание\s+тома\b", s, re.IGNORECASE) for _, s in text)
    rows = [
        (b, s)
        for b, s in text
        if s.strip()
        and not (stamp and inside(b, stamp))
        and not (contents and re.search(r"[.…]{3,}\s*\d+\s*$", s))
    ]
    for i, (_, s) in enumerate(rows):
        for _ in _TITLE.finditer(s):
            result.append(_logical(rows, i, stamp))
    return result


def unique_view(
    text: list[Text],
    stamp: Bounds | None,
    frames: list[Bounds],
    excluded: tuple[Bounds, ...],
    expected: str,
) -> int | None:
    candidates = headers(text, stamp)
    if stamp is None or len(candidates) != 1:
        return None
    b, s = candidates[0]
    if (
        not s
        or len(_LEVEL.findall(s)) != 1
        or " ".join(s.split()) != " ".join(expected.split())
        or any(touches(b, e) for e in (*excluded, stamp))
    ):
        return None
    hits = [i for i, f in enumerate(frames) if inside(b, f)]
    return hits[0] if len(hits) == 1 else None


def unique_pair(
    plans: tuple[Plan, ...], page_titles: dict[int, list[Text]], level: int
) -> tuple[int, int] | None:
    """Сначала конкуренты по всему тому, включая страницы без готовых планов."""
    named = []
    for n, rows in page_titles.items():
        for _, s in rows:
            levels = [
                round(float("".join(t.split()).replace(",", ".").replace("−", "-")) * 1000)
                for t in _LEVEL.findall(s)
            ]
            if len(levels) != 1:
                return None
            if level in levels:
                named.append(n)
    candidates = [p for p in plans if p.elevation_mm == level]
    if (
        len(candidates) != 2
        or len(named) != 2
        or len(set(named)) != 2
        or set(named) != {p.page for p in candidates}
    ):
        return None
    if any(len(page_titles[n]) != 1 for n in named):
        return None
    a, b = sorted(candidates, key=lambda p: p.kind)
    return None if compare(a, b) else (a.page, b.page)
