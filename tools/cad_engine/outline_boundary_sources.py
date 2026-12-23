"""Офлайн-аудит пробелов 02c. Только штрихи исходного листа, без достройки."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

import numpy as np
import outline_fill_boundary as base
import outline_leaders
import outline_sections
import pymupdf as pdf
import shapely as sh
from cad_monolith import page_cache
from cad_monolith.axes import Window
from outline_even_odd import Vertex
from outline_fill_review import Report, _budget, _path
from shapely import LineString, Polygon
from shapely.geometry.base import BaseGeometry

type Cubic = tuple[Vertex, Vertex, Vertex, Vertex]
MAX_ERROR = 0.01
ANGLE = math.radians(1.5)


def _mid(a: Vertex, b: Vertex) -> Vertex:
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def _split(curve: Cubic, depth: int = 0) -> Iterator[Cubic]:
    """Де Кастельжо. В норме отклонение от хорды <= max|B''|/8."""
    a, b, c, d = curve
    error = 0.75 * max(
        math.hypot(p[0] - 2 * q[0] + r[0], p[1] - 2 * q[1] + r[1])
        for p, q, r in ((a, b, c), (b, c, d))
    )
    if error <= MAX_ERROR:
        yield curve
        return
    if depth >= 12:
        raise ValueError("curve_budget")
    ab, bc, cd = _mid(a, b), _mid(b, c), _mid(c, d)
    left, right = _mid(ab, bc), _mid(bc, cd)
    middle = _mid(left, right)
    yield from _split((a, ab, left, middle), depth + 1)
    yield from _split((middle, right, cd, d), depth + 1)


def _prove(curve: Cubic, a: base.Floats, tangent: base.Floats) -> bool:
    """Вся контрольная оболочка в полосе; производная в одном конусе.

    Одной близости хорды недостаточно. Монотонная проекция даёт непрерывное
    покрытие между концами, без использования колпачков и касательных.
    """
    x, y = tangent
    if any(abs((p[0] - a[0]) * y - (p[1] - a[1]) * x) > base.OFFSET for p in curve):
        return False
    sign = 0
    for p, q in pairwise(curve):
        u, v = q[0] - p[0], q[1] - p[1]
        dot = x * u + y * v
        if not dot or sign * dot < 0 or abs(x * v - y * u) > math.tan(ANGLE) * abs(dot):
            return False
        sign = 1 if dot > 0 else -1
    return True


@dataclass(frozen=True)
class _Piece:
    a: Vertex
    b: Vertex
    seq: int
    item: int
    pen: float
    kind: str
    eligible: bool
    curve: Cubic | None = None

    @property
    def key(self) -> tuple[int, int]:
        return self.seq, -1 if self.kind == "polyline" else self.item


def _pieces(
    page: pdf.Page, clip: Window, last_gray: int, leaders: set[int]
) -> list[_Piece]:
    window = pdf.Rect(clip)
    stack: list[tuple[int, BaseGeometry | None]] = []
    pieces: list[_Piece] = []
    gray_rect = ()
    for path in page_cache.drawings(page, extended=True):
        level = path["level"]
        while stack and stack[-1][0] >= level:
            stack.pop()
        if path["type"] == "clip":
            region = _path(path["items"], path.get("even_odd", False))
            stack.append((level, region))
            continue
        if path.get("seqno") == last_gray:
            gray_rect = tuple(path["rect"])
        if path["type"] not in ("s", "fs"):
            continue
        seq, pen = path["seqno"], path["width"]
        ok = (
            path["type"] == "s"
            and seq > last_gray
            and seq not in leaders
            and not (seq == last_gray + 1 and tuple(path["rect"]) == gray_rect)
            and path["stroke_opacity"] == 1
            and not path.get("layer")
            and path["dashes"] == "[] 0"
            and path["color"]
            and max(path["color"]) <= 0.1
            and 0.34 <= pen <= 0.8
            and level == len(stack)
        )
        items = path["items"]
        joined = (
            len(items) > 1
            and all(i[0] == "l" for i in items)
            and all(tuple(i[2]) == tuple(j[1]) for i, j in pairwise(items))
        )
        for index, item in enumerate(items):
            if item[0] not in ("l", "c"):
                continue
            coords = [(float(p.x), float(p.y)) for p in item[1:]]
            a, b = coords[0], coords[-1]
            if a == b:
                continue
            inside = pdf.Rect(path["rect"]) in window
            if item[0] == "c":
                for part in _split((a, coords[1], coords[2], b)):
                    if part[0] != part[-1]:
                        pieces.append(
                            _Piece(
                                part[0],
                                part[-1],
                                seq,
                                index,
                                pen,
                                "bezier",
                                bool(ok and inside and not stack),
                                part,
                            )
                        )
                    if len(pieces) > 80_000:
                        raise ValueError("curve_budget")
            elif stack:
                # Учитываем только одну доказанную видимую часть. Не подменяем
                # сложный clip его рамкой и не режем длинный штрих окном плана.
                visible: BaseGeometry = LineString([a, b])
                for _, mask in stack:
                    if mask is None:
                        break
                    visible = visible.intersection(mask)
                else:
                    if isinstance(visible, LineString) and not visible.is_empty:
                        u, v = visible.coords[0], visible.coords[-1]
                        strip = visible.buffer(pen / 2, cap_style="flat")
                        if (
                            u in window
                            and v in window
                            and all(
                                mask is not None and mask.covers(strip)
                                for _, mask in stack
                            )
                        ):
                            pieces.append(
                                _Piece(u, v, seq, index, pen, "clip", bool(ok))
                            )
                            continue
                pieces.append(_Piece(a, b, seq, index, pen, "clip_unknown", False))
            else:
                kind = "polyline" if joined else "combined"
                pieces.append(_Piece(a, b, seq, index, pen, kind, bool(ok and inside)))
    if len(pieces) > 80_000:
        raise ValueError("piece_budget")
    return pieces


@dataclass(frozen=True)
class _Evidence:
    pieces: list[_Piece]
    points: base.Floats
    tree: sh.STRtree
    aligned: list[list[tuple[float, float, int]]]
    qualified: set[tuple[int, int]]


def _align(fill: Polygon, ink: base._Strokes, pieces: list[_Piece]) -> _Evidence:
    points = np.array([(p.a, p.b) for p in pieces], dtype=float).reshape(-1, 2, 2)
    tree = sh.STRtree(sh.linestrings(points))
    augmented = replace(
        ink,
        points=points,
        tree=tree,
        widths=np.array([p.pen for p in pieces]),
        seq=np.array([p.seq for p in pieces], dtype=np.int64),
    )
    total: dict[tuple[int, int], float] = defaultdict(float)
    used: dict[tuple[int, int], float] = defaultdict(float)
    partial: dict[tuple[int, int], float] = defaultdict(float)
    bad = set()
    aligned = []
    # Верхняя оценка длины кривой — длина контрольной ломаной.
    for p in pieces:
        total[p.key] += sum(math.dist(a, b) for a, b in pairwise(p.curve or (p.a, p.b)))
        if not p.eligible:
            bad.add(p.key)
    projected: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for ring in [fill.exterior, *fill.interiors]:
        xy = np.asarray(ring.coords)
        delta = np.diff(xy, axis=0)
        lengths = np.linalg.norm(delta, axis=1)
        offsets = np.r_[0, lengths.cumsum()]
        tangent = delta / lengths[:, None]
        matches = base._matches(
            np.stack([xy[:-1], xy[1:]], axis=1), lengths, offsets, tangent, augmented
        )
        edges = np.searchsorted(offsets[1:], (matches.start + matches.end) / 2).clip(
            max=len(delta) - 1
        )
        spans = []
        for start, end, i, edge in zip(
            matches.start, matches.end, matches.source, edges, strict=True
        ):
            p = pieces[i]
            if p.curve is not None and not _prove(p.curve, xy[edge], tangent[edge]):
                continue
            spans.append((float(start), float(end), int(i)))
            if not p.eligible:
                continue
            # Параметр исходного примитива. Один его фрагмент не может
            # подтверждать сразу два параллельных ребра или два кольца.
            origin = offsets[edge] + (points[i, 0] - xy[edge]) @ tangent[edge]
            scale = (points[i, 1] - points[i, 0]) @ tangent[edge]
            u, v = (start - origin) / scale, (end - origin) / scale
            projected[int(i)].append((min(u, v), max(u, v)))
            used[p.key] += float(end - start)
        aligned.append(sorted(spans))
    for i, intervals in projected.items():
        p = pieces[i]
        prev = 0.0
        for a, b in sorted(intervals):
            if a < prev - 1e-8:
                bad.add(p.key)
            prev = max(prev, b)
    for spans in aligned:
        local: dict[tuple[int, int], float] = defaultdict(float)
        for a, b, i in spans:
            local[pieces[i].key] += b - a
        for key, value in local.items():
            partial[key] = max(partial[key], value)
    qualified = {
        p.key
        for p in pieces
        if p.key not in bad
        and total[p.key] >= 1
        and 0.9 * total[p.key] <= used[p.key] <= 1.01 * total[p.key]
        and (p.kind != "combined" or partial[p.key] < 0.9 * total[p.key])
    }
    return _Evidence(pieces, points, tree, aligned, qualified)


def _ends(verticals: list[Polygon]) -> sh.STRtree:
    """Контекст, не источник опоры. Только короткие стороны почти прямоугольных следов."""
    ends: list[LineString] = []
    for polygon in verticals:
        rect = polygon.minimum_rotated_rectangle
        if not isinstance(rect, Polygon) or polygon.area < 0.98 * rect.area:
            continue
        edges = [LineString([a, b]) for a, b in pairwise(rect.exterior.coords)]
        longest = max(e.length for e in edges)
        ends.extend(e for e in edges if e.length * 2 <= longest)
    return sh.STRtree(ends)


@dataclass(frozen=True)
class _Scene:
    evidence: _Evidence
    ink: base._Strokes
    text: sh.STRtree
    leader: sh.STRtree
    vertical: sh.STRtree
    ends: sh.STRtree
    unsupported: sh.STRtree
    chains: set[int]
    later: sh.STRtree
    later_seq: base.Ints


def _scene(
    page: pdf.Page, clip: Window, fill: Polygon, verticals: list[Polygon]
) -> _Scene:
    ink = base._sources(page, clip)
    survey = outline_leaders.survey(page, clip)
    leaders = [s for candidate in survey.candidates for s in candidate.strokes]
    leaders.extend(h.stem for h in survey.holds)
    pieces = _pieces(page, clip, ink.last_gray, {s.seqno for s in leaders})
    log = page.get_bboxlog()
    text = [sh.box(*rect) for kind, rect in log if kind in {"stroke-text", "fill-text"}]
    # Серия отдельных s — только диагностическая ломаная. Не склеиваем
    # примитивы в одно доказательство даже при совпадающих концах.
    chains = {
        s.seq
        for a, b in pairwise(pieces)
        if a.kind == b.kind == "combined"
        and a.b == b.a
        and a.pen == b.pen
        and b.seq == a.seq + 1
        for s in (a, b)
    }
    later = [
        (seq, sh.box(*rect))
        for seq, (kind, rect) in enumerate(log)
        if kind == "stroke-path" and seq > ink.last_gray
    ]
    unknown = [
        sh.box(*p["rect"])
        for p in page_cache.drawings(page, extended=True)
        if p["type"] in ("s", "fs") and any(i[0] not in ("l", "c") for i in p["items"])
    ]
    return _Scene(
        _align(fill, ink, pieces),
        ink,
        sh.STRtree(text),
        sh.STRtree([LineString([s.start_pt, s.end_pt]) for s in leaders]),
        sh.STRtree([v.boundary for v in verticals]),
        _ends(verticals),
        sh.STRtree(unknown),
        chains,
        sh.STRtree([g for _, g in later]),
        np.array([s for s, _ in later], dtype=np.int64),
    )


def _recover(
    data: base._Samples, index: int, scene: _Scene
) -> tuple[base._Samples, base.Ints, base.Ints]:
    """Новые целые интервалы старой сетки. Частично закрытая ячейка не добавляется."""
    evidence = scene.evidence
    cuts = data.boundaries
    seq = np.full(len(cuts) - 1, -1, dtype=np.int64)
    owner = seq.copy()
    aligned = seq.copy()
    ambiguous = np.zeros(len(seq), dtype=bool)
    witnesses = data.witnesses.copy()
    groups: dict[tuple[int, int], list[tuple[float, float, int]]] = defaultdict(list)
    for a, b, i in evidence.aligned[index]:
        p = evidence.pieces[i]
        aligned[
            np.searchsorted(cuts, a) : np.searchsorted(cuts, b, side="right") - 1
        ] = i
        if p.key in evidence.qualified:
            groups[p.key].append((a, b, i))
            witnesses.append((a, b, p.seq, p.item, round(p.pen, 5)))
    for spans in groups.values():
        merged: list[tuple[float, float, int]] = []
        for a, b, i in spans:
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]), i)
            else:
                merged.append((a, b, i))
        for a, b, i in merged:
            lo, hi = (
                np.searchsorted(cuts, a),
                np.searchsorted(cuts, b, side="right") - 1,
            )
            p = evidence.pieces[i]
            if hi > lo:
                ambiguous[lo:hi] |= seq[lo:hi] >= 0
                use = seq[lo:hi] < p.seq
                owner[lo:hi][use] = i
                seq[lo:hi][use] = p.seq
    add = (seq >= 0) & ~ambiguous
    exposed = add.copy()
    where = np.flatnonzero(add)
    points = sh.points(data.positions[where])
    cells, covers = scene.ink.covers.query(points)
    covered = where[cells]
    exposed[covered[scene.ink.cover_seq[covers] > seq[covered]]] = False
    cells, other = scene.later.query(points)
    crossed = where[cells]
    exposed[crossed[scene.later_seq[other] > seq[crossed]]] = False
    exposed[where[scene.text.query(points)[0]]] = False
    exposed[
        where[scene.leader.query(points, predicate="dwithin", distance=base.OFFSET)[0]]
    ] = False
    return (
        replace(
            data,
            raw=data.raw | add,
            vector=data.vector | add,
            exposed=data.exposed | exposed,
            witnesses=sorted(witnesses),
        ),
        owner,
        aligned,
    )


def _causes(
    data: base._Samples,
    scene: _Scene,
    missing: base.Flags,
    aligned: base.Ints,
    uninked_transition: base.Flags,
) -> dict[str, list[tuple[float, float]]]:
    """Ровно одна наблюдаемая причина на пробу. Это не семантическая классификация."""
    ids = np.flatnonzero(missing)
    points = sh.points(data.positions[ids])
    labels = np.full(len(ids), "unresolved", dtype="<U32")
    labels[uninked_transition[ids]] = "material_only"
    evidence = scene.evidence
    hit, idx = evidence.tree.query(points, predicate="dwithin", distance=1.0)
    if len(hit):
        vectors = evidence.points[idx, 1] - evidence.points[idx, 0]
        normal = np.abs(
            (vectors * data.normals[ids[hit]]).sum(axis=1)
        ) / np.linalg.norm(vectors, axis=1)
        labels[hit] = "oblique_near"
        near = normal <= math.sin(ANGLE)
        labels[hit[near]] = "offset_or_short"
        chain = np.array([evidence.pieces[i].seq in scene.chains for i in idx])
        labels[hit[chain]] = "chain_near"
        for kind in ("polyline", "clip", "clip_unknown", "bezier"):
            match = np.array([evidence.pieces[i].kind == kind for i in idx])
            labels[hit[match]] = kind + "_near"
    for j, i in enumerate(aligned[ids]):
        if i < 0:
            continue
        p = evidence.pieces[i]
        if p.key in evidence.qualified:
            labels[j] = "not_visible_or_partial"
        elif p.pen < 0.34:
            labels[j] = "thin"
        elif not p.eligible:
            labels[j] = "excluded_style_or_clip"
        elif p.kind == "combined":
            labels[j] = "short" if math.dist(p.a, p.b) < 1 else "overrun_or_ambiguous"
        else:
            labels[j] = p.kind + "_unproven"
    labels[data.raw[ids] & (aligned[ids] < 0)] = "raw_only"
    labels[data.vector[ids]] = "overpaint"
    labels[data.exposed[ids]] = "unstable_ink"
    for kind, tree in (
        ("other_primitive_bbox", scene.unsupported),
        ("vertical_side", scene.vertical),
        ("vertical_end", scene.ends),
        ("leader", scene.leader),
        ("text_bbox", scene.text),
    ):
        local = tree.query(points, predicate="dwithin", distance=base.OFFSET)[0]
        labels[local] = kind
    result = {}
    for label in np.unique(labels):
        mask = np.zeros(len(missing), dtype=bool)
        mask[ids[labels == label]] = True
        result[str(label)] = base._runs(data.boundaries, mask)
    return result


def _inspect(
    page: pdf.Page, clip: Window, fill: Polygon, verticals: list[Polygon]
) -> list[Report]:
    _budget(page, clip)
    scene = _scene(page, clip, fill, verticals)
    samples = []
    total = 0
    for index, ring in enumerate([fill.exterior, *fill.interiors]):
        data = base._samples(ring, index > 0, scene.ink)
        total += len(data.positions)
        if total > base.MAX_SAMPLES:
            raise ValueError("sample_budget")
        samples.append(data)
    positions = np.vstack([s.positions for s in samples])
    normals = np.vstack([s.normals for s in samples])
    renders = np.array(
        [base._render(page, clip, positions, normals, r, s) for r, s in base.RENDERS]
    )
    results = []
    start = 0
    for index, data in enumerate(samples):
        end = start + len(data.positions)
        dark, steps = renders[:, 0, start:end], renders[:, 1, start:end]
        start = end
        before = base._measure(data, dark, steps)
        updated, owner, aligned = _recover(data, index, scene)
        after = base._measure(updated, dark, steps)
        stable = dark.all(axis=0)
        missing = ~(updated.exposed & stable)
        gained = ~data.exposed & ~missing
        causes = _causes(
            data, scene, missing, aligned, steps.all(axis=0) & ~dark.any(axis=0)
        )
        gains = []
        for i in np.unique(owner[gained]):
            p = scene.evidence.pieces[i]
            gains.append(
                {
                    "kind": p.kind,
                    "seqno": p.seq,
                    "item": p.key[1],
                    "runs_pt": base._runs(data.boundaries, gained & (owner == i)),
                }
            )
        results.append(
            {
                "before": before,
                "after": after,
                "causes": causes,
                "gains": gains,
                "gap_before_pt": float(
                    np.diff(data.boundaries)[missing | gained].sum()
                ),
                "gap_after_pt": float(np.diff(data.boundaries)[missing].sum()),
            }
        )
    return results


def audit(
    source: Path, result: Path, snapshot: Path, *, expected_snapshot_sha256: str
) -> list[Report]:
    """Только доверенный неизменный снимок 02c. Не принимать новый список страниц."""
    payload = snapshot.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected_snapshot_sha256:
        raise ValueError("snapshot_sha256")
    archive = json.loads(payload)
    raw = result.read_bytes()
    masks = json.loads(raw)
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (
        hashlib.sha256(raw).hexdigest() != archive["result"]
        or digest != masks["source"]["pdf_sha256"]
        or hashlib.sha256(Path(outline_sections.__file__).read_bytes()).hexdigest()
        != archive["sections"]
    ):
        raise ValueError("source_binding")
    reports = []
    with pdf.open(source) as doc:
        for row, mask in zip(archive["rows"], masks["pages"], strict=True):
            n = row["page"]
            if (
                n != mask["page"]
                or row["accepted"] is not False
                or row["review_only"] is not True
            ):
                raise ValueError("page_binding")
            report: Report = {"page": n, "review_only": True, "accepted": False}
            reports.append(report)
            if "refusal" in row:
                report["refusal"] = row["refusal"]
                continue
            if (
                row["pdf_sha256"] != digest
                or row["result_sha256"] != archive["result"]
                or not row["verified_result"]
            ):
                raise ValueError("unverified")
            verticals = [
                Polygon(poly[0], poly[1:])
                for e in mask["elements"]
                if e["class"] == "vertical"
                for poly in e["polygons_pt"]
            ]
            rings = _inspect(
                doc[n - 1],
                tuple(row["clip_pt"]),
                sh.geometry.shape(row["geometry"]),
                verticals,
            )
            if (
                json.loads(json.dumps([r["before"] for r in rings]))
                != row["boundaries"]
            ):
                raise ValueError("baseline_changed")
            report.update(
                rings=rings, pdf_sha256=digest, snapshot_sha256=expected_snapshot_sha256
            )
    return reports
