"""Офлайн-вето после 01b. Запускать только в ограниченном PDF-исполнителе.

Сравниваем вырезку листа с теми же операциями рисования букв без масок,
отсечения и остальной графики. Не определяем ни вид, ни значение масштаба.
"""

from dataclasses import dataclass
from math import hypot, isfinite

import pymupdf as pdf
import pymupdf.mupdf as mu
from outline_sections import _PRINT

Window = tuple[float, float, float, float]
_ZOOM = 6
_PIXELS = 262_144
_CHARS = 65_536
_OPERATIONS = 50_000


class _Hold(ValueError):
    """Причина удержания без содержимого документа."""


@dataclass(frozen=True)
class _Glyph:
    code: int
    origin: pdf.Point
    box: pdf.Rect


def _label(page: pdf.Page, clip: pdf.Rect) -> list[_Glyph]:
    # Тот же отбор строк, что у 01b, но с исходными позициями знаков.
    found: list[_Glyph] = []
    matrix = page.rotation_matrix
    budget = _CHARS
    for block in page.get_text("rawdict", flags=0)["blocks"]:
        budget -= 1
        if budget < 0:
            raise _Hold("text_budget")
        for line in block.get("lines", ()):
            spans = line["spans"]
            budget -= 1 + sum(1 + len(s["chars"]) for s in spans)
            if budget < 0:
                raise _Hold("text_budget")
            if pdf.Rect(line["bbox"]) not in clip:
                continue
            chars = [c for s in spans for c in s["chars"]]
            text = " ".join("".join(c["c"] for c in chars).split())
            if not _PRINT.fullmatch(text):
                continue
            if found:
                raise _Hold("ambiguous_label")
            if any(
                s.get("alpha") != 255
                or not (s.get("char_flags", 0) & 24)
                or s["color"] != 0
                for s in spans
            ):
                raise _Hold("unsupported_paint")
            for char in chars:
                if not char["c"].isspace():
                    found.append(
                        _Glyph(
                            ord(char["c"]),
                            pdf.Point(char["origin"]) * matrix,
                            pdf.Rect(char["bbox"]) * matrix,
                        )
                    )
    if not found:
        raise _Hold("missing_label")
    # MuPDF может присоединить наложенную цифру к той же строке. Нельзя
    # включать её в эталон и затем сравнивать наложение с самим собой.
    for i, glyph in enumerate(found):
        for earlier in found[:i]:
            overlap = glyph.box & earlier.box
            if min(overlap.width, overlap.height) > 0.01:
                raise _Hold("overlapping_glyphs")
    return found


def _black(cs: object, color: object) -> bool:
    # Не интерпретируем ICC, плашечные цвета и CMYK как DeviceRGB.
    if not cs or not mu.ll_fz_colorspace_is_device(cs):
        return False
    channels = {"DeviceGray": 1, "DeviceRGB": 3}.get(mu.ll_fz_colorspace_name(cs))
    return channels is not None and all(
        mu.floats_getitem(color, i) == 0 for i in range(channels)
    )


class _Reference(mu.FzDevice2):
    """Два независимых окна: чистая заливка и заливка с проверенным штрихом."""

    def __init__(
        self, glyphs: list[_Glyph], target: mu.FzDevice, base: mu.FzDevice
    ) -> None:
        mu.FzDevice2.__init__(self)
        mu.FzDevice2.use_virtual_fill_text(self)
        mu.FzDevice2.use_virtual_stroke_text(self)
        self.glyphs = glyphs
        self.target = target
        self.base = base
        self.filled: set[int] = set()
        self.stroked: set[int] = set()
        self.sources: dict[int, mu.FzText] = {}
        self.remaining = 2 * _CHARS
        self.error = ""

    def _matches(
        self, text: mu.fz_text, ctm: mu.fz_matrix, alpha: float, seen: set[int]
    ) -> bool:
        if self.error:
            return False
        raw = text.head
        matched = extra = 0
        while raw:
            self.remaining -= 1 + raw.len
            if self.remaining < 0:
                self.error = "glyph_budget"
                return False
            span = mu.FzTextSpan(raw)
            for i in range(raw.len):
                item = span.items(i)
                if item.ucs == 32:
                    continue
                pt = mu.fz_transform_point(
                    mu.fz_make_point(item.x, item.y), mu.FzMatrix(ctm)
                )
                for index, glyph in enumerate(self.glyphs):
                    if (
                        item.ucs == glyph.code
                        and abs(pt.x - glyph.origin.x) < 0.01
                        and abs(pt.y - glyph.origin.y) < 0.01
                    ):
                        if index in seen or item.gid <= 0 or alpha != 1:
                            self.error = "ambiguous_paint"
                            return False
                        seen.add(index)
                        matched += 1
                        break
                else:
                    extra += 1
            raw = raw.next
        if matched and extra:
            self.error = "mixed_text_operation"
        return bool(matched and not self.error)

    def fill_text(
        self,
        ctx: object,
        text: mu.fz_text,
        ctm: mu.fz_matrix,
        cs: object,
        color: object,
        alpha: float,
        params: object,
    ) -> None:
        if not self._matches(text, ctm, alpha, self.filled):
            return
        if not _black(cs, color):
            self.error = "unsupported_fill"
            return
        # У Tr=2 MuPDF передаёт один fz_text обеим операциям. Удерживаем
        # ссылку до конца прохода, чтобы исключить повторное использование
        # адреса чужой командой с теми же Unicode и позициями.
        source = mu.FzText(mu.ll_fz_keep_text(text))
        self.sources[source.m_internal_value()] = source
        for device in (self.base, self.target):
            mu.ll_fz_fill_text(
                device.m_internal,
                text,
                ctm,
                mu.ll_fz_device_rgb(),
                (0, 0, 0),
                alpha,
                params,
            )

    def stroke_text(
        self,
        ctx: object,
        text: mu.fz_text,
        stroke: mu.fz_stroke_state,
        ctm: mu.fz_matrix,
        cs: object,
        color: object,
        alpha: float,
        params: object,
    ) -> None:
        if self._matches(text, ctm, alpha, self.stroked):
            source = mu.FzText(mu.ll_fz_keep_text(text))
            if (
                source.m_internal_value() not in self.sources
                or not _black(cs, color)
                or not self.stroked <= self.filled
            ):
                self.error = "unsupported_stroke"
                return
            # Наибольшее растяжение CTM, включая сдвиг осей. Не допускаем
            # расширения штриха более чем на пиксель с каждой стороны.
            stretch = (
                hypot(ctm.a + ctm.d, ctm.b - ctm.c)
                + hypot(ctm.a - ctm.d, ctm.b + ctm.c)
            ) / 2
            if stroke.dash_len or not 0 < stroke.linewidth * stretch * _ZOOM <= 2:
                self.error = "unsupported_stroke_width"
                return
            mu.ll_fz_stroke_text(
                self.target.m_internal, text, stroke, ctm, cs, color, alpha, params
            )


def _components(samples: bytes, width: int, *, paper: bool) -> int:
    """Связность краски по восьми соседям, фона — по четырём, без рекурсии."""
    stride = width + 2
    grid = bytearray(stride * (len(samples) // width + 2))
    for y, start in enumerate(range(0, len(samples), width), 1):
        offset = y * stride + 1
        grid[offset : offset + width] = bytes(
            (v >= 128) == paper for v in samples[start : start + width]
        )
    steps = [-1, 1, -stride, stride]
    if not paper:
        steps.extend([-stride - 1, -stride + 1, stride - 1, stride + 1])
    count = 0
    for i, marked in enumerate(grid):
        if not marked:
            continue
        count += 1
        grid[i] = 0
        stack = [i]
        while stack:
            current = stack.pop()
            for step in steps:
                neighbor = current + step
                if grid[neighbor]:
                    grid[neighbor] = 0
                    stack.append(neighbor)
    return count


def _blank(bounds: pdf.IRect) -> mu.FzPixmap:
    result: mu.FzPixmap = mu.fz_new_pixmap_with_bbox(
        pdf.csRGB.this, pdf.JM_irect_from_py(bounds), mu.FzSeparations(), 0
    )
    mu.fz_clear_pixmap_with_value(result, 255)
    return result


def _compare(page: pdf.Page, glyphs: list[_Glyph]) -> str | None:
    zone = pdf.Rect(glyphs[0].box)
    for glyph in glyphs:
        zone.include_rect(glyph.box)
    zoom = pdf.Matrix(_ZOOM, _ZOOM)
    roi = zone + (-2, -2, 2, 2)
    bounds = (roi * zoom).irect
    if (
        roi not in page.rect
        or bounds.is_empty
        or max(bounds.width, bounds.height) > 4096
        or bounds.width * bounds.height > _PIXELS
        or roi.get_area() >= page.rect.get_area() / 2
    ):
        return "roi_budget_or_edge"
    if len(page.get_bboxlog()) > _OPERATIONS:
        return "operation_budget"
    reference, base = _blank(bounds), _blank(bounds)
    draw = mu.fz_new_draw_device(pdf.JM_matrix_from_py(zoom), reference)
    pure = mu.fz_new_draw_device(pdf.JM_matrix_from_py(zoom), base)
    device = _Reference(glyphs, draw, pure)
    try:
        mu.fz_run_page(page.this, device, mu.FzMatrix(), mu.FzCookie())
    finally:
        mu.fz_close_device(device)
        mu.fz_close_device(draw)
        mu.fz_close_device(pure)
    if device.error:
        return device.error
    if len(device.filled) != len(glyphs):
        return "missing_paint"
    ink = pdf.Pixmap("raw", reference).samples
    fill = pdf.Pixmap("raw", base).samples
    width = bounds.width
    if device.stroked:
        if any(b > a for a, b in zip(fill, ink, strict=True)):
            return "fill_erased"
        for paper in (False, True):
            if _components(fill[::3], width, paper=paper) != _components(
                ink[::3], width, paper=paper
            ):
                return "stroke_topology"
    for glyph in glyphs:
        cell = (glyph.box * zoom).irect
        if (
            cell.is_empty
            or cell not in bounds
            or not any(
                min(fill[3 * start : 3 * (start + cell.width) : 3]) == 0
                for y in range(cell.y0, cell.y1)
                for start in [(y - bounds.y0) * width + cell.x0 - bounds.x0]
            )
        ):
            return "weak_glyph"
    actual = page.get_pixmap(matrix=zoom, clip=roi, colorspace=pdf.csRGB)
    if pdf.IRect(actual.irect) != bounds:
        return "render_bounds"
    # Проверяем и пробелы между знаками, но не рамку за границей краски.
    pixels = actual.samples
    left, top, right, bottom = width, bounds.height, 0, 0
    for i, value in enumerate(ink[::3]):
        if value != 255:
            y, x = divmod(i, width)
            left, top = min(x, left), min(y, top)
            right, bottom = max(x + 1, right), max(y + 1, bottom)
    if not (0 < left < right < width and 0 < top < bottom < bounds.height):
        return "ink_edge"
    for y in range(top - 1, bottom + 1):
        start, end = y * width + left - 1, y * width + right + 1
        if ink[3 * start : 3 * end] != pixels[3 * start : 3 * end]:
            return "render_mismatch"
    return None


def veto(page: pdf.Page, clip: Window | None, prior: str | None) -> str | None:
    """Вернуть прежний или дополнительный отказ. None не подтверждает масштаб.

    clip — неизменённое окно 01b до поворота, prior — любой отказ предыдущих
    проверок, включая printed_scale_veto. При отказе PDF не открываем повторно.
    """
    if prior is not None:
        return prior
    if clip is None:
        return "no_plan"
    try:
        window = pdf.Rect(clip)
        if not all(map(isfinite, clip)) or window.is_empty or window.is_infinite:
            return "invalid_window"
        return _compare(page, _label(page, window))
    except _Hold as exc:
        return str(exc)
    except (
        mu.FzErrorBase,
        RuntimeError,
        ValueError,
        TypeError,
        LookupError,
        ArithmeticError,
        AttributeError,
    ):
        return "render_error"
