"""КР13-21c. Дополнительное вето области, не проверка знаков шифра."""

import re
from dataclasses import dataclass
from itertools import pairwise
from math import ceil, floor

import pymupdf as pdf
import pymupdf.mupdf as mu
from outline_building_scope_graphics import Segment
from outline_building_scope_sheet import Text, stamp_box
from outline_caption_visibility import _compare
from outline_stamp_identity import _CODE, Reading, _marks, _require


@dataclass(frozen=True)
class Field:
    geometry: str | None = None
    scope: str | None = None
    visibility: str | None = None

    @property
    def clear(self) -> bool:
        return not (self.geometry or self.scope or self.visibility)

    def veto(self, prior: str | None) -> str | None:
        return prior or self.geometry or self.scope or self.visibility


class _Effects(mu.FzDevice2):
    """Не интерпретируем стек масок, слоёв, обрезок и групп прозрачности."""

    def __init__(self) -> None:
        mu.FzDevice2.__init__(self)
        self.unsupported = False
        mu.FzDevice2.use_virtual_clip_path(self)
        mu.FzDevice2.use_virtual_clip_stroke_path(self)
        mu.FzDevice2.use_virtual_clip_text(self)
        mu.FzDevice2.use_virtual_clip_stroke_text(self)
        mu.FzDevice2.use_virtual_clip_image_mask(self)
        mu.FzDevice2.use_virtual_begin_group(self)
        mu.FzDevice2.use_virtual_begin_mask(self)
        mu.FzDevice2.use_virtual_begin_layer(self)

    def clip_path(self, *args: object) -> None:
        self.unsupported = True

    clip_stroke_path = clip_text = clip_stroke_text = clip_image_mask = clip_path
    begin_group = begin_mask = begin_layer = clip_path


def _simple(page: pdf.Page) -> None:
    doc = page.parent
    _require(doc.xref_get_key(doc.pdf_catalog(), "OCProperties")[0] == "null", "layers")
    device = _Effects()
    try:
        mu.fz_run_page(page.this, device, mu.FzMatrix(), mu.FzCookie())
    finally:
        mu.fz_close_device(device)
    _require(not device.unsupported, "effects")


@dataclass(frozen=True)
class _Rule:
    segment: Segment
    width: float
    solid: bool


def _extract(page: pdf.Page) -> tuple[list[Text], list[_Rule]]:
    _require(len(page.get_bboxlog()) <= 50000, "operation_budget")
    matrix = page.rotation_matrix
    text: list[Text] = []
    budget = 65536
    for block in page.get_text("dict", flags=0)["blocks"]:
        budget -= 1
        _require(budget >= 0, "text_budget")
        for line in block.get("lines", ()):
            budget -= 1 + sum(1 + len(s["text"]) for s in line["spans"])
            _require(budget >= 0, "text_budget")
            r = pdf.Rect(line["bbox"]) * matrix
            text.append(
                (
                    (r.x0, r.y0, r.x1, r.y1),
                    "".join(s["text"] for s in line["spans"]).strip(),
                )
            )
    rules: list[_Rule] = []
    budget = 200000
    for path in page.get_cdrawings():
        budget -= 1 + len(path["items"])
        _require(budget >= 0, "path_budget")
        if path["type"] != "s" or path["stroke_opacity"] != 1:
            continue
        solid = (
            path["color"] == (0, 0, 0)
            and path["dashes"] == "[] 0"
            and not path.get("layer")
        )
        for item in path["items"]:
            if item[0] == "l":
                pts = [pdf.Point(item[1]), pdf.Point(item[2])]
            elif item[0] in ("re", "qu"):
                q = pdf.Rect(item[1]).quad if item[0] == "re" else pdf.Quad(item[1])
                pts = [q.ul, q.ur, q.lr, q.ll, q.ul]
            else:
                continue
            for a, b in pairwise(p * matrix for p in pts):
                rules.append(_Rule(((a.x, a.y), (b.x, b.y)), path["width"], solid))
    return text, rules


def _layout(
    text: list[Text], rules: list[_Rule], box: pdf.Rect, cover: bool
) -> tuple[list[Text], list[_Rule]]:
    patterns = (
        (
            r"проектная\s+документация",
            r"раздел\s*№?\s*\d+(?:\.\d+)*",
            r"том\s*№?\s*\d+(?:\.\d+)*",
        )
        if cover
        else ("стадия", "лист", "листов")
    )
    labels: list[Text] = []
    for pattern in patterns:
        matches = [(r, s) for r, s in text if re.fullmatch(pattern, s, re.IGNORECASE)]
        _require(len(matches) == 1, "label_count")
        if cover:
            _require(
                sum(len(re.findall(r"\b" + pattern, s, re.IGNORECASE)) for _, s in text)
                == 1,
                "title_duplicate",
            )
        labels.append(matches[0])
    a, b, c = [pdf.Rect(r) for r, _ in labels]
    if cover:
        _require(
            a.y1 < b.y0
            and b.y1 < box.y0
            and box.y1 < c.y0
            and max(a.x0, b.x0, box.x0) < min(a.x1, b.x1, box.x1),
            "title_order",
        )
        return labels, []
    # Ограничиваем и число возможных пересечений в stamp_box.
    walls = [r for r in rules if r.segment[0][0] == r.segment[1][0]]
    rows = [r for r in rules if r.segment[0][1] == r.segment[1][1]]
    _require(len(walls) * len(rows) <= 16_000_000, "grid_budget")
    frame = stamp_box(text, [r.segment for r in rules])
    if frame is None:
        raise ValueError("frame")
    left, t, right, bottom = frame
    horizontal = [
        r
        for r in rows
        for (x, y), (u, _) in [r.segment]
        if t - 0.25 <= y <= bottom + 0.25
        and min(x, u) <= left + 0.25
        and max(x, u) >= right - 0.25
    ]
    vertical = [
        r
        for r in walls
        for (x, y), (_, v) in [r.segment]
        if min(abs(x - left), abs(x - right)) <= 0.25
        and min(y, v) <= t + 0.25
        and max(y, v) >= bottom - 0.25
    ]
    levels = sorted(r.segment[0][1] for r in horizontal)
    _require(
        len(vertical) == 2
        and len(levels) == 5
        and all(v - y > 0.5 for y, v in pairwise(levels)),
        "distinct_rules",
    )
    _require((left, t, right, levels[1]) == (box.x0, box.y0, box.x1, box.y1), "field")
    _require(
        left < a.x0 < a.x1 < b.x0 < b.x1 < c.x0 < c.x1 < right
        and max(a.y0, b.y0, c.y0) < min(a.y1, b.y1, c.y1)
        and any(
            y < min(a.y0, b.y0, c.y0) and max(a.y1, b.y1, c.y1) < v
            for y, v in pairwise(levels[2:])
        ),
        "label_band",
    )
    return labels, horizontal + vertical


def _outside(page: pdf.Page, box: pdf.Rect, reading: Reading, cover: bool) -> None:
    matrix = page.rotation_matrix
    budget = 65536
    outside: list[tuple[float, float, str]] = []
    for span in page.get_texttrace():
        budget -= 1 + len(span["chars"])
        _require(budget >= 0, "trace_budget")
        fragment = []
        for code, _, origin, _ in span["chars"]:
            p = pdf.Point(origin) * matrix
            if p in box:
                continue
            if not chr(code).isspace():
                outside.append((p.y, p.x, chr(code)))
                fragment.append(chr(code))
        if len(fragment) <= 160:
            _require(not _CODE.search("".join(fragment)), "competitor")
    # Только признак конкуренции. У каждого варианта _CODE обязателен
    # суффикс -КР, в том числе перед буквами. Не собираем вторую запись.
    for order in (outside, sorted(outside)):
        compact = "".join(s for _, _, s in order).upper()
        _require(
            "-КР" not in compact and not re.search(r"/[0-9]+-", compact), "competitor"
        )
    if not cover:
        start = reading.positions[0][1]
        end = reading.positions[-1][1] + reading.positions[-1][3]
        for y, x, s in outside:
            if box.y1 <= y <= box.y1 + box.height and start - 5 <= x <= end + 5:
                _require(s not in ".-", "continuation")


def _visible_rule(page: pdf.Page, rule: _Rule) -> None:
    """Вся внутренняя полоса штриха, не выборочные точки на пересечениях."""
    _require(rule.solid and 0 < rule.width <= 3, "rule_paint")
    (x, y), (u, v) = rule.segment
    dx, dy = (0.0, rule.width / 2) if y == v else (rule.width / 2, 0.0)
    rect = pdf.Rect(min(x, u) - dx, min(y, v) - dy, max(x, u) + dx, max(y, v) + dy)
    zoom = pdf.Matrix(6, 6)
    area = rect * zoom
    core = pdf.IRect(ceil(area.x0), ceil(area.y0), floor(area.x1), floor(area.y1))
    _require(
        rect in page.rect
        and not core.is_empty
        and max(area.width, area.height) <= 4096
        and area.irect.width * area.irect.height <= 131072,
        "rule_budget_or_edge",
    )
    pix = page.get_pixmap(matrix=zoom, clip=rect, colorspace=pdf.csRGB)
    _require(core in pdf.IRect(pix.irect), "rule_bounds")
    pixels = pix.samples
    for row in range(core.y0, core.y1):
        i = (row - pix.y) * pix.stride + 3 * (core.x0 - pix.x)
        _require(not any(pixels[i : i + 3 * core.width]), "rule_erased")


def _visible_label(page: pdf.Page, label: Text) -> None:
    bounds, value = label
    rect = pdf.Rect(bounds)
    _require(rect in page.rect, "label_edge")
    marks = _marks(page, rect + (-0.1, -0.1, 0.1, 0.1))
    _require("".join(chr(m.glyph.code) for m in marks).strip() == value, "label_trace")
    for a, b in pairwise(marks):
        _require(
            abs(a.glyph.origin.y - b.glyph.origin.y) < 0.01
            and -0.01 <= b.glyph.box.x0 - a.glyph.box.x1 <= 0.25 * a.size,
            "label_spacing",
        )
    reason = _compare(page, [m.glyph for m in marks if m.glyph.code != 32])
    if reason:
        raise ValueError("label_" + reason)


def inspect_field(page: pdf.Page, reading: Reading, *, cover: bool = False) -> Field:
    """Передавать неизменённое чтение 21 той же страницы, даже при отказе 18b."""
    if reading.geometry is None or reading.field is None or not reading.positions:
        return Field(geometry="prior_geometry")
    stage = "geometry"
    try:
        box = pdf.Rect(reading.field)
        text, rules = _extract(page)
        labels, grid = _layout(text, rules, box, cover)
        stage = "scope"
        _outside(page, box, reading, cover)
        stage = "visibility"
        _simple(page)
        for rule in grid:
            _visible_rule(page, rule)
        for label in labels:
            _visible_label(page, label)
        return Field()
    except ValueError as exc:
        return Field(**{stage: str(exc) or "invalid"})
    except (
        mu.FzErrorBase,
        RuntimeError,
        LookupError,
        TypeError,
        ArithmeticError,
        AttributeError,
    ):
        return Field(**{stage: "pdf_error"})
