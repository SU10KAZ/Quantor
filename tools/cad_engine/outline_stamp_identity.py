"""Локальная диагностика шифра. Только внутри ограниченного CAD-исполнителя."""

import re
from dataclasses import dataclass
from itertools import pairwise
from math import isfinite

import pymupdf as pdf
from outline_building_scope import Bounds
from outline_building_scope_graphics import Segment
from outline_building_scope_sheet import Text, stamp_box, title_pages
from outline_caption_visibility import _compare, _Glyph

_CODE = re.compile(
    r"(?:[А-ЯЁA-Z]{1,6}-)?[А-ЯЁA-Z0-9]+/[0-9]+"
    r"(?:-[А-ЯЁA-Z]{1,4})?-КР[А-ЯЁ0-9]*(?:[.-][А-ЯЁA-Z0-9]+)*"
)


@dataclass(frozen=True)
class Reading:
    field: Bounds | None
    geometry: str | None
    operations: int
    hold: str | None
    positions: tuple[tuple[str, float, float, float], ...] = ()
    spans: int = 0

    @property
    def visible(self) -> str | None:
        return self.geometry if self.hold is None else None


def agreement(covers: list[Reading], plan: Reading, section: Reading | None) -> tuple[bool, bool]:
    """Два наблюдения для уже указанного набора. Применимость разреза задаётся извне."""
    if not covers or section is None:
        return False, False
    group = [*covers, plan, section]
    same = plan.geometry is not None and all(x.geometry == plan.geometry for x in group)
    return same, same and all(x.visible is not None for x in group)


def _require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def _stamp(text: list[Text], lines: list[Segment]) -> Bounds:
    frame = stamp_box(text, lines)
    if frame is None:
        raise ValueError("frame")
    left, t, r, b = frame
    eps = 0.25
    levels = sorted(
        y
        for (x, y), (u, v) in lines
        if y == v and t - eps <= y <= b + eps and min(x, u) <= left + eps and max(x, u) >= r - eps
    )
    _require(len(levels) == 5 and abs(levels[0] - t) <= eps and abs(levels[-1] - b) <= eps, "rows")
    for wall in (left, r):
        _require(
            sum(
                x == u and abs(x - wall) <= eps and min(y, v) <= t + eps and max(y, v) >= b - eps
                for (x, y), (u, v) in lines
            )
            == 1,
            "wall",
        )
    for label in ("стадия", "лист", "листов"):
        _require(
            sum(
                value.casefold() == label and pdf.Rect(box) in pdf.Rect(frame)
                for box, value in text
            )
            == 1,
            "headers",
        )
    return left, t, r, levels[1]


def _cover(text: list[Text]) -> Bounds:
    _require(bool(title_pages({1: "\n".join(s for _, s in text)})), "title")
    volumes = [b for b, s in text if re.fullmatch(r"Том\s*№?\s*[0-9]+(?:\.[0-9]+)*", s, re.I)]
    codes = [b for b, s in text if re.search(r"(?<!\w)КР", s)]
    _require(len(volumes) == len(codes) == 1, "title_candidates")
    x, y, u, v = codes[0]
    a, b, c, _ = volumes[0]
    _require(x < (a + c) / 2 < u and a < (x + u) / 2 < c and 0 < b - v <= v - y, "title_layout")
    return codes[0]


@dataclass(frozen=True)
class _Mark:
    glyph: _Glyph
    font: str
    size: float
    operation: int
    span: int


def _marks(page: pdf.Page, box: pdf.Rect) -> list[_Mark]:
    result: list[_Mark] = []
    matrix = page.rotation_matrix
    budget = 65536
    for index, span in enumerate(page.get_texttrace()):
        if not (pdf.Rect(span["bbox"]) * matrix).intersects(box):
            continue
        budget -= len(span["chars"])
        _require(budget >= 0, "budget")
        for code, gid, origin, bounds in span["chars"]:
            rect = pdf.Rect(bounds) * matrix
            point = pdf.Point(origin) * matrix
            if not rect.intersects(box) and point not in box:
                continue
            _require(rect in box and not rect.is_empty and point in box, "partial")
            _require(span["type"] == 0 and span["opacity"] == 1 and gid > 0, "paint")
            _require(
                span["dir"] == ((1, 0), (0, -1), (-1, 0), (0, 1))[page.rotation // 90]
                and span["wmode"] == 0,
                "direction",
            )
            result.append(
                _Mark(_Glyph(code, point, rect), span["font"], span["size"], span["seqno"], index)
            )
    _require(0 < len(result) <= 80, "length")
    ordered = sorted(result, key=lambda m: m.glyph.origin.x)
    # Допускается обратный порядок команд, но не перемежение знаков двух записей.
    seen: set[int] = set()
    previous = -1
    for mark in ordered:
        if mark.span != previous:
            _require(mark.span not in seen, "interleaved")
            seen.add(mark.span)
            previous = mark.span
    return ordered


def _line(marks: list[_Mark]) -> str:
    first = marks[0]
    size = first.size
    _require(isfinite(size) and size > 0, "size")
    for m in marks:
        _require(m.font == first.font and abs(m.size - size) < 0.005 * size, "font")
        _require(abs(m.glyph.origin.y - first.glyph.origin.y) < 0.01, "baseline")
    for a, b in pairwise(marks):
        gap = b.glyph.box.x0 - a.glyph.box.x1
        limit = 0.25 if a.glyph.code == 45 and b.glyph.code == ord("К") else 0.05
        _require(-0.03 * size <= gap <= limit * size, "spacing")
    raw = "".join(chr(m.glyph.code) for m in marks).strip(" ")
    code = re.sub(r" ?- ?", "-", raw)
    _require(bool(_CODE.fullmatch(code)) and code.count("КР") == 1, "format")
    return code


def inspect_page(page: pdf.Page, *, cover: bool = False) -> Reading:
    """Титул: только цельная строка над «Том». Штамп: верхняя ячейка таблицы."""
    field = None
    try:
        matrix = page.rotation_matrix
        text: list[Text] = []
        for block in page.get_text("dict", flags=0)["blocks"]:
            for line in block.get("lines", ()):
                rect = pdf.Rect(line["bbox"]) * matrix
                s = "".join(span["text"] for span in line["spans"]).strip()
                text.append(((rect.x0, rect.y0, rect.x1, rect.y1), s))
        lines: list[Segment] = []
        other: list[pdf.Rect] = []
        for path in page.get_cdrawings():
            if path["type"] != "s" or path.get("stroke_opacity") != 1:
                other.append(pdf.Rect(path["rect"]) * matrix)
                continue
            for item in path["items"]:
                if item[0] == "l":
                    pts = [pdf.Point(item[1]), pdf.Point(item[2])]
                elif item[0] in ("re", "qu"):
                    q = pdf.Rect(item[1]).quad if item[0] == "re" else pdf.Quad(item[1])
                    pts = [q.ul, q.ur, q.lr, q.ll, q.ul]
                else:
                    other.append(pdf.Rect(path["rect"]) * matrix)
                    continue
                for a, b in pairwise(p * matrix for p in pts):
                    lines.append(((a.x, a.y), (b.x, b.y)))
        field = _cover(text) if cover else _stamp(text, lines)
        box = pdf.Rect(field)
        _require(box in page.rect and box.height > 1, "bounds")
        inner = pdf.Rect(box.x0 + 0.25, box.y0 + 0.25, box.x1 - 0.25, box.y1 - 0.25)
        for (x, y), (u, v) in lines:
            bounds = pdf.Rect(
                min(x, u) - 0.001, min(y, v) - 0.001, max(x, u) + 0.001, max(y, v) + 0.001
            )
            _require(not bounds.intersects(inner), "divider")
        _require(not any(r.intersects(inner) for r in other), "graphic")
        for kind, bounds_log in page.get_bboxlog():
            if kind in ("fill-image", "fill-shade"):
                _require(not (pdf.Rect(bounds_log) * matrix).intersects(inner), "image")
        outside = "\n".join(s for r, s in text if not pdf.Rect(r).intersects(box))
        _require(
            not re.search(r"(?<!\w)К\s*Р(?=[0-9.\s-]|$)|[0-9]/[0-9]+-", outside, re.I)
            and not re.search(r"(?<!\w)КР[А-ЯЁA-Z]*[0-9]", outside),
            "competitor",
        )
        marks = _marks(page, pdf.Rect(0, box.y0, page.rect.width, box.y1) if cover else box)
        code = _line(marks)
        if cover:
            _require(
                [s for r, s in text if pdf.Rect(r).intersects(box) and s]
                == ["".join(chr(m.glyph.code) for m in marks).strip(" ")],
                "title_fragment",
            )
        glyphs = [m.glyph for m in marks if m.glyph.code != 32]
        reason = _compare(page, glyphs)
        if not reason and any(a.box.x1 > b.box.x0 + 0.01 for a, b in pairwise(glyphs)):
            reason = "overlap"
        return Reading(
            field,
            code,
            len({m.operation for m in marks}),
            reason,
            tuple(
                (chr(m.glyph.code), m.glyph.origin.x, m.glyph.origin.y, m.glyph.box.width)
                for m in marks
            ),
            len({m.span for m in marks}),
        )
    except ValueError as exc:
        return Reading(field, None, 0, str(exc))
    except (RuntimeError, LookupError, TypeError, ArithmeticError, AttributeError):
        return Reading(field, None, 0, "pdf_error")
