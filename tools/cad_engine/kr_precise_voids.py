"""Возврат отверстий, повреждённых округлением до миллиметра, из исходных масок."""

import math

from kr_recovery import _position
from shapely import Polygon


def _mm(ring):
    return [(round(x * 1000, 3), round(y * 1000, 3)) for x, y in ring]


def damaged(part):
    if len(part) < 2:
        return False
    shell, *holes = map(_mm, part)
    return not Polygon(shell, holes).is_valid and Polygon(shell).is_valid


def recover_part(part, original):
    """Точное преобразование в мм. Внешний контур и исправные кольца не сдвигаются."""
    if len(part) != len(original) or not damaged(part):
        return None
    shell, *holes = map(_mm, part)
    exact = [[(round(x, 3), round(y, 3)) for x, y in ring] for ring in original]
    if not Polygon(original[0], original[1:]).is_valid:
        return None
    for ring, raw in zip(part, exact, strict=True):
        if len(ring) != len(raw) or any(
            max(abs(x * 1000 - u), abs(y * 1000 - v)) > 0.50001
            for (x, y), (u, v) in zip(ring, raw, strict=True)
        ):
            return None
    # Соседи, имевшие общую точку, должны сохранять её в одной
    # системе точности. Уточняем только вовлечённые в конфликт кольца.
    source = [Polygon(r) for r in original[1:]]
    current = [Polygon(r) for r in holes]
    queue = [i for i, p in enumerate(current) if not p.is_valid]
    if not queue:
        return None
    changed = set(queue)
    error = 0.0
    while queue:
        i = queue.pop()
        real, precise = source[i], Polygon(exact[i + 1])
        if (
            not precise.is_valid
            or precise.area < 0.001
            or precise.minimum_clearance < 0.0005
            or real.boundary.hausdorff_distance(precise.boundary) > 0.001
        ):
            return None
        error += real.symmetric_difference(precise).area
        holes[i] = exact[i + 1]
        current[i] = precise
        for j, neighbor in enumerate(current):
            if j in changed:
                continue
            if (not precise.disjoint(neighbor) or not real.disjoint(source[j])) and (
                precise.relate(neighbor) != real.relate(source[j])
            ):
                changed.add(j)
                queue.append(j)
    repaired = Polygon(shell, holes)
    if not repaired.is_valid:
        return None
    original_shell, final_shell = Polygon(original[0]), Polygon(shell)
    for i in changed:
        if original_shell.relate(source[i]) != final_shell.relate(current[i]):
            return None
        for j in changed:
            if j < i and current[i].relate(current[j]) != source[i].relate(source[j]):
                return None
    replaced = sorted(i + 1 for i in changed)
    delta = repaired.area - Polygon(shell, list(map(_mm, part[1:]))).area
    # Эталон погрешности — корректные кольца PDF до миллиметрового
    # округления. Площадь самопересекающегося контура не является эталоном.
    if (
        not repaired.is_valid
        or not math.isfinite(delta)
        or not math.isfinite(error)
        or error > 100
    ):
        return None
    return [part[0], *[[(x / 1000, y / 1000) for x, y in ring] for ring in holes]], {
        "rings": replaced,
        "source_error_mm2": error,
        "delta_mm2": delta,
        "holes": len(holes),
        "accepted": False,
    }


def restore(model, doc, pdf_sha256):
    if model.accepted or model.source_sha256 != pdf_sha256:
        raise ValueError("different_source")
    evidence = {}
    shapes = dict(model.shapes_m)
    dirty = [key for key, parts in shapes.items() if any(damaged(p) for p in parts)]
    if not dirty:
        return model, evidence, []
    views, seats = _position(model, doc)
    pending = []
    for key in dirty:
        v, _, eid = key.partition(":")
        if v not in views:
            raise ValueError("missing_view")
        view = views[v]
        (element,) = (e for e in view.elements if e.id == eid)
        seat = seats[v][0].part(view, element)
        parts = list(shapes[key])
        for i, (part, raw) in enumerate(zip(parts, element.polygons_pt, strict=True)):
            if not damaged(part):
                continue
            if part != [seat.ring(view, ring) for ring in raw]:
                raise ValueError("wrong_mask")
            original = [
                [seat.point((view.scale * x, -view.scale * y)) for x, y in ring]
                for ring in raw
            ]
            check = recover_part(part, original)
            if check is None:
                pending.append(f"{key}:{i + 1}")
                continue
            parts[i], evidence[f"{key}:{i + 1}"] = check
        shapes[key] = parts
    return model.model_copy(update={"shapes_m": shapes}), evidence, pending
