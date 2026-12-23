"""КР13-20c. Диагностика проекций в параметре источника, не новая опора."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from itertools import pairwise
from math import fsum

import numpy as np
import outline_boundary_visibility as control
import outline_fill_boundary as b
import pymupdf as pdf
import shapely as sh
from cad_monolith import page_cache
from cad_monolith.axes import Window
from outline_fill_review import MAX_CONTOURS, Report, _budget
from shapely import LinearRing, Polygon


@dataclass(frozen=True)
class _Span:
    ring: int
    edge: int
    start: float
    end: float
    first: int
    stop: int
    overrun: bool


@dataclass(frozen=True)
class _Coverage:
    length: float
    union: float
    outer_only: float
    inner_only: float
    repeated: float
    tails: float
    between: float
    rings: int
    largest_unique_ring: float

    @property
    def reason(self) -> str:
        if self.repeated > 0:
            return "repeated"
        if self.union < 0.9 * self.length:
            return "short_shared" if self.rings > 1 else "short_single"
        if self.rings == 1 or self.largest_unique_ring >= 0.9 * self.length:
            return "single_sufficient"
        return "shared_90"


def _coverage(size: float, spans: list[_Span]) -> _Coverage:
    """Разбить ось на атомы. Общая точка на стыке не даёт общей длины."""
    events: dict[float, list[tuple[int, int]]] = defaultdict(list)
    if not spans or not 0 < size < float("inf"):
        raise ValueError("invalid_source")
    for s in spans:
        if not 0 <= s.start < s.end <= size:
            raise ValueError("invalid_projection")
        events[s.start].append((s.ring, 1))
        events[s.end].append((s.ring, -1))
    knots = sorted(events)
    active: Counter[int] = Counter()
    count = 0
    parts: dict[str, list[float]] = defaultdict(list)
    individual: dict[int, list[float]] = defaultdict(list)
    for left, right in pairwise(knots):
        for ring, delta in events[left]:
            active[ring] += delta
            count += delta
            if not active[ring]:
                del active[ring]
        if count == 0:
            key = "between"
        elif count > 1:
            key = "repeated"
        else:
            ring = next(iter(active))
            key = "outer" if ring == 0 else "inner"
            individual[ring].append(right - left)
        parts[key].append(right - left)
    outer, inner, repeat, between = (
        fsum(parts[k]) for k in ("outer", "inner", "repeated", "between")
    )
    union = fsum((outer, inner, repeat))
    tails = knots[0] + (size - knots[-1])
    if abs(union + between + tails - size) > 1e-7:
        raise ValueError("interval_balance")
    return _Coverage(
        size,
        union,
        outer,
        inner,
        repeat,
        tails,
        between,
        len({s.ring for s in spans}),
        max(map(fsum, individual.values()), default=0.0),
    )


@dataclass
class _Ring:
    data: b._Samples
    count: b.Ints
    owner: b.Ints


def _project(
    index: int,
    ring: LinearRing,
    ink: b._Strokes,
    sizes: b.Floats,
    owners: Counter[tuple[int, int]],
    sources: dict[int, list[_Span]],
) -> _Ring:
    data = b._samples(ring, index > 0, ink)
    xy = np.asarray(ring.coords)
    delta = np.diff(xy, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    offsets = np.r_[0, lengths.cumsum()]
    direction = delta / lengths[:, None]
    matches = b._matches(
        np.stack([xy[:-1], xy[1:]], axis=1), lengths, offsets, direction, ink
    )
    # Только для воспроизведения знаменателя 20b, не для зачёта источника.
    used = np.bincount(
        matches.source, weights=matches.end - matches.start, minlength=len(sizes)
    )
    over = (ink.seq > ink.last_gray) & (ink.widths >= 0.34) & (used < 0.9 * sizes)
    cuts = data.boundaries
    first, stop = (
        np.searchsorted(cuts, matches.start),
        np.searchsorted(cuts, matches.end),
    )
    # Конкурирует любая проекция, включая слабую и тонкую. Разностные
    # массивы исключают обход всех ячеек для каждого перекрывающего штриха.
    count = np.zeros(len(cuts), dtype=np.int64)
    np.add.at(count, first, 1)
    np.add.at(count, stop, -1)
    count = count.cumsum()[:-1]
    selected = over[matches.source]
    ids = np.zeros(len(cuts), dtype=np.int64)
    np.add.at(ids, first[selected], matches.source[selected] + 1)
    np.add.at(ids, stop[selected], -matches.source[selected] - 1)
    edges = np.searchsorted(offsets[1:], (matches.start + matches.end) / 2)
    for src, edge, a, z, lo, hi in zip(
        matches.source, edges, matches.start, matches.end, first, stop, strict=True
    ):
        j = int(src)
        owners[int(ink.seq[j]), int(ink.item[j])] += 1
        if ink.seq[j] <= ink.last_gray or ink.widths[j] < 0.34:
            continue
        p, q = ink.points[j]
        origin = offsets[edge] + (p - xy[edge]) @ direction[edge]
        scale = (q - p) @ direction[edge]
        if not scale:
            raise ValueError("degenerate_projection")
        u, v = sorted(((a - origin) / scale, (z - origin) / scale))
        if u < -1e-7 or v > 1 + 1e-7:
            raise ValueError("outside_source")
        sources[j].append(
            _Span(
                index,
                int(edge),
                float(max(0, u) * sizes[j]),
                float(min(1, v) * sizes[j]),
                int(lo),
                int(hi),
                bool(over[j]),
            )
        )
    return _Ring(data, count, ids.cumsum()[:-1] - 1)


def inspect(
    page: pdf.Page, clip: Window, fill: Polygon, *, pair_limit: int = 3_000_000
) -> tuple[list[Report], list[Report]]:
    """Парный повтор 20b и карта причин на той же сетке и тех же рендерах."""
    if not __debug__:
        raise RuntimeError("optimized_python")
    _budget(page, clip)
    log = page.get_bboxlog()
    if (
        len(log) > 100_000
        or len(fill.interiors) > MAX_CONTOURS
        or not fill.is_valid
        or not sh.box(*clip).contains_properly(fill)
    ):
        raise ValueError("invalid_fill_or_budget")
    budget = control._Pairs(left=min(pair_limit, control._Pairs.left))
    ink = b._sources(page, clip)
    ink = replace(
        ink,
        tree=control._Bounded(ink.tree, budget, 250_000),
        covers=control._Bounded(ink.covers, budget, 1_000_000),
    )
    sizes = np.linalg.norm(ink.points[:, 1] - ink.points[:, 0], axis=1)
    sources: dict[int, list[_Span]] = defaultdict(list)
    owners: Counter[tuple[int, int]] = Counter()
    rings = []
    total = 0
    for i, ring in enumerate([fill.exterior, *fill.interiors]):
        r = _project(i, ring, ink, sizes, owners, sources)
        total += len(r.data.positions)
        if total > b.MAX_SAMPLES or sum(owners.values()) > 250_000:
            raise ValueError("projection_budget")
        rings.append(r)
    coverage = {
        j: _coverage(float(sizes[j]), spans)
        for j, spans in sources.items()
        if any(s.overrun for s in spans)
    }
    guard = control._guard(page, clip, log, owners, budget)
    pos = np.vstack([r.data.positions for r in rings])
    normals = np.vstack([r.data.normals for r in rings])
    renders = np.array(
        [b._render(page, clip, pos, normals, rate, shift) for rate, shift in b.RENDERS]
    )
    start = 0
    results: list[Report] = []
    targets = []
    for r in rings:
        data = r.data
        end = start + len(data.positions)
        dark, steps = renders[:, 0, start:end], renders[:, 1, start:end]
        start = end
        stable = dark.all(axis=0)
        step = steps.all(axis=0)
        add, evidence = control._recover(data, guard, ink, stable, log)
        prior = b._measure(replace(data, exposed=data.exposed | add), dark, steps)
        target = stable & ~data.vector & (r.owner >= 0)
        targets.append(target)
        labels = np.full(len(target), "competing", dtype="<U32")
        for cell in np.flatnonzero(target & (r.count == 1)):
            j = int(r.owner[cell])
            labels[cell] = coverage[j].reason
        breakdown = {}
        lengths = np.diff(data.boundaries)
        for label in np.unique(labels[target]):
            mask = target & (labels == label)
            breakdown[str(label)] = {
                "length": float(lengths[mask].sum()),
                "transition": float(lengths[mask & step].sum()),
                "runs": b._runs(data.boundaries, mask),
            }
        results.append(
            {
                "base": b._measure(data, dark, steps),
                "control": prior,
                "evidence": evidence,
                "map": breakdown,
                "added_pt": 0.0,
                "accepted": False,
                "review_only": True,
            }
        )
    # Префиксные суммы: источник учитывается один раз независимо от числа
    # пересечённых колец. На конкурирующих ячейках не назначаем владельца.
    prefix = [np.r_[0, t.cumsum()] for t in targets]
    paths = {
        p["seqno"]: p["items"]
        for p in page_cache.drawings(page, extended=True)
        if p["type"] == "s"
    }
    primitives: list[Report] = []
    for j, c in coverage.items():
        hits = {
            s.ring
            for s in sources[j]
            if s.overrun and prefix[s.ring][s.stop] > prefix[s.ring][s.first]
        }
        if hits:
            primitives.append(
                {
                    "source": j,
                    "seq": int(ink.seq[j]),
                    "item": int(ink.item[j]),
                    "kind": paths[int(ink.seq[j])][int(ink.item[j])][0],
                    "points": ink.points[j].tolist(),
                    "targets": sorted(hits),
                    "reason": c.reason,
                    "coverage": asdict(c),
                    "spans": [asdict(s) for s in sources[j]],
                }
            )
    return results, primitives
