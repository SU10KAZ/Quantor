"""Офлайн: поиск плана с повторными марками осей на соседних сечениях.

Результат — только окно для штатных проверок масштаба и геометрии.
Указанный в подписи масштаб не задаёт коэффициент пересчёта.
"""

import re
from dataclasses import replace
from typing import NamedTuple

import pymupdf
from cad_monolith import line_plans, page_cache
from cad_monolith.axes import DashTracks, Window, snap_axes, words
from cad_monolith.axis_markers import Bubble, Evidence, Marks, refine
from cad_monolith.params import Params
from cad_monolith.prefix_grid import isolate_prefix, prefix_grid
from monolith_axis_scale import local_printed

_SECTION = re.compile(
    r"(?:сечение|разрез)\s+([\dА-Я]+(?:\.\d+)?)\s*[-–—]\s*\1", re.IGNORECASE
)
_PLAN = re.compile(r"план\s+несущих\s+конструкций\b", re.IGNORECASE)
_PRINT = re.compile(r"[МM]\s*1\s*:\s*([1-9][0-9]{1,3})")
_COLON = re.compile(r"[:：∶﹕]")
_OTHER_PLAN = re.compile(
    r"\b(?:план|планы|планировка|схема|раскладка|plan)\b", re.IGNORECASE
)
_SHORT = re.compile(r"\d{1,2}")

# Лимиты на целый лист, не на префикс выдачи MuPDF. Учитываем повторные
# обходы слово × окружность, марка × графика и подпись × вид отдельно.
_TEXT = 65_536
_LINES = 4096
_PATHS = 25_000
_ITEMS = 60_000
_MARKS = 64
_PAIRS = 500_000


class Caption(NamedTuple):
    text: str
    bounds: Window

    @property
    def center_x(self) -> float:
        return (self.bounds[0] + self.bounds[2]) / 2

    def owns(self, label: "Caption") -> bool:
        _, y, _, v = self.bounds
        return (
            0 < label.bounds[1] - v <= 2 * (v - y)
            and abs(self.center_x - label.center_x) < (v - y) / 2
        )

    def overprints(self, other: "Caption") -> bool:
        # Повторный проход текста штампа: только тот же текст и все четыре
        # границы в пределах 1 % высоты шрифта, не соседняя строка.
        tol = (self.bounds[3] - self.bounds[1]) / 100
        return self.text == other.text and all(
            abs(a - b) <= tol for a, b in zip(self.bounds, other.bounds, strict=True)
        )


def _unresolved_ratio(caption: Caption, printed: list[Caption]) -> bool:
    # При разрыве даже между каждым знаком остаётся двоеточие. Не склеиваем
    # строки в порядке PDF: соседние записи могут относиться к разным видам.
    text = caption.text
    if _COLON.search(text):
        # Единственное обычное двоеточие между словами («Автор: ...»).
        # Один проход без поиска всех возможных начал слова.
        left_text, sep, right_text = text.partition(":")
        if not sep or _COLON.search(left_text) or _COLON.search(right_text):
            return True
        prefix, suffix = left_text.rstrip()[-2:], right_text.lstrip()[:2]
        if len(prefix) != 2 or len(suffix) != 2 or not (prefix + suffix).isalpha():
            return True
    # «М 1:10» + отдельная «0» выглядит как законченная подпись.
    if re.match(r"\d", caption.text):
        x, y, _, v = caption.bounds
        for label in printed:
            left, top, right, bottom = label.bounds
            height = bottom - top
            short = _SHORT.fullmatch(text)
            if short and x >= left and top <= (y + v) / 2 <= bottom:
                return True
            # Размеры выше/ниже подписи — другая строка. У переноса
            # знаменателя после двух цифр остаётся не более двух цифр.
            if not (
                left <= x <= right + height and top - height < v and y < bottom + height
            ):
                continue
            if top < v and y < bottom or short:
                return True
    return False


def _section_mark(mark: Bubble, sections: list[Caption]) -> Caption | None:
    """Марка под единственным ближайшим заголовком своей строки сечений."""
    above = [c for c in sections if c.bounds[3] < mark.y - mark.radius]
    if not above:
        return None
    bottom = max(c.bounds[3] for c in above)
    row = [
        c for c in above if c.bounds[1] < bottom and bottom - c.bounds[3] < mark.radius
    ]
    if not row:
        return None
    row.sort(key=lambda c: abs(mark.x - c.center_x))
    nearest = row[0]
    distance = abs(mark.x - nearest.center_x)
    if len(row) > 1 and abs(mark.x - row[1].center_x) - distance <= 2 * mark.radius:
        return None
    x, _, u, v = nearest.bounds
    return nearest if distance <= (u - x) / 2 + (mark.y - v) / 3 else None


def split(
    page: Window,
    main: list[Bubble],
    extras: list[Bubble],
    captions: list[Caption],
) -> Window | None:
    """В видимых координатах сечения должны быть снизу или справа, за зазором."""
    if (
        not main
        or not extras
        or len(main) + len(extras) > _MARKS
        or len(captions) > _LINES
        or sum(len(c.text) for c in captions) > _TEXT
    ):
        return None
    heads = [r for r in captions if _PLAN.match(r.text)]
    sections = [r for r in captions if _SECTION.fullmatch(r.text)]
    printed = [r for r in captions if _PRINT.fullmatch(r.text)]
    if (
        not sections
        or len(sections) > _MARKS
        or len(heads) > _MARKS
        or len(extras) > len(sections)
        or len(captions) * (len(printed) + len(sections) + len(heads)) > _PAIRS
        or len({h.text.casefold() for h in heads}) != 1
        or any(
            _OTHER_PLAN.search(
                c.text, match.end() if (match := _PLAN.match(c.text)) else 0
            )
            for c in captions
        )
        or len(printed) != len(sections) + 1
        or any(_unresolved_ratio(r, printed) for r in captions if r not in printed)
    ):
        return None
    owners = {_section_mark(r, sections) for r in extras}
    if None in owners or len(owners) != len(extras):
        return None
    options: list[Window] = []
    for axis in (0, 1):
        end = max((b.x, b.y)[axis] + b.radius for b in main)
        first = min(
            min(c.bounds[axis] for c in sections),
            min((r.x, r.y)[axis] - r.radius for r in extras),
        )
        if first <= end:
            continue
        edge = (end + first) / 2
        if any(c.bounds[axis] < edge < c.bounds[axis + 2] for c in captions):
            continue
        inside = [h for h in heads if h.bounds[axis + 2] <= edge]
        if len(inside) != 1:
            continue
        # Допускается уменьшенный повтор названия в штампе.
        height = inside[0].bounds[3] - inside[0].bounds[1]
        outside = [h for h in heads if h.bounds[axis] >= edge]
        if any(
            h.bounds[3] - h.bounds[1] >= height or not outside[0].overprints(h)
            for h in outside
        ):
            continue
        views = [*inside, *sections]
        if any(sum(c.owns(s) for s in printed) != 1 for c in views):
            continue
        if any(sum(c.owns(s) for c in views) != 1 for s in printed):
            continue
        if any((s.bounds[axis] < edge) != inside[0].owns(s) for s in printed):
            continue
        options.append(
            (page[0], page[1], edge, page[3])
            if axis == 0
            else (page[0], page[1], page[2], edge)
        )
    return options[0] if len(options) == 1 else None


def _section_graphics(mark: Bubble, owner: Caption, lines: list[pymupdf.Rect]) -> bool:
    """Вынос вверх от окружности и профиль между выносом и заголовком."""
    x, y, radius = mark.x, mark.y, mark.radius
    top, bottom = owner.bounds[3], y - radius
    tolerance = radius / 10
    vertical: list[tuple[float, float]] = []
    levels: list[float] = []
    for line in lines:
        if (
            line.height < tolerance
            and abs(line.y0 - y) <= tolerance
            and line.width >= radius
            and min(abs(line.x1 - x + radius), abs(line.x0 - x - radius)) <= tolerance
        ):
            return False  # Горизонтальная ось у боковой марки второй сетки.
        if line.y0 < top or line.y1 > bottom + tolerance:
            continue
        if (
            line.width < tolerance
            and abs(line.x0 - x) <= tolerance
            and abs(line.x1 - x) <= tolerance
            and line.height > 0
        ):
            vertical.append((line.y1, line.y0))
        if (
            line.height < tolerance
            and line.width >= 2 * radius
            and line.x0 <= owner.center_x + radius
            and line.x1 >= owner.center_x - radius
        ):
            levels.append(line.y0)
    # Вынесенная ось не обязана касаться плиты. Требуем, чтобы её
    # непрерывная или штриховая цепь дошла до обоих уровней профиля.
    reach = bottom
    for end, start in sorted(vertical, reverse=True):
        if reach - end > (tolerance if reach == bottom else radius):
            break
        reach = min(reach, start)
    covered = [v for v in levels if reach <= v <= bottom]
    return bool(covered) and max(covered) - min(covered) >= radius / 2


def _stamp(
    cuts: list[pymupdf.Rect],
    lines: list[pymupdf.Rect],
    size: pymupdf.Rect,
    main: list[Bubble],
    captions: list[Caption],
) -> bool:
    """Таблица штампа: общий левый край, сетка строк и примыкание к рамке."""
    left = min(r.x0 for r in cuts)
    top = min(r.y0 for r in cuts)
    border = top
    for start, end in sorted(
        (r.y0, r.y1) for r in lines if r.width < 0.1 and abs(r.x0 - left) < 0.1
    ):
        if start > border + 0.1:
            break
        border = max(border, end)
    return (
        left > max(b.x + b.radius for b in main)
        and top > size.height * 2 / 3
        and all(r.height < 0.1 and abs(r.x0 - left) < 0.1 for r in cuts)
        and len({round(r.y0) for r in cuts}) >= 4
        and sum(r.x1 >= size.width * 0.95 for r in cuts) >= 2
        and border >= size.height * 0.95
        and any(
            _PLAN.match(c.text) and c.bounds[0] > left and c.bounds[1] > top
            for c in captions
        )
    )


def _graphics(
    page: pymupdf.Page,
    region: Window,
    main: list[Bubble],
    extras: list[Bubble],
    captions: list[Caption],
    paths: list[page_cache.Record],
) -> bool:
    size, matrix = page.rect, page.rotation_matrix
    axis = 0 if region[2] < size.x1 else 1
    edge = region[axis + 2]
    lines: list[pymupdf.Rect] = []
    cuts: list[pymupdf.Rect] = []
    for path in paths:
        if path["type"] not in {"s", "f", "fs"}:
            continue
        rect = path["rect"] * matrix
        items = path["items"]
        stroke = path["type"] == "s" and path["stroke_opacity"] > 0
        single = stroke and len(items) == 1 and items[0][0] == "l"
        if single:
            lines.append(rect)
        pen = (path.get("width") or 0) / 2
        if not rect[axis] - pen <= edge <= rect[axis + 2] + pen:
            continue
        # Только контур рамки, не сплошной фон и не произвольный длинный штрих.
        if (
            stroke
            and len(items) == 1
            and items[0][0] == "re"
            and (
                rect.x0 <= size.width * 0.05
                and rect.x1 >= size.width * 0.95
                and rect.y0 <= size.height * 0.05
                and rect.y1 >= size.height * 0.95
            )
        ):
            continue
        if not single:
            return False
        cross = 1 - axis
        if (
            rect[axis] <= size[axis + 2] * 0.05
            and rect[axis + 2] >= size[axis + 2] * 0.95
            and rect[cross + 2] - rect[cross] < 0.1
            and (
                rect[cross] <= size[cross + 2] * 0.05
                or rect[cross] >= size[cross + 2] * 0.95
            )
        ):
            continue
        cuts.append(rect)
    if cuts and (axis != 0 or not _stamp(cuts, lines, size, main, captions)):
        return False
    sections = [c for c in captions if _SECTION.fullmatch(c.text)]
    for mark in extras:
        owner = _section_mark(mark, sections)
        if not owner or not _section_graphics(mark, owner, lines):
            return False
    return True


def _separated(
    page: pymupdf.Page,
    marks: Marks,
    local: Marks,
    p: Params,
    paths: list[page_cache.Record],
) -> Window | None:
    if set(marks) != set(local) or any(len(group) != 1 for group in local.values()):
        return None
    if any(len(set(group)) != len(group) for group in marks.values()):
        return None

    def rotate(b: Bubble) -> Bubble:
        p = pymupdf.Point(b.x, b.y) * page.rotation_matrix
        return Bubble(p.x, p.y, b.radius)

    main = [rotate(group[0]) for group in local.values()]
    extras = [
        rotate(b) for k, group in marks.items() for b in group if b not in local[k]
    ]
    captions: list[Caption] = []
    total = 0
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            total += 1 + sum(1 + len(s["text"]) for s in spans)
            if total > _TEXT or len(captions) >= _LINES:
                return None
            if any(
                s["text"].strip()
                and (not s.get("alpha") or not (s.get("char_flags", 0) & 24))
                for s in spans
            ):
                return None
            rect = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            text = " ".join("".join(s["text"] for s in line["spans"]).split())
            if text:
                captions.append(Caption(text, (rect.x0, rect.y0, rect.x1, rect.y1)))
    size = page.rect
    region = split((size.x0, size.y0, size.x1, size.y1), main, extras, captions)
    if region is None or not _graphics(page, region, main, extras, captions, paths):
        return None
    win = pymupdf.Rect(region) * page.derotation_matrix
    clip = win.x0, win.y0, win.x1, win.y1
    # Штатная проверка не должна потерять надпись плана при обрезке,
    # группировке блоков или несовпадении регулярного выражения.
    expected = [
        int(match[1])
        for c in captions
        if pymupdf.Rect(c.bounds) in pymupdf.Rect(region)
        and (match := _PRINT.fullmatch(c.text))
    ]
    return (
        clip
        if len(expected) == 1 and local_printed(page, clip, p) == expected
        else None
    )


def candidate(page: pymupdf.Page, p: Params) -> line_plans.Plan | None:
    """Вызывать после отказа line_plans.locate. Не изменяет исходную страницу."""
    text = page_cache.text(page)
    if (
        len(text) > _TEXT
        or not line_plans.is_line_plan(page)
        or line_plans.roof_floor_conflict(text)
    ):
        return None
    ws = line_plans._dot_words(words(page))
    if not ws or len(ws) > _MARKS:
        return None
    paths = page_cache.drawings(page, extended=True)
    if len(paths) > _PATHS:
        return None
    items = sum(len(path.get("items", ())) for path in paths)
    if items > _ITEMS or max(2 * len(paths), items) * len(ws) > _PAIRS:
        return None
    rect = page.rect * page.derotation_matrix
    marks = line_plans._dot_marks(paths, ws, (rect.x0, rect.y0, rect.x1, rect.y1))
    if sum(map(len, marks.values())) != len(ws) or prefix_grid(marks, p):
        return None
    isolated = isolate_prefix(marks, p)
    if not isolated:
        return None
    grid, local, _ = isolated
    clip = _separated(page, marks, local, p, paths)
    if clip is None or line_plans._dot_marks(paths, ws, clip) != local:
        return None
    matched: set[str] = set()
    tracks: DashTracks = {}
    x, y = snap_axes(grid, paths, p, clip_pt=clip, matched=matched, tracks=tracks)
    evidence = Evidence(local)
    refine(grid, evidence, x, y, p, matched, tracks)
    if set(local) != matched or evidence.warnings:
        return None
    grid = replace(
        grid,
        x_by_num=x,
        y_by_let=y,
        x_labels={n: s.replace("/", ".") for n, s in grid.x_labels.items()},
        y_labels={n: s.replace("/", ".") for n, s in grid.y_labels.items()},
    )
    xs, ys = list(x.values()), list(y.values())
    if grid.rotation_deg == 90:
        xs, ys = ys, xs
    net = (min(xs), min(ys), max(xs), max(ys))
    # Окно штриховки по line_plans.locate. Для заливки требуется весь вид.
    win = (
        max(rect.x0, net[0] - 28),
        max(rect.y0, net[1] - 28),
        min(rect.x1, net[2] + 28),
        min(rect.y1, net[3] + 28),
    )
    if pymupdf.Rect(win) not in pymupdf.Rect(clip):
        return None
    return line_plans.Plan(grid, clip, net, win)
