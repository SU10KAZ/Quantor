"""Локальная диагностика видимости на неизменной сетке 02c."""

from collections import Counter
from dataclasses import dataclass, replace
from typing import Protocol

import numpy as np
import outline_fill_boundary as b
import outline_leaders
import pymupdf as pdf
import shapely as sh
from cad_monolith.axes import Window
from outline_fill_review import MAX_CONTOURS, Report, _budget
from shapely import LinearRing, Polygon

type Log = list[tuple[str, Window]]


@dataclass
class _Pairs:
    """Один счётчик на страницу для всех индексов, включая вызовы 02c."""

    left: int = 3_000_000
    batch: int = 500_000


class _Bounded(sh.STRtree):
    """Только векторные запросы 02c/20. Порядок индекса и входа не меняем."""

    def __init__(self, tree: sh.STRtree, budget: _Pairs, limit: int) -> None:
        super().__init__(tree.geometries)
        self.budget = budget
        self.limit = limit

    def query(
        self, geometry: object, predicate: str | None = None, distance: object = None
    ) -> b.Ints:
        if not isinstance(geometry, np.ndarray) or geometry.ndim != 1:
            raise ValueError("expected_vector_query")
        chunks: list[b.Ints] = []
        room = self.limit
        start = 0
        while start < len(geometry) and len(self):
            # Даже если совпадут все объекты, GEOS не вернёт больше
            # свободного остатка. Не помещается одна строка — отказ.
            capacity = min(room, self.budget.batch, self.budget.left)
            rows = capacity // len(self)
            if rows < 1:
                raise ValueError("visibility_pair_budget")
            part = geometry[start : start + rows]
            if predicate is None and distance is None:
                pairs = super().query(part)
            elif predicate == "dwithin" and isinstance(distance, float):
                pairs = super().query(part, predicate="dwithin", distance=distance)
            else:
                raise ValueError("unsupported_query")
            size = pairs.shape[1]
            room -= size
            self.budget.left -= size
            if size:
                pairs[0] += start
                chunks.append(pairs)
            start += len(part)
        if not chunks:
            return np.empty((2, 0), dtype=np.int64)
        return np.concatenate(chunks, axis=1)


def _known(gid: int, count: int) -> bool:
    return 0 < gid < count


class _Text(Protocol):
    head: object


def _glyphs(page: pdf.Page, log: Log) -> dict[int, list[Window]]:
    """Та же последовательность команд, что get_bboxlog. Не метрики шрифта."""
    m = pdf.mupdf
    replay: Log = []
    dev = pdf.JM_new_bbox_device(replay, False)
    original = dev.fill_text
    boxes: dict[int, list[Window]] = {}
    remaining = 250_000

    def trace(ctx: object, text: _Text, ctm: object, *args: object) -> None:
        nonlocal remaining
        seq = len(replay)
        original(ctx, text, ctm, *args)
        head = text.head
        parts: list[Window] = []
        while head:
            span = m.FzTextSpan(head)
            font = span.font()
            remaining -= span.m_internal.len + 1
            if remaining < 0 or font.fz_font_t3_procs() or not font.fz_font_ft_face():
                return
            for i in range(span.m_internal.len):
                item = span.items(i)
                if not _known(item.gid, font.m_internal.glyph_count):
                    return
                trm = span.trm()
                trm.e, trm.f = item.x, item.y
                rect = m.fz_bound_glyph(
                    font, item.gid, m.fz_concat(trm, m.FzMatrix(ctm))
                )
                parts.append((rect.x0, rect.y0, rect.x1, rect.y1))
            head = span.m_internal.next
        if not parts:
            return
        p = np.array(parts)
        if not np.isfinite(p).all() or (p[:, 2:] < p[:, :2]).any():
            return
        # Возвращаем каждой рамке весь запас fz_bound_text. Включаем
        # и пустые глифы. При несовпадении объединения оставляем вето.
        p += (-1, -1, 1, 1)
        hull = np.r_[p[:, :2].min(axis=0), p[:, 2:].max(axis=0)].astype(np.float32)
        if np.array_equal(hull, replay[seq][1]):
            boxes[seq] = [(x, y, u, v) for x, y, u, v in p]

    dev.fill_text = trace
    rotation = page.rotation
    try:
        if rotation:
            page.set_rotation(0)
        m.fz_run_page(page.this, dev, m.FzMatrix(), m.FzCookie())
        m.fz_close_device(dev)
    finally:
        dev.fill_text = original
        if rotation:
            page.set_rotation(rotation)
    if replay != log or remaining < 0:
        raise ValueError("text_binding_or_budget")
    return boxes


@dataclass(frozen=True)
class _Guard:
    tree: _Bounded
    seq: b.Ints
    leaders: set[int]
    reused: set[tuple[int, int]]


def _guard(
    page: pdf.Page,
    clip: Window,
    log: Log,
    owners: Counter[tuple[int, int]],
    budget: _Pairs,
) -> _Guard:
    boxes = _glyphs(page, log)
    survey = outline_leaders.survey(page, clip)
    leaders = [s for c in survey.candidates for s in c.strokes]
    leaders.extend(h.stem for h in survey.holds)
    seq = []
    shapes: list[Polygon | sh.LineString] = []
    for i, (kind, rect) in enumerate(log):
        for box in boxes.get(i, [rect]):
            shapes.append(sh.box(*box))
            # Не ослаблять запрет на текст, в том числе ранний.
            seq.append(len(log) if kind.endswith("-text") else i)
    for s in leaders:
        shapes.append(sh.LineString([s.start_pt, s.end_pt]))
        seq.append(len(log))
    return _Guard(
        _Bounded(sh.STRtree(shapes), budget, 1_000_000),
        np.asarray(seq, dtype=np.int64),
        {s.seqno for s in leaders},
        {k for k, n in owners.items() if n > 1},
    )


def _recover(
    data: b._Samples, guard: _Guard, ink: b._Strokes, stable: b.Flags, log: Log
) -> tuple[b.Flags, Report]:
    """Снять только ложное вето fill-text для единственного источника."""
    owner = np.full(len(stable), -1, dtype=np.int64)
    count = np.zeros_like(owner)
    for j, (a, z, s, i, _) in enumerate(data.witnesses):
        sl = slice(
            np.searchsorted(data.boundaries, a), np.searchsorted(data.boundaries, z)
        )
        count[sl] += 1
        if (
            s not in guard.leaders
            and (s, i) not in guard.reused
            and log[s][0] == "stroke-path"
        ):
            owner[sl] = j
    ids = np.flatnonzero(
        data.vector & ~data.exposed & stable & (count == 1) & (owner >= 0)
    )
    gains = []
    add = np.zeros_like(stable)
    guard.tree.limit = 1_000_000
    chunk = max(1, min(256, 1_000_000 // max(1, len(guard.seq))))
    for k in range(0, len(ids), chunk):
        batch = ids[k : k + chunk]
        # Вся ячейка, смещение и полуширина пера, пиксель самого
        # грубого рендера, обе соседние пробы на нормали.
        margin = (
            b.STEP / 2
            + 1 / min(r for r, _ in b.RENDERS)
            + np.maximum(np.abs(data.normals[batch]), b.OFFSET + 0.8 / 2)
        )
        centers = data.positions[batch]
        query = sh.box(*(centers - margin).T, *(centers + margin).T)
        cells, objs = guard.tree.query(query)
        guard.tree.limit -= len(cells)
        seq = np.array([data.witnesses[owner[t]][2] for t in batch])
        clear = np.ones(len(batch), dtype=bool)
        clear[cells[guard.seq[objs] > seq[cells]]] = False
        hits, idx = ink.covers.query(sh.points(centers))
        veto: dict[int, list[int]] = {}
        for t, s in zip(hits, ink.cover_seq[idx], strict=True):
            if s > seq[t]:
                veto.setdefault(int(t), []).append(int(s))
        for t in np.flatnonzero(clear):
            blockers = sorted(veto.get(int(t), []))
            if blockers and all(log[s][0] == "fill-text" for s in blockers):
                cell = batch[t]
                add[cell] = True
                gains.append((int(cell), int(owner[cell]), blockers))
    return add, {
        "gains": gains,
        "runs_pt": b._runs(data.boundaries, add),
        "gain_pt": float(np.diff(data.boundaries)[add].sum()),
    }


def _overrun(
    ring: LinearRing,
    ink: b._Strokes,
    data: b._Samples,
    owners: Counter[tuple[int, int]],
) -> b.Flags:
    xy = np.asarray(ring.coords)
    delta = np.diff(xy, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    m = b._matches(
        np.stack([xy[:-1], xy[1:]], axis=1),
        lengths,
        np.r_[0, lengths.cumsum()],
        delta / lengths[:, None],
        ink,
    )
    # До фильтра strong. Блокируем весь item даже при слабом совпадении
    # на другом кольце или нескольких проекциях внутри одного кольца.
    owners.update((int(ink.seq[j]), int(ink.item[j])) for j in m.source)
    used = np.bincount(m.source, weights=m.end - m.start, minlength=len(ink.seq))
    size = np.linalg.norm(ink.points[:, 1] - ink.points[:, 0], axis=1)
    long = (ink.widths >= 0.34) & (ink.seq > ink.last_gray) & (used < 0.9 * size)
    mask = np.zeros_like(data.raw)
    for a, z in zip(m.start[long[m.source]], m.end[long[m.source]], strict=True):
        mask[
            np.searchsorted(data.boundaries, a) : np.searchsorted(data.boundaries, z)
        ] = True
    return mask


def inspect(
    page: pdf.Page,
    clip: Window,
    fill: Polygon,
    trial: bool,
    *,
    pair_limit: int = 3_000_000,
) -> list[Report]:
    _budget(page, clip)
    log = page.get_bboxlog()
    if (
        len(log) > 100_000
        or len(fill.interiors) > MAX_CONTOURS
        or not fill.is_valid
        or not sh.box(*clip).contains_properly(fill)
    ):
        raise ValueError("invalid_fill_or_budget")
    budget = _Pairs(left=min(pair_limit, _Pairs.left))
    ink = b._sources(page, clip)
    ink = replace(
        ink,
        tree=_Bounded(ink.tree, budget, 250_000),
        covers=_Bounded(ink.covers, budget, 1_000_000),
    )
    samples = []
    owners: Counter[tuple[int, int]] = Counter()
    overruns = []
    total = 0
    rings = [fill.exterior, *fill.interiors]
    for i, ring in enumerate(rings):
        data = b._samples(ring, i > 0, ink)
        total += len(data.positions)
        if total > b.MAX_SAMPLES:
            raise ValueError("sample_budget")
        samples.append(data)
        overruns.append(_overrun(ring, ink, data, owners))
    pos = np.vstack([s.positions for s in samples])
    normals = np.vstack([s.normals for s in samples])
    renders = np.array(
        [b._render(page, clip, pos, normals, r, s) for r, s in b.RENDERS]
    )
    start = 0
    guard = _guard(page, clip, log, owners, budget) if trial else None
    results: list[Report] = []
    for long, data in zip(overruns, samples, strict=True):
        end = start + len(data.positions)
        dark, steps = renders[:, 0, start:end], renders[:, 1, start:end]
        start = end
        stable = dark.all(axis=0)
        step = steps.all(axis=0)
        lengths = np.diff(data.boundaries)
        bbox = data.vector & ~data.exposed
        kinds = np.full(len(lengths), "none", dtype="<U32")
        ids = np.flatnonzero(bbox)
        hits, objs = ink.covers.query(sh.points(data.positions[ids]))
        latest = np.full(len(ids), -1, dtype=np.int64)
        np.maximum.at(latest, hits, ink.cover_seq[objs])
        for j, k in zip(ids, latest, strict=True):
            kinds[j] = log[k][0]
        causes = np.full(len(lengths), "no_projection", dtype="<U32")
        causes[data.raw] = "other_vector_veto"
        causes[long] = "overrun"
        causes[data.vector] = "visible"
        causes[bbox] = kinds[bbox]
        causes[~stable] = "dark_failed"
        census = {}
        for key in np.unique(causes):
            keep = causes == key
            census[str(key)] = [
                float(lengths[keep & flag].sum())
                for flag in (step, ~step, bbox, long & ~data.vector)
            ]
        report: Report = {"before": b._measure(data, dark, steps), "census": census}
        if guard is not None:
            add, evidence = _recover(data, guard, ink, stable, log)
            exposed = data.exposed | add
            report.update(evidence)
            report["after"] = b._measure(replace(data, exposed=exposed), dark, steps)
        results.append(report)
    return results
