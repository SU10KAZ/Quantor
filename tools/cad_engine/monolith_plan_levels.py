"""Виды листа КР для счёта: заголовок, этажи, отметки плит, толщина каждой плиты с основанием.

Читается только напечатанное: крупный заголовок вида, столбец отметок у подписи толщины и то, что
движок записал о плитах. Не прочитано или прочитано двояко — пишется причина, число не подбирается.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Any, Final

import pymupdf
from cad_monolith.elements import El
from cad_monolith.plan_evidence import Line, Tag, slab_tags
from monolith_line_sheets import depth_labels, slab_labels
from monolith_sheet_places import DISPUTED, centre_line, page_views
from shapely import union_all
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

type Record = dict[str, Any]
type Box = tuple[float, float, float, float]
# Строка чтения и её буквы: левый край, правый край, знак.
type Letters = list[tuple[Box, list[tuple[float, float, str]]]]

# С этих слов начинается новая схема, даже если строка стоит сразу под другой.
_SCHEME: Final = re.compile(
    r"\bсхема\s+расположения\b|\bплан\s+несущих\s+конструкций\b", re.IGNORECASE
)
_HEAD: Final = re.compile(
    # «План платы» — опечатка в напечатанных заголовках, лист при этом обычный.
    _SCHEME.pattern
    + r"|\bплан\s+(?:фундаментной\s+)?пл[иа]ты\b|\bсхема\s+вертикальных\s+элементов\b",
    re.IGNORECASE,
)
# Повтор `_CONTENTS_TITLE` из cad_monolith.pipeline: открытой функции у движка нет.
_CONTINUED: Final = r"(?:\s*\((?:начало|продолжение|окончание)\))"
_CONTENTS: Final = re.compile(
    r"^Содержание(?:\s+(?:тома|раздела|подраздела|части|книги|альбома|комплекта)"
    rf"(?:\s+№?\s*[\w.-]{{1,12}}){{0,2}}{_CONTINUED}?|{_CONTINUED})$",
    re.IGNORECASE,
)
# Стальные конструкции монолитом не являются.
_STEEL: Final = re.compile(r"стальн|металлич", re.IGNORECASE)
_LEVELS_AT: Final = re.compile(r"\bотм\.?", re.IGNORECASE)
_LEVEL: Final = re.compile(r"(?<![\d.,])([+−–-]?)\s*(\d{1,3})[.,](\d{3})(?!\d)")
_FLOORS: Final = re.compile(
    # «4-7-го» и «4-7го»: дефис перед окончанием печатают не всегда.
    r"(?<![\d.,+])([−–-]?\d{1,3}(?:\s*(?:,|и|[−–-])\s*\d{1,3})*)"
    r"(?:(?:\s*[−–-]\s*)?[а-я]{1,3})?\s+этаж",
    re.IGNORECASE,
)
# Номер этажа со знаком: «+4-го». Отметки «+13.050» и «+13 050» номером не являются.
_NUMBER: Final = r"[+−–-]?\d{1,3}(?![.,]?\d|\s\d{3})(?:\s*[−–-]\s*[а-я]{1,3}\b)?"
_SIGNED: Final = re.compile(
    rf"(?<![\d.,])({_NUMBER}(?:\s*(?:,|\bи\b|\bпо\b|[−–-])\s*{_NUMBER})*)\s+этаж",
    re.IGNORECASE,
)
_ORDINAL: Final = re.compile(r"[+−–-]\d{1,3}[−–-][а-я]{1,3}\b", re.IGNORECASE)
# Под этими словами стоит несколько плит, даже если их число в записи не прочитано.
_PACK: Final = re.compile(
    r"\bэтаж(?:ей|и|ам|ах)\b|\bтипов[а-я]*\s+(?:[а-я]+\s+)?этаж"
    r"|\bс\s+[+−–-]?\d+\S*\s+по\s+[+−–-]?\d",
    re.IGNORECASE,
)
# Две схемы в одном наименовании: «План … 7-го этажа. План плиты покрытия».
_PLAN: Final = re.compile(r"\bплан\b|\bсхема\s+расположения\b", re.IGNORECASE)
# Заголовок вида крупнее строки штампа вдвое.
_LARGE: Final = 1.5
# Заголовок стоит над рамкой вида или чуть ниже её верхнего края.
_ABOVE_PT: Final = 60.0
# С этих слов начинается и порванный заголовок, когда схему по первому куску ещё не узнать.
_START: Final = re.compile(r"(?:план|схема)\b", re.IGNORECASE)
# Крупная надпись с этими словами — заголовок чертежа, с чего бы она ни начиналась.
_NAMING: Final = re.compile(r"этаж|\bотм\b", re.IGNORECASE)
# Плита без номера этажа. В заголовке нет ни номера, ни этих слов — прочитан он не весь.
_UNNUMBERED: Final = re.compile(
    r"\b(?:тех|кровл|покрыт|фундамент|подвал|паркинг|цокол|стилобат|антресол)|стоянк",
    re.IGNORECASE,
)
_SAME_MM: Final = 5
# Уступы плит одного этажа ниже половины этажа; больше — на листе планы разных этажей.
_STEP_MM: Final = 1500
# Подпись, которую заголовок не подтвердил, говорит о виде, если её плиты занимают его половину.
_COVER: Final = 0.5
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
    found: list[tuple[Line, Heading]] = []
    tails: list[Line] = []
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
            if len(below) != 1 or _SCHEME.search(below[0].text):
                break
            tails += below
            text = f"{text} {below[0].text}"
            _, y, _, v = below[0].bounds
        found.append((head, Heading(" ".join(text.split()), (x, head.bounds[1], u, v))))
    # Строка, продолжившая заголовок выше, своего заголовка не даёт.
    return [heading for head, heading in found if head not in tails]


def _same_row(a: Line, b: Line) -> bool:
    """Одна строка и один кегль."""
    step = 0.1 * (a.bounds[3] - a.bounds[1])
    return abs(a.bounds[1] - b.bounds[1]) <= step and abs(a.bounds[3] - b.bounds[3]) <= step


def _pieces(lines: Sequence[Line], first: Line) -> list[Line]:
    """Куски той же строки, стоящие внахлёст или через пробел, но не чужой текст дальше."""
    high = first.bounds[3] - first.bounds[1]
    row = [s for s in lines if s.text and _same_row(first, s) and s.bounds[0] >= first.bounds[0]]
    found, end = [], first.bounds[2]
    for piece in sorted(row, key=lambda s: (s.bounds[0], s.bounds[2])):
        if piece.bounds[0] > end + 0.4 * high:
            break
        found.append(piece)
        end = max(end, piece.bounds[2])
    return found


def _letters(page: pymupdf.Page) -> Letters:
    """Строки чтения с местом каждой буквы на видимом листе."""
    matrix = page.rotation_matrix
    found: Letters = []
    for block in page.get_text("rawdict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            rows = []
            for span in line["spans"]:
                for char in span["chars"]:
                    spot = pymupdf.Rect(char["bbox"]) * matrix
                    rows.append((spot.x0, spot.x1, str(char["c"])))
            rect = pymupdf.Rect(line["bbox"]) * matrix
            found.append(((rect.x0, rect.y0, rect.x1, rect.y1), rows))
    return found


def _sewn(pieces: Sequence[Line], letters: Letters) -> Line | None:
    """Строка по местам букв: вторая копия жирной буквы стоит ближе десятой доли кегля."""
    x, y, _, v = pieces[0].bounds
    high = v - y
    boxes = {s.bounds for s in pieces}
    if not boxes <= {box for box, _ in letters}:
        return None
    kept: list[tuple[float, float, str]] = []
    for start, end, char in sorted(c for box, row in letters if box in boxes for c in row):
        if any(char == c and start - a <= 0.1 * high for a, _, c in kept[-8:]):
            continue
        if kept and start - kept[-1][1] > 0.15 * high:
            kept.append((start, start, " "))
        kept.append((start, end, char))
    text = " ".join("".join(char for _, _, char in kept).split())
    return Line(text, (x, y, max(s.bounds[2] for s in pieces), v)) if text else None


def whole_lines(page: pymupdf.Page, lines: Sequence[Line]) -> list[Line]:
    """Строки листа, где порванный заголовок схемы и его продолжение ниже снова целые.

    Жирный текст напечатан дважды со сдвигом меньше точки, и чтение рвёт строку на куски
    внахлёст: «План», «План несущих», «конструкций 2-», «2-го», «го этажа». Буквы берутся
    с их мест на листе, поэтому номер этажа не складывается из догадок. Нет порванного
    заголовка — строки возвращаются как были.
    """
    result = list(lines)
    letters: Letters | None = None
    for start in lines:
        if not _START.match(start.text) or start not in result:
            continue
        head: Line | None = start
        while head is not None:
            pieces = _pieces(result, head)
            over = any(
                b.bounds[0] < a.bounds[2] < b.bounds[2] for a in pieces for b in pieces if a != b
            )
            if len(set(pieces)) < 2 or not (over or not _HEAD.search(head.text)):
                break
            if letters is None:
                letters = _letters(page)
            line = _sewn(pieces, letters)
            if line is None:
                break
            result = [s for s in result if s not in pieces] + [line]
            x, y, u, v = line.bounds
            below = [
                s
                for s in result
                if s.text
                and abs((s.bounds[3] - s.bounds[1]) - (v - y)) <= 0.1 * (v - y)
                and 0.8 * (v - y) <= s.bounds[1] - y <= 1.8 * (v - y)
                and s.bounds[0] < u
                and s.bounds[2] > x
            ]
            head = min(below, key=lambda s: s.bounds[0]) if len(below) > 1 else None
    return result


def _places(lines: Sequence[Line], word: str) -> list[Box]:
    """Места графы штампа; вторая копия жирной надписи — то же место."""
    found: list[Box] = []
    for line in lines:
        box = line.bounds
        step = 0.1 * (box[3] - box[1])
        if line.text.strip(" .").casefold() == word and not any(
            all(abs(p - q) <= step for p, q in zip(box, known, strict=True)) for known in found
        ):
            found.append(box)
    return found


def stamp_cell(lines: Sequence[Line]) -> Box | None:
    """Графы наименований основной надписи: правее «Дата», левее «Стадия», ниже её строки.

    Место задают сами графы «Стадия — Лист — Листов» и «Дата» строкой рядом, а не координаты
    листа. Второй штамп или неполная строка граф — места нет.
    """
    cells: list[Box] = []
    for stage in _places(lines, "стадия"):
        high = stage[3] - stage[1]
        row = {
            word: [
                b
                for b in _places(lines, word)
                if abs(b[1] - stage[1]) <= 0.5 * high and stage[2] < b[0] <= stage[2] + 12 * high
            ]
            for word in ("лист", "листов")
        }
        dates = [
            b
            for b in _places(lines, "дата")
            if b[2] < stage[0] and abs(b[1] - stage[1]) <= 4 * high
        ]
        if (
            len(row["лист"]) == len(row["листов"]) == 1
            and row["лист"][0][2] < row["листов"][0][0]
            and dates
        ):
            left = max(b[2] for b in dates)
            cells.append((left, stage[3] - 0.1 * high, stage[0], float("inf")))
    return cells[0] if len(cells) == 1 else None


def _signed(text: str) -> list[str]:
    """Записи этажей, где номера напечатаны со знаком «+»."""
    records = [m[1] for m in _SIGNED.finditer(text)]
    return records if any("+" in r for r in records) else []


def _signed_floors(text: str, record: str) -> list[int]:
    """«+5-го и +6-го», «с +9-го по +11-й». Прочитаны не все номера или есть подземный — отказ."""
    before, _, after = text.partition(record)
    marks = re.findall(r"([+−–-]?)(\d{1,3})(?:\s*[−–-]\s*[а-я]{1,3}\b)?", record, re.IGNORECASE)
    if (
        any(sign != "+" for sign, _ in marks)
        or _ORDINAL.search(before)
        or _ORDINAL.search(after)
        # «с пятого по +7-й»: начало записи словами.
        or re.search(r"\b(?:по|и)\s*$", before, re.IGNORECASE)
    ):
        return []
    numbers = [int(n) for _, n in marks]
    if len(numbers) == 2 and re.search(r"\bпо\b|[−–-]\s*\+", record, re.IGNORECASE):
        low, high = numbers
        return list(range(low, high + 1)) if 0 < low < high < low + 64 else []
    if re.search(r"\bпо\b", record, re.IGNORECASE) or (len(numbers) == 1 and _PACK.search(text)):
        return []
    steady = all(b == a + 1 for a, b in pairwise(numbers))
    return numbers if steady and 0 not in numbers else []


def title_floors(text: str) -> list[int]:
    """«6-12 этажей», «13 и 14 этажей», «-2-го этажа». Две записи этажей — это не ответ."""
    if signed := _signed(text):
        return _signed_floors(text, signed[0]) if len(signed) == 1 else []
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


def _printed(
    page: pymupdf.Page, lines: Sequence[Line], elements: Sequence[Record]
) -> dict[str, Record]:
    """Подписи «тщ. плиты 220 мм» внутри плиты: одна толщина — ответ, разные — причина."""
    w, h = page.rect.width, page.rect.height
    tags = slab_tags(lines, (0, 0, w, h), [])
    if not tags:
        return {}
    # Подпись в отверстии относится к другой плите.
    shapes = {
        str(e["id"]): [Polygon(r[0], r[1:]) for r in e["polygons_pt"]]
        for e in elements
        if e["class"] in PLATES
    }
    inside: dict[str, list[Tag]] = {key: [] for key in shapes}
    for tag in tags:
        x, y, u, v = tag.label.bounds
        center = pymupdf.Point((x + u) / 2, (y + v) / 2) * page.derotation_matrix
        spot = Point(center.x, center.y)
        owners = [key for key, parts in shapes.items() if any(g.contains(spot) for g in parts)]
        # Плиты перекрылись: чья подпись, не видно.
        if len(owners) == 1:
            inside[owners[0]].append(tag)
    found: dict[str, Record] = {}
    for key, own in inside.items():
        depths = sorted({t.thickness_mm for t in own})
        tops = {t.top.z_mm if t.top else None for t in own}
        row: Record = {"mm": None, "top_mm": None, "labels_mm": depths}
        if len(depths) == 1:
            place = pymupdf.Rect(own[0].label.bounds) * page.derotation_matrix
            row |= {
                "mm": depths[0],
                "top_mm": next(iter(tops)) if len(tops) == 1 else None,
                "source": "label",
                "label_pt": [round(c, 1) for c in place],
                **(
                    {"tops_seen": sorted(z for z in tops if z is not None)} if len(tops) > 1 else {}
                ),
            }
        else:
            row["reason"] = "labels_conflict" if depths else "no_label"
        found[key] = row
    return found


def _proved(record: Record, roi: int | None, floors: Sequence[int]) -> dict[str, Any] | None:
    """Отметки этажей, которые движок сверил с таблицей листа или разрезом.

    Источник plan не берётся: это та же подпись, которую читает `_printed`.
    """
    proof = record["diagnostics"].get("plan_evidence") or {}
    tops = proof.get("tops_mm") or {}
    if (
        not floors
        or proof.get("conflict")
        or proof.get("source") not in ("table", "section")
        or proof.get("floors") != list(floors)
        or (roi is not None and proof.get("roi") != roi)
        or set(tops) != {str(f) for f in floors}
    ):
        return None
    return {"tops_mm": [tops[str(f)] for f in floors], "source": proof["source"]}


def _near(top: int, levels: Iterable[int], step: int = _SAME_MM) -> bool:
    return any(abs(top - z) <= step for z in levels)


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
    unread = not floors and bool(_FLOORS.search(text) or _PACK.search(text) or _signed(text))
    if several or unread:
        for pack in (levels, column):
            if main_top is not None and pack and not _near(main_top, pack):
                # Плита подписана отметкой, которой в пачке нет.
                return {"tops_mm": [], "source": None}, "ambiguous_levels"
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


def _place(elements: Sequence[Record]) -> BaseGeometry:
    """Охват масок вида."""
    parts = [Polygon(r[0]) for e in elements if e["class"] != "review" for r in e["polygons_pt"]]
    return union_all(parts).convex_hull


def _covered(
    contours: Sequence[El], plates: dict[str, Record], top: int, elements: Sequence[Record]
) -> bool:
    """Плиты с такой же подписью занимают половину вида: это не приямок и не чужой фрагмент."""
    own = [
        c.geom
        for c in contours
        if (z := plates[c.id].get("top_mm")) is not None and _near(z, [top], _STEP_MM)
    ]
    return bool(union_all(own).area >= _COVER * _place(elements).area > 0)


def _signed_tops(
    page: pymupdf.Page, lines: Sequence[Line], elements: Sequence[Record]
) -> list[int]:
    """Отметки подписей толщины среди масок вида, у которого самой плиты в масках нет."""
    place = _place(elements)
    tops = set()
    for tag in slab_tags(lines, (0, 0, page.rect.width, page.rect.height), []):
        x, y, u, v = tag.label.bounds
        center = pymupdf.Point((x + u) / 2, (y + v) / 2) * page.derotation_matrix
        if tag.top is not None and place.contains(Point(center.x, center.y)):
            tops.add(tag.top.z_mm)
    return sorted(z for z in tops if z is not None)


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


def _needs_label(row: Record) -> bool:
    return (
        row.get("mm") is None
        and row.get("reason") == "no_label"
        and not row.get("zones")
        and not row.get("unresolved")
        and not row.get("labels_mm")
    )


def _recover_labels(
    page: pymupdf.Page, lines: Sequence[Line], elements: Sequence[Record], plates: dict[str, Record]
) -> None:
    """Дополнить пропуски движка только собственной однозначной подписью плиты."""
    missing = {key: row for key, row in plates.items() if _needs_label(row)}
    if not missing:
        return
    # Владельца подписи определяем среди всех плит вида, включая уже подписанные.
    printed = _printed(page, lines, elements)
    for key, row in missing.items():
        label = printed.get(key, {})
        mm = label.get("mm")
        if (
            label.get("source") != "label"
            or type(mm) is not int
            or mm <= 0
            or not label.get("label_pt")
            or "tops_seen" in label
            or row.get("candidate_mm") not in (None, mm)
            or row.get("top_mm") not in (None, label.get("top_mm"))
        ):
            continue
        row.update(mm=mm, source="label", label_pt=label["label_pt"], labels_mm=[mm])
        del row["reason"]


def _share_fill(plates: dict[str, Record], elements: Sequence[Record]) -> None:
    """Место за стеной, залитое тем же путём PDF: толщина — по подписи соседней заливки.

    Своей подписи у места нет, поэтому основание названо отдельно: его проверяет человек.
    Спор подписей или неизвестная площадь хотя бы у одного места — ответа нет ни у кого.
    """
    fills: dict[object, list[str]] = {}
    for e in elements:
        if e["id"] in plates and e["details"].get("fill") is not None:
            fills.setdefault(e["details"]["fill"], []).append(e["id"])
    for keys in fills.values():
        rows = [plates[key] for key in keys]
        signed = [row for row in rows if row.get("reason") != "no_label"]
        found = {(row.get("mm"), row.get("top_mm")) for row in signed}
        clear = all(row.get("source") == "label" and "tops_seen" not in row for row in signed)
        if len(found) != 1 or not clear or signed[0].get("mm") is None:
            continue
        near = signed[0]
        for row in rows:
            if not _needs_label(row) or row.get("candidate_mm") not in (None, near["mm"]):
                continue
            for field in ("mm", "top_mm", "label_pt"):
                if row.get(field) is None:
                    row[field] = near.get(field)
            row.setdefault("labels_mm", [])
            row["source"] = "same_fill"
            del row["reason"]


def _signed_fill(
    page: pymupdf.Page,
    lines: Sequence[Line],
    record: Record,
    elements: Sequence[Record],
    plates: dict[str, Record],
) -> str | None:
    """У одиночной заливки отметка в наименовании листа должна повториться внутри плиты."""
    sheet = record["sheet"]
    title = str(sheet.get("title") or "")
    levels, short = title_levels(title)
    if (
        sheet.get("mode") != "vector_fill"
        or sheet.get("kind") not in ("foundation", "horizontal")
        or len(levels) != 1
        or short
        or not re.search(r"\bплит\w*\b.*\bверх\s+на\s+отм\b", title, re.IGNORECASE)
        or _PACK.search(title)
        or record["diagnostics"].get("plan_evidence")
        or any(row.get("reason") != "no_evidence" for row in plates.values())
    ):
        return None
    # Вырезы исключаем. Подпись в двух контурах не задаёт толщину ни одному из них.
    solids = [
        El(e["id"], e["class"], Polygon(r[0], r[1:]))
        for e in elements
        if e["class"] in PLATES
        for r in e["polygons_pt"]
    ]
    tags = slab_labels(page, lines, solids)
    for key in plates:
        own = [tag for tag in tags if tag["slab"] == key]
        depths = {tag["thickness_mm"] for tag in own}
        if len(depths) != 1 or any(tag["top_mm"] != levels[0] for tag in own):
            continue
        (mm,) = depths
        if mm <= 0:
            continue
        place = pymupdf.Rect(own[0]["bounds_pt"]) * page.derotation_matrix
        plates[key] = {
            "mm": mm,
            "top_mm": levels[0],
            "labels_mm": [mm],
            "source": "label",
            "label_pt": [round(c, 1) for c in place],
        }
    return title if any(row.get("mm") for row in plates.values()) else None


def _view(
    page: pymupdf.Page,
    lines: Sequence[Line],
    record: Record,
    roi: int | None,
    elements: Sequence[Record],
    heads: Sequence[Heading],
    *,
    single_untitled: bool = False,
) -> Record:
    contours = _contours(elements)
    evidence = _evidence(record, roi, elements)
    rows = evidence or _printed(page, lines, elements)
    labels = slab_labels(page, lines, contours)
    plates: dict[str, Record] = {}
    for contour in contours:
        row = {k: v for k, v in (rows.get(contour.id) or {}).items() if k != "labels"}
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
    if evidence:
        _recover_labels(page, lines, elements, plates)
    _share_fill(plates, elements)
    text = heads[0].text if len(heads) == 1 else None
    if single_untitled and text is None and not evidence:
        text = _signed_fill(page, lines, record, elements, plates)
    built = [c for c in contours if c.cls != "review"] or contours
    main = max(built, key=lambda c: c.geom.area).id if built else None
    mm = plates[main].get("mm") if main else None
    named = {tuple(t["bounds_pt"]) for t in labels if t["slab"] == main and t["thickness_mm"] == mm}
    stacks = [(line, depth, level_column(lines, line)) for line, depth, _ in depth_labels(lines)]
    pack = len(title_floors(text or ""))
    # Подпись вне контура толщины не даёт, но её столбец может назвать все отметки пачки.
    columns = [c for line, _, c in stacks if line.bounds in named and c] or [
        c for _, _, c in stacks if len(c) == pack > 1
    ]
    view: Record = {"roi": roi, "title": text, "main": main, "plates": plates}
    if text is None:
        reason = "ambiguous_title" if heads else "no_title"
        return {**view, "floors": [], "tops_mm": [], "source": None, "reason": reason}
    main_top = plates[main].get("top_mm") if main else None
    levels, why = _tops(text, main_top, columns)
    floors = title_floors(text)
    if main is None and levels["source"] == "title" and pack < 2:
        # Плита не построена, но подписана: её отметка важнее отметки заголовка. Отметка дальше
        # уступа — это приямок или другой этаж, и чьи тогда вертикали, по листу не видно.
        signed = _signed_tops(page, lines, elements)
        if signed and not any(_near(z, levels["tops_mm"]) for z in signed):
            if len(signed) == 1 and _near(signed[0], levels["tops_mm"], _STEP_MM):
                levels = {"tops_mm": signed, "source": "label"}
            else:
                levels, why = {"tops_mm": [], "source": None}, "ambiguous_levels"
    elif levels["source"] == "label" and not (
        _near(levels["tops_mm"][0], title_levels(text)[0], _STEP_MM)
        or _covered(contours, plates, levels["tops_mm"][0], elements)
    ):
        levels, why = {"tops_mm": [], "source": None}, "ambiguous_levels"
    own_top = {main_top} - {None}
    seen = {key: row.pop("tops_seen", None) for key, row in plates.items()}.get(main)
    proved = _proved(record, roi, floors)
    # Подпись своей плиты с отметкой, которой нет в таблице, — спор двух записей листа.
    clash = proved is not None and any(
        all(abs(z - top) > _SAME_MM for top in proved["tops_mm"]) for z in seen or own_top
    )
    if proved is not None and not clash:
        levels, why = proved, None
    elif main and (clash or (seen is not None and why != "pack_levels_unread")):
        # Подписи одной плиты называют разные отметки: заголовок их не примирит.
        levels, why = {"tops_mm": [], "source": None}, "ambiguous_levels"
        plates[main]["top_mm"] = None
        view["tops_disputed"] = True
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
    if (
        main
        and mm is None
        and plates[main].get("reason") == "no_label"
        and plates[main].get("candidate_mm") is None
    ):
        # Подпись на отметке заголовка без доказанного владельца — только справка.
        tops = levels["tops_mm"]
        near = {depth for _, depth, column in stacks if len(column) > 1 and column == tops}
        near |= {depth for _, depth, top in depth_labels(lines) if top is not None and top in tops}
        if len(near) == 1:
            plates[main]["candidate_mm"] = near.pop()
    for row in plates.values():
        # Плита без своей подписи рядом с подписанной: толщина соседки — только справка.
        if (
            mm is not None
            and row.get("mm") is None
            and row.get("reason") == "no_label"
            and row.get("candidate_mm") in (None, mm)
        ):
            row["candidate_mm"] = mm
    return view


def _within(box: Box, cell: Box | None) -> bool:
    return (
        cell is not None
        and cell[0] <= box[0]
        and box[2] <= cell[2]
        and cell[1] <= box[1]
        and box[3] <= cell[3]
    )


def _stamp_title(lines: Sequence[Line], cell: Box | None) -> Heading | None:
    """Схема из графы наименования листа, когда на чертеже своего заголовка схемы нет.

    Крупная строка «План …», которую не удалось прочитать как схему, — тоже заголовок чертежа:
    штамп её не заменяет.
    """
    inside = [s for s in lines if s.text and _within(s.bounds, cell)]
    named = headings(inside)
    if len(named) != 1 or len(_PLAN.findall(named[0].text)) > 1:
        return None
    title = named[0]
    if any(_beside(title, s) for s in inside):
        return None
    drawn = [s for s in lines if not _within(s.bounds, cell)]
    high = min(s.bounds[3] - s.bounds[1] for s in inside if _HEAD.search(s.text))
    for s in drawn:
        large = s.bounds[3] - s.bounds[1] > 1.2 * high
        if _HEAD.search(s.text) or (large and _START.match(s.text)):
            return None
        naming = _NAMING.search(s.text) and (large or _START.match(s.text))
        if naming and not _agrees(s.text, title.text):
            return None
    return title


def _agrees(text: str, title: str) -> bool:
    """Надпись чертежа не спорит с наименованием листа ни этажом, ни отметкой."""
    floors, levels = title_floors(text), title_levels(text)[0]
    known = title_levels(title)[0]
    if floors and (floors != title_floors(title) or not known):
        return floors == title_floors(title)
    return bool(floors or levels) and all(_near(z, known) for z in levels)


def _beside(heading: Heading, line: Line) -> bool:
    """Строка справа или сразу под заголовком, которую он не забрал."""
    x, y, u, v = heading.bounds
    high = line.bounds[3] - line.bounds[1]
    return (
        " ".join(line.text.split()) not in " ".join(heading.text.split())
        and line.bounds[0] < u + 2 * high
        and line.bounds[2] > x
        and y - 0.5 * high <= line.bounds[1] <= v + 1.5 * high
    )


def _cut(heading: Heading, lines: Sequence[Line], sewn: Sequence[Line]) -> bool:
    """Заголовок прочитан не весь: этаж остался в строке рядом либо не назван вовсе.

    Заголовок, прочитанный целиком, примечание под ним не портит. Назвал одну отметку — его
    оспорит только пачка этажей рядом.
    """
    torn = any(s.bounds[:2] == heading.bounds[:2] for s in sewn)
    floors, levels = title_floors(heading.text), title_levels(heading.text)[0]
    beside = [s.text for s in lines if "этаж" in s.text.lower() and _beside(heading, s)]
    if torn or not (floors or levels):
        lost = bool(beside)
    else:
        lost = not floors and any(len(title_floors(t)) > 1 or _PACK.search(t) for t in beside)
    return lost or (_nameless(heading.text) and (torn or not _NAMING.search(heading.text)))


def _nameless(text: str) -> bool:
    """Нет ни этажа, ни одной отметки, ни слов, при которых этаж не пишут.

    Непрочитанную пачку назовёт `_tops`.
    """
    levels, short = title_levels(text)
    named = title_floors(text) or _FLOORS.search(text) or _PACK.search(text) or _signed(text)
    return not (named or (len(levels) == 1 and not short) or _UNNUMBERED.search(text))


def _disputed(record: Record, view: Record) -> bool:
    """Наименование в штампе одно на лист, а таблица или подписи плит говорят о другом этаже."""
    proof = record["diagnostics"].get("plan_evidence") or {}
    table = proof.get("floors") if proof.get("source") in ("table", "section") else None
    if table and table != view["floors"]:
        return True
    signed = [row["top_mm"] for row in view["plates"].values() if row.get("top_mm") is not None]
    tops, title = view["tops_mm"], view["title_mm"]
    known = tops or title or signed[:1]
    return any(not _near(z, known, _STEP_MM) for z in signed) or bool(
        tops and title and not _near(tops[0], title, _STEP_MM)
    )


def _titles(held: dict[int, list[Heading]]) -> dict[str, str]:
    return {str(roi): "; ".join(h.text for h in own) for roi, own in held.items()}


def _unscaled(record: Record) -> dict[int, list[Record]]:
    """Рамки с масками, у которых записано несколько масштабов: `page_views` их не отдаёт."""
    diag = record["diagnostics"]
    count = Counter(str(key).partition(".")[0] for key in diag.get("view_scales") or {})
    found: dict[int, list[Record]] = {}
    for region in diag.get("region_candidates") or []:
        name = str(region["roi"])
        rows = [
            e
            for e in record["elements"]
            if str(e["details"].get("roi", "")).rpartition(".")[2] == name
        ]
        if count[name] > 1 and any(e["class"] != "review" for e in rows):
            found[int(name)] = rows
    return found


def plan_views(page: pymupdf.Page, lines: Sequence[Line], record: Record) -> Record:
    """Виды листа с масками, виды без однозначного масштаба и схемы, у которых масок нет."""
    if not record["elements"] and any(_CONTENTS.match(s.text.strip()) for s in lines):
        # Перечень тома называет чужие листы: схемами без масок они не являются.
        return {"views": []}
    whole = whole_lines(page, lines)
    heads = headings(whole)
    original = set(lines)
    sewn = [s for s in whole if s not in original]
    cut = [h for h in heads if _cut(h, whole, sewn)]
    title = str(record["sheet"].get("title") or "")
    if not heads and _HEAD.search(title):
        heads = [Heading(" ".join(title.split()), (0, 0, 0, 0))]
        cut = heads if _nameless(title) else []
    w, h = page.rect.width, page.rect.height
    regions = {
        int(r["roi"]): r["bounds_norm"]
        for r in record["diagnostics"].get("region_candidates") or []
    }
    views: list[Record] = []
    used: list[Heading] = []

    def owned(roi: int | None, rows: Sequence[Record]) -> list[Heading]:
        if roi is None or len(regions) < 2:
            return _owned(heads, _visual(page, rows), framed=False)
        b = regions[roi]
        return _owned(heads, (b[0] * w, b[1] * h, b[2] * w, b[3] * h), framed=True)

    placed = page_views(record, framed=True)
    # Маски есть, но масштабов у рамки несколько: это не «схема без масок».
    unscaled = {} if any(roi is None for roi, *_ in placed) else _unscaled(record)
    # Наименование листа — запас: план на листе один, и своего заголовка у него нет.
    alone = len(placed) == 1 and len(regions) < 2 and not unscaled
    named = _stamp_title(whole, stamp_cell(whole)) if alone else None
    if named and _nameless(named.text):
        named = None
    for roi, _, _, elements in placed:
        rows = [dict(e) for e in elements]
        own = owned(roi, rows)
        used += own
        if not (any(e["class"] != "review" for e in rows) or _contours(rows)):
            continue
        # Обрывок заголовка этажа не называет: пачка стала бы одной плитой.
        read = own if own and not any(h in cut for h in own) else []
        view = _view(
            page,
            lines,
            record,
            roi,
            rows,
            read if own else [named] if named else [],
            single_untitled=alone and not heads and not named and roi is None,
        )
        if not own and named:
            if _disputed(record, view):
                view = _view(page, lines, record, roi, rows, []) | {"reason": "stamp_disputed"}
            else:
                view["title_source"] = "stamp"
                used.append(named)
        views.append(view)
    # Заголовок без места взят из штампа: он один на весь лист.
    stamp = [h for h in heads if not any(h.bounds)]
    held = {roi: owned(roi, rows) or stamp for roi, rows in unscaled.items()}
    apart = [*used, *(h for own in held.values() for h in own)]
    rest = [h.text for h in heads if h not in apart and not _STEEL.search(h.text)]
    skipped = [h.text for h in used if h.text not in {v["title"] for v in views}]
    missing = list(dict.fromkeys([*rest, *(t for t in skipped if not _STEEL.search(t))]))
    return {
        "views": views,
        **({"without_masks": missing} if missing else {}),
        **({"unscaled": _titles(held)} if held else {}),
    }
