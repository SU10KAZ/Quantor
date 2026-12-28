"""Продолжение вертикали между двумя планами. Заливка служит только запретом."""

import re

from shapely import Point, Polygon, box, union_all


def outline(drawing):
    """Только замкнутые линейные подпути с чётно-нечётной заливкой."""
    rings = []
    line = []

    def finish():
        if line:
            if len(line) < 4 or line[0] != line[-1]:
                raise ValueError("open_technical_path")
            rings.append(Polygon(line))
            line.clear()

    for op, *part in drawing["items"]:
        if op == "l":
            a, b = map(tuple, part)
            if line and line[-1] != a:
                finish()
            if not line:
                line.append(a)
            line.append(b)
        elif op == "re":
            finish()
            rings.append(box(*part[0]))
        else:
            raise ValueError("unsupported_technical_path")
    finish()
    if not rings or (len(rings) > 1 and not drawing.get("even_odd")):
        raise ValueError("ambiguous_fill")
    area = Polygon()
    for r in rings:
        if not r.is_valid or r.area <= 0:
            raise ValueError("invalid_fill")
        area = area.symmetric_difference(r)
    return area


def obstacle(page, view, seat):
    # Проверяем локальную надпись у плиты отдельно от заголовка.
    (top,) = view.plan.tops_mm
    labels = []
    thickness = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            x, y, r, b = line["bbox"]
            pos = Point((x + r) / 2, (y + b) / 2)
            if re.fullmatch(r"[+-]\d+[.,]\d{3}", text):
                labels.append((pos, int(text.replace(",", "").replace(".", ""))))
            match = re.search(r"плиты\s+(\d{3})\b", text, re.IGNORECASE)
            if match:
                thickness.append((pos, int(match[1])))
    linked = {
        (p, z, mm) for p, z in labels for q, mm in thickness if p.distance(q) < 45
    }
    # Одна надпись может дублироваться в двух слоях PDF с субпиксельным сдвигом.
    if not linked or any(
        z != top or mm != next(iter(linked))[2] or p.distance(q) > 0.1
        for p, z, mm in linked
        for q, _, _ in linked
    ):
        raise ValueError("technical_label_conflict")
    label, _, mm = min(linked, key=lambda a: (a[0].x, a[0].y))
    drawings = page.get_drawings(extended=True)
    fills = []
    # При нескольких крупных серых полях связь подписи с планом неоднозначна.
    for i, d in enumerate(drawings):
        c = d.get("fill")
        if not c or not 0.80 < min(c) <= max(c) < 0.95 or max(c) - min(c) > 0.02:
            continue
        if d["rect"].get_area() < 5000:
            continue
        geom = outline(d)
        if d["level"]:
            if d["level"] != 1 or not i or drawings[i - 1]["type"] != "clip":
                raise ValueError("technical_clip")
            geom = geom.intersection(outline(drawings[i - 1]))
        fills.append(geom)
    if len(fills) != 1 or fills[0].distance(label) > 45 or fills[0].area < 5000:
        raise ValueError("technical_fill_conflict")

    def place(ring):
        return [
            (round(x * 1000), round(y * 1000))
            for x, y in seat.ring(view, list(ring.coords))
        ]

    parts = getattr(fills[0], "geoms", [fills[0]])
    # Не используем внутренние отверстия как разрешение на проход.
    if any(p.geom_type != "Polygon" for p in parts):
        raise ValueError("technical_parts")
    shape = union_all([Polygon(place(p.exterior)) for p in parts])
    if not shape.is_valid or shape.is_empty:
        raise ValueError("invalid_technical_obstacle")
    return shape, {
        "local_top_mm": top,
        "thickness_mm": mm,
        "title": view.plan.title,
        "note": view.plan.note,
        "parts": len(parts),
    }


def match(shape, lo, hi, kind, base, blocked, upper, items):
    if shape.distance(blocked) < 5:
        raise ValueError("possible_technical_plate")
    if shape.intersection(base).area < 0.999 * shape.area:
        raise ValueError("base_incomplete")
    hits = [(s, p) for s, p in upper if p.intersection(shape).area > 0]
    if len(hits) != 1:
        raise ValueError("ambiguous_continuation")
    s, p = hits[0]
    share = p.intersection(shape).area / max(shape.area, p.area)
    deviation = p.hausdorff_distance(shape)
    if s.kind != kind or share < 0.98 or deviation > 5 or s.z_bottom != hi:
        raise ValueError("profile_mismatch")
    if hi <= lo or any(
        s.z_top > lo and s.z_bottom < hi and p.intersection(shape).area > 0
        for s, p in items
    ):
        raise ValueError("body_clash")
    return {
        "next": s.key,
        "common_share": share,
        "deviation_mm": deviation,
        "clearance_mm": shape.distance(blocked),
    }


def context(pdf, lower, key, views, seats, items, lo):
    if key not in views:
        raise ValueError("missing_view")
    upper = views[key]
    plan = upper.plan
    if (
        len(plan.tops_mm) != 1
        or plan.source != "label"
        or plan.plates
        or plan.roi is not None
        or "тех" not in (plan.title or "").lower()
        or lower.plan.source != "label"
        or any(
            seats[k][0].tear
            or seats[k][0].dropped
            or seats[k][0].residual > 5
            or min(seats[k][0].common) < 2
            for k in [lower.key, key]
        )
    ):
        raise ValueError("unconfirmed_technical_view")
    hi = plan.tops_mm[0]
    if hi <= lo or any(
        lo < s.z_top <= hi and s.kind.endswith("slab") for s, _ in items
    ):
        raise ValueError("intervening_level")
    above = [
        (s, p)
        for s, p in items
        if s.z_bottom == hi and s.props["Вид"] == key and not s.kind.endswith("slab")
    ]
    if len(above) < 2:
        raise ValueError("missing_continuations")
    area, proof = obstacle(pdf[int(key) - 1], upper, seats[key][0])
    return hi, area, above, proof
