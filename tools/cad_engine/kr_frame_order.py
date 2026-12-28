"""Повтор того же PDF. Сохраняем приоритет опор, не меняя идентификаторы нового чтения."""

import json
from collections import defaultdict

from app.contracts.cad_monolith import MonolithPagesFile
from app.services import cad_sheet_building as building
from kr_axis_lock import fingerprint, solve


def _index(items, key):
    result = {}
    for value in items:
        k = key(value)
        if k in result:
            raise ValueError("ambiguous_frame")
        result[k] = value
    return result


def _bounds(r):
    bounds = tuple(r["bounds_norm"])
    if len(bounds) != 4 or not (
        0 <= bounds[0] < bounds[2] <= 1 and 0 <= bounds[1] < bounds[3] <= 1
    ):
        raise ValueError("invalid_bounds")
    return bounds


def _roi(old, new):
    def regions(p):
        items = p["diagnostics"].get("region_candidates") or []
        _index(items, lambda r: r["roi"])
        return _index(items, _bounds)

    a, b = regions(old), regions(new)
    if a.keys() != b.keys():
        raise ValueError("frame_changed")
    return {b[k]["roi"]: a[k]["roi"] for k in a}


def _element(e, remap):
    prefix, sep, tail = e["id"].partition("-")
    if sep and prefix.isdigit():
        return str(remap.get(int(prefix), int(prefix))) + sep + tail
    return e["id"]


def _order(old, new, key, remap):
    prev = _index(old, lambda x: key(x, {}))
    now = _index(new, lambda x: key(x, remap))
    if prev.keys() != now.keys():
        raise ValueError("members_changed")
    new[:] = [now[k] for k in prev]


def _views(data):
    doc = MonolithPagesFile.model_validate(data)
    planned = {p.page for p in doc.pages}
    masked = {p.page for p in doc.pages if p.status == "ok" and p.elements}
    views, _ = building._sheet_views(doc, masked, planned, defaultdict(list))
    result = {}
    while views:
        seats, _, anchor = building._seat(views, None)
        for v in views:
            if v.key in seats:
                grid = {
                    k: [*line.n, line.d] for k, line in seats[v.key][0].marks(v).items()
                }
                if v.key in result:
                    raise ValueError("duplicate_view")
                result[v.key] = (anchor, grid)
        views = [v for v in views if v.key not in seats]
    return result


def restore_order(previous: bytes, current: bytes):
    """Вход — две выгрузки масок одного документа. Возвращает новые маски и протокол."""
    old, new = json.loads(previous), json.loads(current)
    pdf = old["source"]["pdf_sha256"]
    if not pdf or pdf != new["source"]["pdf_sha256"]:
        raise ValueError("different_pdf")
    a, b = (_index(d["pages"], lambda p: p["page"]) for d in (old, new))
    if a.keys() != b.keys():
        raise ValueError("pages_changed")
    new["pages"] = [b[k] for k in sorted(b)]
    aliases = {}
    for page, p in b.items():
        prev = a[page]
        remap = _roi(prev, p)
        for i, j in remap.items():
            aliases[f"{page}.{i}"] = f"{page}.{j}"

        def sequence(item, name):
            diag = item["diagnostics"]
            if name == "views":
                return (diag.get("plan_views") or {}).get(name, [])
            if name == "elements":
                return item[name]
            return diag.get(name, [])

        for name in ("region_candidates", "views", "elements"):
            _order(
                sequence(prev, name),
                sequence(p, name),
                _element
                if name == "elements"
                else lambda x, m: m.get(x.get("roi"), x.get("roi")),
                remap,
            )
    was, now = _views(old), _views(new)
    report = {}
    for k, (anchor, grid) in now.items():
        source = aliases.get(k, k)
        if source not in was or was[source][0] != aliases.get(anchor, anchor):
            raise ValueError("anchor_changed")
        base = was[source][1]
        if not grid or fingerprint(base) != fingerprint(grid):
            raise ValueError("axis_changed")
        fit = solve(base, grid)
        report[k] = {
            "previous": source,
            "anchor": anchor,
            "axes": fingerprint(grid),
            "fit": fit,
        }
    if not report or {v["previous"] for v in report.values()} != set(was):
        raise ValueError("views_changed")
    return json.dumps(new, ensure_ascii=False).encode(), {
        "views": report,
        "pdf": pdf,
        "accepted": False,
    }
