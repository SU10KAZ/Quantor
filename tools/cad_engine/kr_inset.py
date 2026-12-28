"""Повтор по техническому плану. Только векторная заливка с явным clip и своей сеткой."""

import itertools
import re
from math import isclose
from statistics import median

import pymupdf as fitz
from kr_section_pages import _MARK
from shapely import Point, Polygon, box


def _level(s):
    m = _MARK.fullmatch(s)
    if m:
        return (int(m[2]) * 1000 + int(m[3])) * (1 if m[1] == "+" else -1)


def clip_shape(items):
    points, holes = [], []
    for kind, *args in items:
        if kind == "re":
            holes.append(box(*args[0]))
        elif kind == "l":
            a, b = map(tuple, args)
            if points and points[-1] != a:
                raise ValueError("disconnected_clip")
            if not points:
                points.append(a)
            points.append(b)
        else:
            raise ValueError("unsupported_clip")
    if len(points) < 4 or points[-1] != points[0]:
        raise ValueError("open_clip")
    shape = Polygon(points, [list(p.exterior.coords) for p in holes])
    if not shape.is_valid or shape.area <= 0:
        raise ValueError("invalid_clip")
    return shape


def fit(primary, local, labels, words, scale):
    """Два пролёта в каждом направлении. Размер в своём интервале и совпадение имён осей."""
    controls = []
    for axis, (base, now) in enumerate(zip(primary, local, strict=True)):
        matching = sorted((pt, k) for k, pt in now.items() if k in base and k in labels)
        if len(matching) < 3:
            raise ValueError("insufficient_local_grid")
        for (a, k), (b, l) in itertools.pairwise(matching):
            length = (base[l] - base[k]) * scale
            if length <= 0 or b <= a:
                raise ValueError("axis_order")
            numbers = {
                int(s)
                for x, y, s in words
                if s.isdigit()
                and len(s) <= 6
                and a < (x, y)[axis] < b
                and isclose(int(s), length, abs_tol=5)
            }
            if len(numbers) != 1:
                raise ValueError("local_dimension_conflict")
            controls.append((k, l, numbers.pop(), b - a))
    ratio = sum(n * d for _, _, n, d in controls) / sum(
        d * d for _, _, n, d in controls
    )
    if any(abs(n - d * ratio) > 5 for _, _, n, d in controls):
        raise ValueError("inconsistent_scale")
    shift = []
    for base, now in zip(primary, local, strict=True):
        offsets = [
            base[k] - now[k] * ratio / scale
            for k in base.keys() & now.keys()
            if k in labels
        ]
        if (max(offsets) - min(offsets)) * scale > 5:
            raise ValueError("axis_residual")
        shift.append(median(offsets))
    return ratio, shift, controls


def find_inset(page, meta, view, seat):
    from cad_monolith.params import load_params
    from cad_monolith.pipeline import _region_page

    if seat.tear or meta.axes.tilt_deg or meta.axes.rotation_deg not in (0, 90):
        raise ValueError("unsupported_frame")
    words = [
        ((x + xx) / 2, (y + yy) / 2, s)
        for x, y, xx, yy, s, *_ in page.get_text("words")
    ]
    titles = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            if "технического пространства" in text.lower() and "схема" in text.lower():
                titles.extend(
                    (m[0], fitz.Rect(line["bbox"])) for m in _MARK.finditer(text)
                )
    if len(titles) != 1:
        raise ValueError("missing_unique_inset_title")
    label, title = titles[0]
    z = _level(label)
    found = []
    drawings = page.get_drawings(extended=True)
    for clip, fill in itertools.pairwise(drawings):
        if (
            clip["type"] != "clip"
            or fill["type"] != "f"
            or fill["level"] != clip["level"] + 1
        ):
            continue
        if not any(_level(s) == z and (x, y) in clip["scissor"] for x, y, s in words):
            continue
        if clip["scissor"].get_area() > page.rect.get_area() * 0.5:
            continue
        shape = clip_shape(clip["items"])
        if any(
            abs(a - b) > 0.1 for a, b in zip(shape.bounds, fill["rect"], strict=True)
        ):
            continue
        marks = [
            (s, x, y)
            for x, y, s in words
            if shape.contains(Point(x, y)) and _level(s) == z
        ]
        ts = [
            int(s.split("=")[1])
            for x, y, s in words
            if re.fullmatch(r"[тtТT]=[1-9]\d{1,3}", s) and shape.contains(Point(x, y))
        ]
        if len(marks) == len(ts) == 1:
            found.append((shape, ts[0], marks[0]))
    if len(found) != 1:
        raise ValueError("missing_unique_labeled_clip")
    shape, t, mark = found[0]
    # Рамка из заголовка, заливки и ближайших марок вне окна основной схемы.
    axes = meta.axes
    primary = (axes.x_pt, axes.y_pt)
    if axes.rotation_deg == 90:
        primary = primary[::-1]
    near = fitz.Rect(shape.bounds)
    margin = max(near.width, near.height) * 1.15
    marked = [
        (x, y)
        for x, y, s in words
        if s in view.marks and shape.distance(Point(x, y)) < margin
    ]
    if not marked:
        raise ValueError("no_inset_marks")
    for x, y in marked:
        near.include_point((x, y))
    near.include_rect(title)
    pad = min(near.width, near.height) * 0.065
    near = near + (-pad, -pad, pad, pad)
    rect = (near * page.rotation_matrix) & page.rect
    roi = [
        a / b
        for a, b in zip(rect, [page.rect.width, page.rect.height] * 2, strict=True)
    ]
    data = _region_page(page, page.number + 1, load_params(), [roi])["diagnostics"][
        "region_candidates"
    ][0]
    ax = data.get("axes")
    if not ax or data.get("multi_building"):
        raise ValueError("inset_grid_ambiguous")
    local = (ax["x_pt"], ax["y_pt"])
    if ax["rotation_deg"] == 90:
        local = local[::-1]
    ratio, offset, controls = fit(
        primary,
        local,
        set(data.get("line_confirmed_marks", [])),
        [(x, y, s) for x, y, s in words if (x, y) in near],
        view.scale,
    )

    def placed(ring):
        coords = [
            [x * ratio / view.scale + offset[0], y * ratio / view.scale + offset[1]]
            for x, y in ring.coords
        ]
        return [(round(x * 1000), round(y * 1000)) for x, y in seat.ring(view, coords)]

    profile = Polygon(placed(shape.exterior), [placed(h) for h in shape.interiors])
    if not profile.is_valid or profile.area <= 0:
        raise ValueError("inset_after_placement")
    return profile, {
        "top": z,
        "thickness": t,
        "scale": ratio,
        "controls": controls,
        "roi": roi,
        "label": mark,
        "holes": len(shape.interiors),
    }


def roof_details(page, base):
    """Два независимых узла с одинаковой цепочкой верх — размер — низ."""
    items = []
    for x, y, r, b, s, *_ in page.get_text("words"):
        p = fitz.Point((x + r) / 2, (y + b) / 2) * page.rotation_matrix
        items.append((s, p.x, p.y))
    refs = [(s, x, y) for s, x, y in items if re.fullmatch(r"(\d+)[-–]\1", s)]
    matches = {}
    for name, x, y in refs:
        area = [
            (s, a, b)
            for s, a, b in items
            if 0 < b - y < page.rect.height * 0.15
            and abs(a - x) < page.rect.width * 0.08
        ]
        for s, a, b in area:
            if _level(s) != base:
                continue
            for u, c, d in area:
                top = _level(u)
                if top is None or top <= base or d >= b:
                    continue
                if any(
                    v == str(top - base) and d < f < b and min(a, c) <= e <= max(a, c)
                    for v, e, f in area
                ):
                    matches.setdefault(name, set()).add(top)
    values = set().union(*matches.values())
    if len(values) != 1 or len(matches) < 2:
        raise ValueError("roof_sections_disagree_or_missing")
    return values.pop(), sorted(matches)
