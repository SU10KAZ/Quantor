"""21b. Один офлайн-опыт только для отказа mixed_text_operation из 21."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from math import isfinite

import pymupdf as pdf
import pymupdf.mupdf as mu
from outline_caption_visibility import _OPERATIONS, _PIXELS, _ZOOM, _black, _blank, _Reference
from outline_stamp_identity import Reading, _Mark, _marks, inspect_page

MIXED = "mixed_text_operation"
_LIMIT = 4096
_MARGIN = 2
_INK = bytes([1] * 255 + [0])


@dataclass(frozen=True)
class Trial:
    prior: str | None
    hold: str | None
    checked: int = 0
    outsiders: int = 0
    spaces: int = 0


class _StopError(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise _StopError(reason)


def _fonts(page: pdf.Page) -> set[bytes]:
    fonts = page.get_fonts()
    _need(0 < len(fonts) <= 64, "font_budget")
    remaining = 32 * 1024**2
    hashes = set()
    for ref, _, kind, *_ in fonts:
        _need(ref > 0 and kind != "Type3", "font_type")
        data = page.parent.extract_font(ref)[3]
        remaining -= len(data)
        _need(bool(data) and remaining >= 0, "font_source")
        hashes.add(sha256(data).digest())
    return hashes


def _pixels(text: mu.FzText, ctm: mu.fz_matrix, params: object, bounds: pdf.IRect) -> bytes:
    surface = _blank(bounds)
    device = mu.fz_new_draw_device(pdf.JM_matrix_from_py(pdf.Matrix(_ZOOM, _ZOOM)), surface)
    try:
        mu.ll_fz_fill_text(
            device.m_internal, text.m_internal, ctm, mu.ll_fz_device_rgb(), (0, 0, 0), 1, params
        )
    finally:
        mu.fz_close_device(device)
    return pdf.Pixmap("raw", surface).samples[::3]


class _Separate(_Reference):
    """Отрисовываем только исходные заливки. Любая неоднозначность удерживает строку."""

    def __init__(
        self,
        marks: list[_Mark],
        gids: list[int],
        sources: set[bytes],
        guard: pdf.Rect,
        target: mu.FzDevice,
        base: mu.FzDevice,
    ) -> None:
        super().__init__([m.glyph for m in marks if m.glyph.code != 32], target, base)
        self.marks = marks
        self.gids = gids
        self.fonts = sources
        self.known: dict[int, mu.FzFont] = {}
        self.face: int | None = None
        self.guard = guard
        self.bounds = (guard * pdf.Matrix(_ZOOM, _ZOOM)).irect
        self.selected: set[int] = set()
        self.ink = 0
        self.clips = 0
        self.groups = 0
        self.complex = False
        self.checked = 0
        self.extra = 0
        self.spaces = 0
        mu.FzDevice2.use_virtual_clip_path(self)
        mu.FzDevice2.use_virtual_clip_stroke_path(self)
        mu.FzDevice2.use_virtual_clip_text(self)
        mu.FzDevice2.use_virtual_clip_stroke_text(self)
        mu.FzDevice2.use_virtual_clip_image_mask(self)
        mu.FzDevice2.use_virtual_pop_clip(self)
        mu.FzDevice2.use_virtual_begin_group(self)
        mu.FzDevice2.use_virtual_end_group(self)
        mu.FzDevice2.use_virtual_begin_mask(self)
        mu.FzDevice2.use_virtual_begin_tile(self)
        mu.FzDevice2.use_virtual_begin_layer(self)

    def clip_path(self, *args: object) -> None:
        self.clips += 1

    clip_stroke_path = clip_path
    clip_image_mask = clip_path

    def clip_text(self, *args: object) -> None:
        self.error = "text_clip"

    clip_stroke_text = clip_text

    def pop_clip(self, *args: object) -> None:
        self.clips -= 1

    def begin_group(self, *args: object) -> None:
        self.groups += 1

    def end_group(self, *args: object) -> None:
        self.groups -= 1

    def begin_mask(self, *args: object) -> None:
        self.complex = True

    begin_layer = begin_mask

    def begin_tile(self, *args: object) -> int:
        self.complex = True
        return 0

    def _font(self, raw: mu.fz_text_span) -> mu.FzFont:
        f = raw.font
        _need(bool(f and f.ft_face and not f.t3procs and f.buffer and f.name), "unknown_font")
        font = mu.FzFont(mu.ll_fz_keep_font(f))
        flags = f.flags
        _need(
            not (
                flags.fake_bold
                or flags.fake_italic
                or flags.ft_stretch
                or flags.ft_substitute
                or flags.invalid_bbox
            ),
            "font_flags",
        )
        key = font.m_internal_value()
        if key not in self.known:
            _need(0 < f.buffer.len <= 32 * 1024**2 and len(self.known) < 64, "font_budget")
            data = mu.ll_fz_buffer_storage_memoryview(f.buffer, False)
            _need(sha256(data).digest() in self.fonts, "font_digest")
            self.known[key] = font
        return font

    def _select(self, text: mu.fz_text, ctm: mu.fz_matrix) -> list[int | None]:
        indices: list[int | None] = []
        raw = text.head
        while raw:
            self.remaining -= raw.len + 1
            _need(self.remaining >= 0, "glyph_budget")
            span = mu.FzTextSpan(raw)
            for i in range(raw.len):
                item = span.items(i)
                p = mu.fz_transform_point(mu.fz_make_point(item.x, item.y), mu.FzMatrix(ctm))
                matches = [
                    j
                    for j, m in enumerate(self.marks)
                    if abs(m.glyph.origin.x - p.x) < 0.01 and abs(m.glyph.origin.y - p.y) < 0.01
                ]
                _need(len(matches) <= 1, "origin")
                indices.append(matches[0] if matches else None)
            raw = raw.next
        return indices

    def _split(
        self, text: mu.fz_text, ctm: mu.fz_matrix, params: object, indices: list[int | None]
    ) -> mu.FzText:
        _need(self.checked + len(indices) <= _LIMIT, "mixed_budget")
        wanted: mu.FzText = mu.fz_new_text()
        others = mu.fz_new_text()
        raw = text.head
        cursor = iter(indices)
        while raw:
            font = self._font(raw)
            span = mu.FzTextSpan(raw)
            _need(raw.wmode == 0 and raw.bidi_level == 0, "writing_mode")
            for i in range(raw.len):
                index = next(cursor)
                item = span.items(i)
                gid, code = item.gid, item.ucs
                _need(
                    0 < gid < raw.font.glyph_count
                    and 32 <= code <= 0x10FFFF
                    and chr(code).isprintable()
                    and mu.fz_encode_character(font, code) == gid,
                    "gid",
                )
                trm = mu.FzMatrix(raw.trm)
                trm.e, trm.f = item.x, item.y
                mat = mu.fz_concat(trm, mu.FzMatrix(ctm))
                _need(
                    all(isfinite(v) for v in (mat.a, mat.b, mat.c, mat.d, mat.e, mat.f))
                    and mat.b == mat.c == 0
                    and 0 < mat.a <= 256
                    and -256 <= mat.d < 0,
                    "matrix",
                )
                r = mu.fz_bound_glyph(font, gid, mat)
                extent = pdf.Rect(r.x0, r.y0, r.x1, r.y1)
                _need(
                    all(map(isfinite, (r.x0, r.y0, r.x1, r.y1))) and not extent.is_infinite,
                    "extent",
                )
                self.checked += 1
                self.spaces += int(code == 32)
                if index is None:
                    self.extra += 1
                    _need(code != ord("/"), "competing_fragment")
                    _need(
                        (mat.e, mat.f) not in self.guard
                        and not extent.intersects(self.guard)
                        and (code == 32 or not extent.is_empty),
                        "foreign_ink",
                    )
                else:
                    mark = self.marks[index]
                    if self.face is None:
                        self.face = font.m_internal_value()
                    _need(self.face == font.m_internal_value(), "different_face")
                    _need(
                        index not in self.selected
                        and code == mark.glyph.code
                        and gid == self.gids[index]
                        and mu.fz_font_name(font) == mark.font
                        and abs(mat.a - mark.size) < 0.01
                        and abs(mat.d + mark.size) < 0.01,
                        "trace",
                    )
                    self.selected.add(index)
                    single = mu.fz_new_text()
                    mu.fz_show_glyph(
                        single, font, trm, gid, code, 0, 0, raw.markup_dir, raw.language
                    )
                    pixels = _pixels(single, ctm, params, self.bounds)
                    if code == 32:
                        _need(min(pixels) == 255, "painted_space")
                    else:
                        cell = (mark.glyph.box * pdf.Matrix(_ZOOM, _ZOOM)).irect
                        _need(
                            not extent.is_empty
                            and extent in self.guard
                            and cell in self.bounds
                            and any(
                                0 in pixels[start : start + cell.width]
                                for y in range(cell.y0, cell.y1)
                                for start in [
                                    (y - self.bounds.y0) * self.bounds.width
                                    + cell.x0
                                    - self.bounds.x0
                                ]
                            ),
                            "weak_glyph",
                        )
                        mask = int.from_bytes(pixels.translate(_INK))
                        _need(not self.ink & mask, "ink_overlap")
                        self.ink |= mask
                dest = wanted if index is not None and code != 32 else others
                mu.fz_show_glyph(dest, font, trm, gid, code, 0, 0, raw.markup_dir, raw.language)
            raw = raw.next
        if others.m_internal.head:
            _need(min(_pixels(others, ctm, params, self.bounds)) == 255, "foreign_render")
        return wanted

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
        if self.error:
            return
        try:
            indices = self._select(text, ctm)
            if all(i is None for i in indices):
                return
            _need(self.clips == 0 and self.groups == 0 and not self.complex, "clip_or_group")
            _need(alpha == 1 and _black(cs, color), "paint")
            wanted = self._split(text, ctm, params, indices)
            if wanted.m_internal.head:
                super().fill_text(ctx, wanted.m_internal, ctm, cs, color, alpha, params)
        except _StopError as exc:
            self.error = str(exc)
        except (
            RuntimeError,
            ValueError,
            TypeError,
            ArithmeticError,
            LookupError,
            AttributeError,
            mu.FzErrorBase,
        ):
            self.error = "callback"


def _check(page: pdf.Page, prior: Reading, cover: bool) -> Trial:
    _need(prior == inspect_page(page, cover=cover), "snapshot")
    if prior.field is None or prior.geometry is None:
        raise _StopError("missing_field")
    frame = pdf.Rect(prior.field)
    marks = _marks(page, pdf.Rect(0, frame.y0, page.rect.width, frame.y1) if cover else frame)
    boxes = [m.glyph.box for m in marks if m.glyph.code != 32]
    _need(not any(a.x1 > b.x0 + 0.01 for a, b in pairwise(boxes)), "overlap")
    zone = pdf.Rect(boxes[0])
    for box in boxes:
        zone.include_rect(box)
    pad = 2 + _MARGIN
    guard = pdf.Rect(zone.x0 - pad, zone.y0 - pad, zone.x1 + pad, zone.y1 + pad)
    zoom = pdf.Matrix(_ZOOM, _ZOOM)
    bounds = (guard * zoom).irect
    _need(
        guard in page.rect
        and guard.get_area() < page.rect.get_area() / 2
        and max(bounds.width, bounds.height) <= 4096
        and bounds.width * bounds.height <= _PIXELS,
        "roi_budget_or_edge",
    )
    log = page.get_bboxlog()
    _need(len(log) <= _OPERATIONS, "operation_budget")
    commands = {m.operation for m in marks}
    for i, (kind, rect) in enumerate(log):
        if i in commands:
            _need(kind == "fill-text", "operation")
        elif (pdf.Rect(rect) * page.rotation_matrix).intersects(guard):
            raise _StopError("competing_paint")
    traces = page.get_texttrace()
    gids = []
    for mark in marks:
        hits = [
            gid
            for code, gid, origin, _ in traces[mark.span]["chars"]
            if code == mark.glyph.code
            and pdf.Point(origin) * page.rotation_matrix == mark.glyph.origin
        ]
        _need(len(hits) == 1, "trace_origin")
        gids.append(hits[0])
    sources = _fonts(page)
    ref, base = _blank(bounds), _blank(bounds)
    draw = mu.fz_new_draw_device(pdf.JM_matrix_from_py(zoom), ref)
    pure = mu.fz_new_draw_device(pdf.JM_matrix_from_py(zoom), base)
    dev = _Separate(marks, gids, sources, guard, draw, pure)
    try:
        mu.fz_run_page(page.this, dev, mu.FzMatrix(), mu.FzCookie())
    finally:
        mu.fz_close_device(dev)
        mu.fz_close_device(draw)
        mu.fz_close_device(pure)
    try:
        _need(not dev.error, dev.error)
        _need(
            dev.extra > 0
            and len(dev.selected) == len(marks)
            and len(dev.filled) == len(boxes)
            and not dev.stroked,
            "incomplete",
        )
        pixels = pdf.Pixmap("raw", ref).samples
        _need(pixels == pdf.Pixmap("raw", base).samples, "fill_changed")
        stride = 3 * bounds.width
        _need(
            min(pixels[:stride] + pixels[-stride:]) == 255
            and min(pixels[::stride] + pixels[stride - 3 :: stride]) == 255,
            "ink_edge",
        )
        actual = page.get_pixmap(matrix=zoom, clip=guard, colorspace=pdf.csRGB)
        _need(pdf.IRect(actual.irect) == bounds and actual.samples == pixels, "render_mismatch")
    except _StopError as exc:
        return Trial(MIXED, str(exc), dev.checked, dev.extra, dev.spaces)
    return Trial(MIXED, None, dev.checked, dev.extra, dev.spaces)


def recheck(page: pdf.Page, prior: Reading, *, cover: bool = False) -> Trial:
    if prior.hold != MIXED:
        return Trial(prior.hold, prior.hold)
    try:
        return _check(page, prior, cover)
    except _StopError as exc:
        return Trial(MIXED, str(exc))
    except (
        RuntimeError,
        ValueError,
        TypeError,
        ArithmeticError,
        LookupError,
        AttributeError,
        mu.FzErrorBase,
    ):
        return Trial(MIXED, "pdf_error")
