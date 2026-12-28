"""Плита с двумя толщинами и отметками: участки по собственным подписям и вектору листа.

Координаты — неповёрнутые PDF-пункты. Все результаты черновые (accepted=False). Граница участка
проверяется по частям: контур плиты, вырез или вертикаль; начерченная линия; край заливки.
Остальное считается просветом. Площадь без своей подписи отдаётся только подсказкой.
"""

import re
from collections import defaultdict
from math import isfinite
from typing import Any, Literal, NamedTuple, TypedDict

from shapely import MultiPolygon, Point, Polygon, make_valid, union_all
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge

Shape = Polygon | MultiPolygon
Level = Literal["high", "medium", "low", "hint"]

_ID = re.compile(r"(.*?)(uz|z)(\d+)")
_UPRIGHTS = frozenset({"vertical", "column", "wall", "pillar"})
# Перья — в долях самого ходового пера листа, как в генераторе масок.
_EDGE_PEN = 1.9
_BOLD_PEN = 6.5
_UNDERLAY_GRAY = 0.7
_EPS_PT = 0.05
_GRID_PT = 1e-4
_MIN_PIECE_MM2 = 5e4
_TONE_SHARE = 0.95
# Доля полосы вокруг участка, которую может занимать тот же тон: сглаживание стыков заливок.
_LEAK_SHARE = 0.05
_CONTACT_SHARE = 0.4
_MAX_GAPS = 20


class Part(TypedDict):
    shape: Shape
    top: int
    mm: int
    code: str
    accepted: Literal[False]
    evidence: dict[str, Any]


class _Zone(NamedTuple):
    key: str
    mm: int
    top: int
    label: tuple[float, float, float, float]
    closed: float | None
    shape: BaseGeometry


class _Sheet(NamedTuple):
    """Вектор листа вокруг одной плиты."""

    contour: BaseGeometry
    walls: BaseGeometry
    lines: list[tuple[BaseGeometry, float]]
    tones: dict[int, BaseGeometry]
    notes: list[Any]
    snap: float
    unit: float


def _polygons(g: BaseGeometry) -> list[Polygon]:
    parts = getattr(g, "geoms", [g])
    return [
        q
        for p in parts
        for q in (_polygons(p) if hasattr(p, "geoms") else [p])
        if isinstance(q, Polygon) and not q.is_empty
    ]


def _area(g: BaseGeometry) -> BaseGeometry:
    """Только площадная часть: касания после вычитаний дают точки и отрезки."""
    return union_all(_polygons(g)) if not g.is_empty else Polygon()


def _shape(element: dict[str, Any]) -> BaseGeometry:
    parts = []
    for rings in element["polygons_pt"]:
        p = Polygon(rings[0], rings[1:])
        parts.append(p if p.is_valid else make_valid(p))
    return _area(union_all(parts))


def _int(value: object) -> bool:
    return type(value) is int


def _numbers(value: object, count: int) -> bool:
    return (
        isinstance(value, (list, tuple))
        and len(value) == count
        and all(type(x) in (int, float) and isfinite(x) for x in value)
    )


def _scale(mask: dict[str, Any]) -> float | None:
    scale = mask.get("scale") or {}
    k = scale.get("mm_per_pt")
    confirmed = scale.get("confirmed") is True or scale.get("status") == "confirmed"
    return (
        k if confirmed and type(k) in (int, float) and isfinite(k) and k > 0 else None
    )


def _zone(element: dict[str, Any], slab: BaseGeometry) -> _Zone | None:
    d = element.get("details") or {}
    label = d.get("label_pt")
    if (
        element["class"] != "unresolved_zone"
        or d.get("reason") != "open_edge"
        or not _int(d.get("mm"))
        or d["mm"] <= 0
        or not _int(d.get("top_mm"))
        or not _numbers(label, 4)
    ):
        return None
    shape = _area(_shape(element).intersection(slab))
    if shape.is_empty:
        return None
    x0, y0, x1, y1 = label
    return _Zone(
        element["id"],
        d["mm"],
        d["top_mm"],
        (x0, y0, x1, y1),
        d.get("closed_share"),
        shape,
    )


def _read(page: Any, slab: BaseGeometry, walls: BaseGeometry, k: float) -> _Sheet:
    """Перья, заливки и подписи листа теми же правилами, что в генераторе масок."""
    from cad_monolith import page_cache
    from cad_monolith.params import load_params
    from cad_monolith.plate_zones import tones
    from cad_monolith.sheet_marks import Thin, dashed, segments, thickness_notes

    layered = page_cache.drawings(page, extended=True)
    paths = [p for p in layered if p["type"] not in ("clip", "group")]
    total: dict[float, float] = defaultdict(float)
    for s in segments(paths, 1.0):
        if s.gray <= 0.1:
            total[round(s.pen, 2)] += s.line.length
    pen = max(total, key=lambda w: total[w], default=0.0)
    cover = union_all([Polygon(p.exterior) for p in _polygons(slab)])
    near = cover.buffer(3)
    lines: list[tuple[BaseGeometry, float]] = []
    notes: list[Any] = []
    if pen > 0:
        segs = [s for s in segments(paths, pen) if near.intersects(s.line)]
        own = [s for s in segs if s.gray <= _UNDERLAY_GRAY and near.covers(s.line)]
        middle = [s for s in own if _EDGE_PEN <= s.pen <= _BOLD_PEN]
        lines = [(s.line, s.pen * pen) for s in middle if s.solid]
        # Пунктир склеен из штрихов; его толщина — самое тонкое перо, которым он бывает начерчен.
        lines += [(g, _EDGE_PEN * pen) for g in dashed(own)]
        pattern = re.compile(load_params().text("label_t_regex"))
        words = page_cache.words(page)
        notes = [
            n
            for n in thickness_notes(words, pattern, Thin(segs, walls))
            if any(cover.contains(Point(p)) for p in n.at)
        ]
    return _Sheet(
        union_all([slab.boundary, walls.boundary]),
        walls,
        lines,
        {tone: _area(g) for tone, g in tones(layered, cover).items()},
        notes,
        _snap(lines, pen),
        k * k,
    )


def _snap(lines: list[tuple[BaseGeometry, float]], pen: float) -> float:
    """Допуск стыковки — толщина линии, которой на этом листе чертят больше всего краёв."""
    total: dict[float, float] = defaultdict(float)
    for g, width in lines:
        total[round(width, 2)] += g.length
    return max(max(total, key=lambda w: total[w], default=pen), 2 * _EPS_PT)


def _separate(zones: list[_Zone], snap: float) -> tuple[list[_Zone], set[str]]:
    """Наложение уже линии отдаётся меньшему участку, шире — спор обоих."""
    result: list[_Zone] = []
    disputed: set[str] = set()
    for z in sorted(zones, key=lambda z: (z.shape.area, z.key)):
        shape = z.shape
        for other in result:
            common = _area(shape.intersection(other.shape))
            if common.is_empty:
                continue
            if not common.buffer(-snap / 2).is_empty:
                disputed |= {z.key, other.key}
            else:
                shape = _area(shape.difference(other.shape))
        result.append(z._replace(shape=shape))
    return result, disputed


def _close_seams(
    zones: list[_Zone], slab: BaseGeometry, known: BaseGeometry, snap: float
) -> tuple[list[_Zone], dict[str, float]]:
    """Полоски не шире линии между участком и соседом отходят участку с самым длинным касанием."""
    taken = union_all([known, *(z.shape for z in zones)])
    rest = _area(slab.difference(taken))
    wide = rest.buffer(-snap / 2 - _EPS_PT).buffer(
        snap / 2 + 2 * _EPS_PT, join_style="mitre"
    )
    extra: dict[str, list[BaseGeometry]] = defaultdict(list)
    for strip in _polygons(rest.difference(wide)):
        touch = [
            (
                round(strip.boundary.intersection(z.shape.buffer(_EPS_PT)).length, 1),
                z.key,
            )
            for z in zones
        ]
        # Равное касание у шва двух участков: хозяин по имени, чтобы повтор давал то же.
        length, key = max(touch, default=(0.0, ""))
        if length >= _CONTACT_SHARE * strip.length:
            extra[key].append(strip)
    result = [
        z._replace(
            shape=_area(
                union_all([z.shape, *extra[z.key]], grid_size=_GRID_PT).intersection(
                    slab
                )
            )
        )
        if z.key in extra
        else z
        for z in zones
    ]
    return result, {key: sum(g.area for g in gs) for key, gs in extra.items()}


def _runs(g: BaseGeometry) -> list[BaseGeometry]:
    lines = [
        p for p in getattr(g, "geoms", [g]) if p.geom_type == "LineString" and p.length
    ]
    if len(lines) < 2:
        return lines
    merged = linemerge(lines)
    return list(getattr(merged, "geoms", [merged]))


def _edge(shape: BaseGeometry, sheet: _Sheet, fill: BaseGeometry) -> dict[str, Any]:
    """Чем подтверждена каждая часть края. Порядок — от контура и линии к заливке."""
    border = shape.boundary
    reach = sheet.snap / 2 + _EPS_PT
    inner = border.difference(sheet.contour.buffer(reach))
    ink = [
        g.buffer(width / 2 + _EPS_PT)
        for g, width in sheet.lines
        if g.distance(inner) <= width / 2 + _EPS_PT
    ]
    undrawn = inner.difference(union_all(ink)) if ink else inner
    bare = undrawn if fill.is_empty else undrawn.difference(fill.boundary.buffer(reach))
    k = sheet.unit**0.5
    # Просвет не длиннее толщины линии — стык штрихов, а не разрыв.
    gaps = [g for g in _runs(bare) if g.length > sheet.snap]
    bridged = bare.length - sum(g.length for g in gaps)
    return {
        "total_mm": round(border.length * k),
        "contour_mm": round((border.length - inner.length) * k),
        "drawn_mm": round((inner.length - undrawn.length) * k),
        "fill_only_mm": round((undrawn.length - bare.length) * k),
        "bridged_mm": round(bridged * k, 1),
        "open_mm": round(sum(g.length for g in gaps) * k),
        "max_gap_mm": round(max((g.length for g in gaps), default=0.0) * k),
        "gaps_pt": [
            [round(v, 2) for v in g.interpolate(0.5, normalized=True).coords[0]]
            for g in sorted(gaps, key=lambda g: -g.length)[:_MAX_GAPS]
        ],
    }


def _tone(shape: BaseGeometry, slab: BaseGeometry, sheet: _Sheet) -> dict[str, Any]:
    """Тон участка, его доля внутри и доля того же тона в полосе сразу за краем."""
    hidden = union_all(
        [sheet.walls.buffer(0.5), *(n.frame.buffer(1) for n in sheet.notes)]
    )
    seen = shape.difference(hidden)
    if seen.area <= 0 or not sheet.tones:
        return {"tone": None, "inside": 0.0, "outside": 0.0}
    inside = {t: g.intersection(seen).area / seen.area for t, g in sheet.tones.items()}
    tone = max(inside, key=lambda t: inside[t])
    if not inside[tone]:
        return {"tone": None, "inside": 0.0, "outside": 0.0}
    # Отступ на полширины линии: край заливки под самой линией соседом не считается.
    ring = shape.buffer(2.5 * sheet.snap).difference(shape.buffer(sheet.snap / 2))
    ring = ring.intersection(slab).difference(hidden)
    leak = sheet.tones[tone].intersection(ring).area / ring.area if ring.area else 0.0
    return {"tone": tone, "inside": round(inside[tone], 4), "outside": round(leak, 4)}


def _note_values(shape: BaseGeometry, sheet: _Sheet) -> list[tuple[int, int | None]]:
    values = {
        (n.mm, None if n.top is None else round(n.top * 1000))
        for n in sheet.notes
        if any(shape.contains(Point(p)) for p in n.at)
    }
    return sorted(values, key=str)


def _clean(shape: BaseGeometry, unit: float) -> Shape | None:
    parts = [p for p in _polygons(shape) if p.area * unit >= _MIN_PIECE_MM2]
    if not parts:
        return None
    result = parts[0] if len(parts) == 1 else MultiPolygon(parts)
    return result if result.is_valid else None


def _level(reasons: list[str], tone: dict[str, Any]) -> Level:
    if not reasons:
        return "high"
    clear = tone["inside"] >= _TONE_SHARE and tone["outside"] <= _LEAK_SHARE
    return "medium" if reasons == ["edge_by_fill"] and clear else "low"


def _part(
    shape: Shape,
    mm: int,
    top: int,
    code: str,
    level: Level,
    reasons: list[str],
    unit: float,
    **evidence: Any,
) -> Part:
    return Part(
        shape=shape,
        top=top,
        mm=mm,
        code=code,
        accepted=False,
        evidence={
            "level": level,
            "reasons": reasons,
            "area_m2": round(shape.area * unit / 1e6, 3),
            **evidence,
        },
    )


def _labelled(
    zone: _Zone, slab: BaseGeometry, sheet: _Sheet, disputed: bool, seam: float
) -> Part | None:
    shape = _clean(zone.shape, sheet.unit)
    if shape is None:
        return None
    tone = _tone(shape, slab, sheet)
    fill = sheet.tones.get(tone["tone"], Polygon())
    edge = _edge(shape, sheet, fill)
    values = _note_values(shape, sheet)
    reasons = []
    if disputed:
        reasons.append("zone_overlap")
    if (zone.mm, zone.top) not in values:
        reasons.append("label_not_confirmed")
    if any(mm != zone.mm or top not in (None, zone.top) for mm, top in values):
        reasons.append("label_conflict")
    if edge["open_mm"]:
        reasons.append("open_edge")
    if edge["fill_only_mm"] > sheet.snap * sheet.unit**0.5:
        reasons.append("edge_by_fill")
    return _part(
        shape,
        zone.mm,
        zone.top,
        f"split:{zone.key}",
        _level(reasons, tone),
        reasons,
        sheet.unit,
        source=zone.key,
        label_pt=list(zone.label),
        notes=[list(v) for v in values],
        source_closed_share=zone.closed,
        source_area_m2=round(zone.shape.area * sheet.unit / 1e6, 3),
        seam_m2=round(seam * sheet.unit / 1e6, 4),
        snap_pt=round(sheet.snap, 3),
        edge=edge,
        fill=tone,
    )


def _remaining(
    rest: BaseGeometry,
    key: str,
    plate: dict[str, Any],
    tops: list[Any],
    parts: list[Part],
    sheet: _Sheet,
) -> list[Part]:
    """Площадь вне участков. Своя подпись или подсказка, но не перенос соседней выноски."""
    by_tone: dict[int, set[tuple[int, int]]] = defaultdict(set)
    for p in parts:
        fill = p["evidence"]["fill"]
        if fill["tone"] is not None and fill["inside"] >= _TONE_SHARE:
            by_tone[fill["tone"]].add((p["mm"], p["top"]))
    result: list[Part] = []

    def add(piece: BaseGeometry, reason: str, mm: int, top: int, level: Level) -> None:
        shape = _clean(piece, sheet.unit)
        if shape is None:
            return
        fill = sheet.tones.get(_tone(shape, rest, sheet)["tone"], Polygon())
        code = f"split:{key}:rest{len(result) + 1}"
        edge = _edge(shape, sheet, fill)
        result.append(
            _part(
                shape, mm, top, code, level, [reason], sheet.unit, source=key, edge=edge
            )
        )

    for piece in _polygons(rest):
        if piece.area * sheet.unit < _MIN_PIECE_MM2:
            continue
        values = _note_values(piece, sheet)
        if values:
            mm, top = values[0]
            # Подпись внутри, но границу с соседями задают уже найденные участки.
            if len(values) == 1 and top is not None:
                add(piece, "bounded_by_neighbours", mm, top, "low")
            continue
        left: BaseGeometry = piece
        for tone, known in sorted(by_tone.items()):
            same = _area(piece.intersection(sheet.tones[tone].buffer(1).buffer(-1)))
            left = _area(left.difference(same))
            if len(known) == 1:
                mm, top = next(iter(known))
                add(same, "same_tone_without_label", mm, top, "hint")
        guess = plate.get("candidate_mm")
        if _int(guess) and guess > 0 and len(tops) == 1 and _int(tops[0]):
            add(left, "no_own_label", guess, tops[0], "hint")
    return result


def _plate(
    page: Any,
    elements: dict[str, dict[str, Any]],
    key: str,
    view: dict[str, Any],
    k: float,
) -> list[Part]:
    plate = view["plates"][key]
    host = elements.get(key)
    if host is None or host["class"] not in ("slab", "foundation"):
        return []
    prefix = key[: key.rfind("-") + 1]
    wanted = {
        "uz": set(plate.get("unresolved") or ()),
        "z": set(plate.get("zones") or ()),
    }
    own = [
        e
        for e in elements.values()
        if (m := _ID.fullmatch(e["id"]))
        and m[1] == prefix
        and int(m[3]) in wanted[m[2]]
    ]
    holes = union_all(
        [_shape(e) for e in elements.values() if e["class"] == "slab_hole"]
    )
    slab = _area(_shape(host).difference(holes))
    zones = [z for e in own if (z := _zone(e, slab))]
    if not zones:
        return []
    # У пустого объединения нет границы, поэтому пустой многоугольник.
    walls = _area(
        union_all([_shape(e) for e in elements.values() if e["class"] in _UPRIGHTS])
    )
    sheet = _read(page, slab, walls, k)
    names = {z.key for z in zones}
    known = union_all([_shape(e) for e in own if e["id"] not in names])
    zones = [z._replace(shape=_area(z.shape.difference(known))) for z in zones]
    zones, disputed = _separate(zones, sheet.snap)
    zones, seams = _close_seams(zones, slab, known, sheet.snap)
    parts = [
        p
        for z in sorted(zones, key=lambda z: z.key)
        if (p := _labelled(z, slab, sheet, z.key in disputed, seams.get(z.key, 0.0)))
    ]
    rest = _area(slab.difference(union_all([known, *(z.shape for z in zones)])))
    return parts + _remaining(rest, key, plate, view.get("tops_mm") or [], parts, sheet)


def recover(page: Any, mask: dict[str, Any]) -> list[Part]:
    """Участки плит страницы с несколькими толщинами. Автоматически ничего не принимается.

    evidence.level: high — край целиком на контуре и линиях; medium — часть края видна только
    по чёткой заливке; low — есть просвет или спор; hint — своей подписи нет, в модель не ставить.
    """
    k = _scale(mask)
    if k is None:
        return []
    rows = mask.get("elements") or []
    elements = {e["id"]: e for e in rows if e.get("polygons_pt")}
    if len(elements) != sum(bool(e.get("polygons_pt")) for e in rows):
        return []
    views = ((mask.get("diagnostics") or {}).get("plan_views") or {}).get("views") or []
    return [
        part
        for view in views
        for key in view.get("plates") or {}
        for part in _plate(page, elements, key, view, k)
    ]
