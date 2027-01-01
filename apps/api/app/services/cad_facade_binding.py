"""Детерминированная привязка фасадов к собранному зданию (ADR-0048, ADR-0082)."""

from __future__ import annotations

import cmath
import math
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import groupby, pairwise
from uuid import UUID, uuid5

from app.contracts.cad_facades import FacadeViewRead
from app.contracts.cad_facades_v2 import FacadeBindingRead, FacadeElementV2
from app.contracts.cad_sections import SectionPageFile
from app.services import cad_facade_geometry as geo
from app.services import cad_facade_windows as fw
from app.services.cad_building3d_windows import glazing_planes
from app.services.cad_facade_geometry import Data, Fit, Plan, Segment

STOREY_MISMATCH = "facade_storey_elevation_mismatch"
SECTION_MISMATCH = "facade_section_window_mismatch"
CONFLICT = "facade_duplicate_view_conflict"
DUPLICATE = "facade_duplicate_view"
Z_TOL = fw.HEIGHT_CONFLICT_MM


@dataclass(frozen=True, slots=True)
class Source:
    view: FacadeViewRead
    revision_created_at: datetime
    created_at: datetime

    @property
    def priority(self) -> tuple[bool, bool, bool, datetime]:
        v = self.view
        return (
            v.status == "accepted",
            v.body == "vector",
            v.scale_status == "fitted",
            self.revision_created_at,
        )


def _elements(view: FacadeViewRead) -> list[FacadeElementV2]:
    if view.body == "raster":
        return []
    if view.elements_v2:
        return [e for e in view.elements_v2 if e.status != "rejected"]
    return [
        FacadeElementV2(
            element_id=f"window-{i}",
            element_kind="window",
            bbox=w.bbox,
            z_bottom_mm=w.z_bottom_mm,
            z_top_mm=w.z_top_mm,
        )
        for i, w in enumerate(view.windows)
    ]


def _compatible(a: str | None, b: str | None) -> bool:
    return not a or not b or fw._norm(a) == fw._norm(b)


def _storeys(view: FacadeViewRead, plans: Sequence[Plan], issues: list[Data]) -> list[Data]:
    """Пары отметок опираются на подписи этажей, на растре требуются острия в векторах."""
    tips = {m.value_mm for m in view.marks if m.tip is not None and m.used}
    levels = {
        (f.mark_mm, f.floor)
        for f in view.floors
        if f.mark_mm is not None and (view.body == "vector" or f.mark_mm in tips)
    }
    if view.body == "raster" and len(tips) < 2:
        return []
    known: dict[int, set[int]] = defaultdict(set)
    heights: dict[int, set[int]] = defaultdict(set)
    for p in plans:
        if p.number is not None and p.floor.elevation_known:
            z = p.floor.opening_floor_z_mm
            known[p.number].add(p.floor.base_z_mm if z is None else z)
            if p.floor.floor_height_known or p.floor.floor_height_source == "derived_stack":
                heights[p.number].add(p.floor.floor_height_mm)
    if view.body == "raster":
        # Острие без подписи можно отнести к этажу только при единственной опоре в стопке.
        labelled = {z for z, _ in levels}
        candidates: dict[int, list[int]] = defaultdict(list)
        for tip in sorted(tips - labelled):
            matches = [n for n, zs in known.items() if any(abs(z - tip) <= Z_TOL for z in zs)]
            if len(matches) == 1:
                candidates[matches[0]].append(tip)
        for matched, values in candidates.items():
            if len(values) == 1 and not any(n == matched for _, n in levels):
                levels.add((values[0], matched))
    ordered = sorted(levels, key=lambda item: (item[0], str(item[1])))
    result: list[Data] = []
    for z, number in ordered:
        row: Data = {"floor": number, "elevation_mm": z, "source": "observed"}
        if (
            number is not None
            and known[number]
            and all(abs(other - z) > Z_TOL for other in known[number])
        ):
            issues.append(
                {
                    "code": STOREY_MISMATCH,
                    "floor": number,
                    "elevation_mm": z,
                    "stack_mm": [*sorted(known[number])],
                }
            )
        result.append(row)
    for i, ((z, n), (upper, m)) in enumerate(pairwise(ordered)):
        if n is None or m != n + 1 or upper <= z:
            continue
        result[i].update(upper_elevation_mm=upper, height_mm=upper - z)
        if (
            m is not None
            and heights[n]
            and not known[m]
            and all(abs(h - (upper - z)) > Z_TOL for h in heights[n])
        ):
            issues.append(
                {
                    "code": STOREY_MISMATCH,
                    "floor": m,
                    "elevation_mm": upper,
                    "stack_height_mm": [*sorted(heights[n])],
                }
            )
    return result


def _check_sections(
    plan: Plan,
    items: Sequence[FacadeElementV2],
    sections: Sequence[SectionPageFile],
    issues: list[Data],
) -> None:
    """У разреза свой кадр. Пару подтверждаем по этажу и общей отметке окна."""
    floor = plan.floor
    for page in sections:
        if not _compatible(page.corps, floor.corps) or not _compatible(page.section, floor.section):
            continue
        for level in page.levels:
            z = level.elevation_mm
            for w in level.windows:
                pairs = []
                for e in items:
                    lo, hi = e.z_bottom_mm, e.z_top_mm
                    if e.element_kind != "window" or lo is None or hi is None:
                        continue
                    if not z <= lo < level.upper_elevation_mm or (
                        e.floor is not None and level.floor not in (None, e.floor)
                    ):
                        continue
                    sill, head = abs(lo - z - w.sill_mm), abs(hi - z - w.head_mm)
                    if min(sill, head) <= Z_TOL:
                        pairs.append((max(sill, head, abs(hi - lo - w.height_mm)), e.element_id))
                if len(pairs) == 1 and pairs[0][0] > Z_TOL:
                    issues.append(
                        {
                            "code": SECTION_MISMATCH,
                            "page_index": page.page_index,
                            "floor": level.floor,
                            "element_id": pairs[0][1],
                        }
                    )


def _choose(view: FacadeViewRead, plans: Sequence[Plan]) -> list[Fit] | str:
    fits: list[Fit] = []
    reasons = set()
    for plan in plans:
        if plan.floor.outline_source != "slab":
            reasons.add(fw.CODE_NO_SLAB)
            continue
        if plan.floor.alignment == "none" or plan.floor.alignment_axes_confirmed is False:
            reasons.add("facade_plan_unaligned")
            continue
        result = geo.match(plan, view)
        if isinstance(result, str):
            reasons.add(result)
        else:
            fits.append(result)
    if geo.AMBIGUOUS in reasons or len({f.plan.floor.group_key for f in fits}) > 1:
        return geo.AMBIGUOUS
    if not fits:
        for code in (
            fw.CODE_UNITS_MISMATCH,
            fw.CODE_AXES_MISMATCH,
            fw.CODE_ORIENTATION,
            fw.CODE_NOT_LINKED,
            fw.CODE_NO_SLAB,
            "facade_plan_unaligned",
        ):
            if code in reasons:
                return code
        return fw.CODE_OTHER_BUILDING if not plans else fw.CODE_NOT_LINKED
    zs = [
        *(m.value_mm for m in view.marks if m.used or m.tip is not None),
        *(f.mark_mm for f in view.floors if f.mark_mm is not None),
        *(f.label_z_mm for f in view.floors if f.label_z_mm is not None),
        *(z for win in view.windows for z in (win.z_bottom_mm, win.z_top_mm)),
    ]
    if zs:
        lo, hi = min(zs), max(zs)
        fits = [
            f
            for f in fits
            if not f.plan.floor.elevation_known
            or (
                (f.plan.floor.base_z_mm < hi if hi > lo else f.plan.floor.base_z_mm <= lo)
                and (
                    not (
                        f.plan.floor.floor_height_known
                        or f.plan.floor.floor_height_source == "derived_stack"
                    )
                    or (
                        f.plan.floor.base_z_mm + f.plan.floor.floor_height_mm > lo
                        if hi > lo
                        else f.plan.floor.base_z_mm + f.plan.floor.floor_height_mm >= lo
                    )
                )
            )
        ]
        if not fits:
            return STOREY_MISMATCH
    return sorted(fits, key=lambda f: f.plan.floor.base_z_mm)


@dataclass(frozen=True, slots=True)
class _Bound:
    source: Source
    read: FacadeBindingRead
    fits: list[Fit]
    items: list[FacadeElementV2]
    issues: list[Data]

    def metrics(self, fit: Fit, segment: Segment) -> geo.Metrics:
        floor = fit.plan.floor
        items = self.items
        if floor.elevation_known and len(self.fits) > 1:
            base = floor.base_z_mm
            known = floor.floor_height_known or floor.floor_height_source == "derived_stack"
            top = base + floor.floor_height_mm
            items = [
                e
                for e in items
                if (e.floor is None or fit.plan.number in (None, e.floor))
                and (e.z_top_mm is None or e.z_top_mm > base)
                and (not known or e.z_bottom_mm is None or e.z_bottom_mm < top)
            ]
        return geo.metrics(items, fit, segment)

    def publish(self, fits: list[Fit]) -> None:
        segments: list[Data] = []
        planes: list[Data] = []
        for fit in fits:
            plan, floor = fit.plan, fit.plan.floor
            base = floor.base_z_mm if floor.elevation_known else None
            known = floor.floor_height_known or floor.floor_height_source == "derived_stack"
            top = base + floor.floor_height_mm if base is not None and known else None
            for s in fit.segments:
                row = s.read()
                row.update(floor=plan.number, z_bottom_mm=base, z_top_mm=top, a=fit.a, b=fit.b)
                segments.append(row)
            if self.source.view.body == "vector":
                walls = geo.depth_planes(fit)
                planes.extend({**wall, "base_z_mm": base} for wall in walls)
                planes.extend(glazing_planes(fit, plan, self.items, walls))
        self.read.segments = segments
        ids = (s.edge.id for fit in fits for s in fit.segments)
        self.read.covered_edge_ids = list(dict.fromkeys(ids))
        if self.source.view.body == "vector":
            self.read.depth_planes = planes
        if not segments and self.read.binding_status != "conflict":
            self.read.binding_status = "weak"
        self.read.issues = self.issues


def _bind(
    source: Source,
    plans: Sequence[Plan],
    sections: Sequence[SectionPageFile],
) -> _Bound | FacadeBindingRead:
    view = source.view
    issues: list[Data] = []
    read = FacadeBindingRead(
        id=uuid5(view.id, "facade-binding"),
        facade_view_id=view.id,
        group_key=None,
        binding_status="unlinked",
        issues=[],
        decided_by=None,
        decided_at=None,
        created_at=source.created_at,
        updated_at=view.decided_at or source.created_at,
    )
    if view.scale_status not in fw.ACCEPTABLE_SCALES:
        read.issues = [{"code": "facade_scale_unavailable"}]
        return read
    scope = [
        p
        for p in plans
        if _compatible(view.corps, p.floor.corps) and _compatible(view.section, p.floor.section)
    ]
    fits = _choose(view, scope) if plans else fw.CODE_NO_SLAB
    if isinstance(fits, str):
        if fits == geo.AMBIGUOUS:
            read.binding_status = "ambiguous"
        read.issues = [{"code": fits}]
        if view.body == "raster":
            read.storey_alignment = _storeys(view, [], issues)
        return read

    fit = fits[0]
    first = fit.segments[0]
    read.group_key = fit.plan.floor.group_key
    group = [p for p in scope if p.floor.group_key == read.group_key]
    angle = math.degrees(cmath.phase(first.edge.direction))
    read.orientation_deg = round(angle, 8) % 360
    read.axis_transform = {
        "a": fit.a,
        "b": fit.b,
        "max_deviation_mm": fit.deviation,
        "axes_count": fit.count,
        "axes_checked": fit.checked,
        "axis_from": view.axis_from,
        "axis_to": view.axis_to,
        "origin_mm": geo.xy(first.edge.start - first.c0 * first.edge.direction),
    }
    alignment = _storeys(view, group, issues)
    read.storey_alignment = alignment
    items = _elements(view)
    if view.body == "vector":
        _check_sections(fit.plan, items, sections, issues)
    elif not any("height_mm" in row for row in alignment):
        issues.append({"code": "facade_raster_no_storey_pair"})
    if view.scale_status == "weak":
        issues.append({"code": "facade_scale_weak"})
    read.binding_status = "weak" if issues else "linked"
    return _Bound(source, read, fits, items, issues)


type _Span = tuple[complex, complex, float | None]


def _manual_spans(read: FacadeBindingRead) -> Iterator[_Span]:
    """У старых решений без сегментов координаты целого ребра остались только в ключе."""
    missing = set(read.covered_edge_ids or ())
    for row in read.segments or ():
        key = row.get("edge_id")
        if read.covered_edge_ids and key not in read.covered_edge_ids:
            continue
        a, b = row.get("start_mm"), row.get("end_mm")
        if not isinstance(a, list) or not isinstance(b, list) or len(a) != 2 or len(b) != 2:
            continue
        coords = [v for v in (*a, *b) if isinstance(v, int | float)]
        if len(coords) == 4:
            x, y, u, v = coords
            z = row.get("z_bottom_mm")
            yield complex(x, y), complex(u, v), z if isinstance(z, int | float) else None
            if isinstance(key, str):
                missing.discard(key)
    for key in missing:
        group, _, raw = key.rpartition(":")
        if group != read.group_key:
            continue
        try:
            x, y, u, v = map(float, raw.split(","))
        except ValueError:
            continue
        if all(map(math.isfinite, (x, y, u, v))):
            yield complex(x, y), complex(u, v), None


def _remaining(entry: _Bound, s: Segment, cuts: list[Segment]) -> Iterator[Segment]:
    if not cuts:
        yield s
        return
    entry.issues.append({"code": DUPLICATE, "edge_id": s.edge.id})
    # Миллиметровый остаток на конце дублирующего вида — шум координат.
    left = s.c0
    for cut in sorted(cuts, key=lambda c: c.c0):
        if cut.c0 - left > 1 + geo.EPS:
            yield s.clip(left, cut.c0)
        left = max(left, cut.c1)
    if s.c1 - left > 1 + geo.EPS:
        yield s.clip(left, s.c1)


type _Piece = tuple[_Bound, Fit, Segment]


def _compare(piece: _Piece, peers: list[_Piece], check: bool) -> Iterator[Segment]:
    entry, fit, part = piece
    duplicates = []
    for other, prev, segment in peers:
        if other is entry or abs(prev.plan.floor.base_z_mm - fit.plan.floor.base_z_mm) > Z_TOL:
            continue
        common = part.overlap(segment.edge.start, segment.edge.end)
        if not common:
            continue
        back = segment.overlap(part.edge.start, part.edge.end)
        if check and back and entry.metrics(fit, common).conflicts(other.metrics(prev, back)):
            for owner, span in ((entry, part), (other, segment)):
                owner.read.binding_status = "conflict"
                owner.issues.append({"code": CONFLICT, "edge_id": span.edge.id})
        else:
            duplicates.append(common)
    peers.append(piece)
    yield from _remaining(entry, part, duplicates)


def _deduplicate(bound: Sequence[_Bound], manual: Sequence[FacadeBindingRead]) -> None:
    """Вычитаем занятые участки, затем сравниваем равноправные виды на общей части."""
    occupied: dict[str, list[_Span]] = defaultdict(list)
    for read in manual:
        if read.group_key is not None:
            occupied[read.group_key].extend(_manual_spans(read))
    ordered = sorted(bound, key=lambda e: (e.source.priority, -e.source.view.id.int), reverse=True)
    for priority, entries in groupby(ordered, key=lambda e: e.source.priority):
        peers: dict[str, list[_Piece]] = defaultdict(list)
        check = priority[0] and priority[1]
        for entry in entries:
            kept = []
            for fit in entry.fits:
                floor = fit.plan.floor
                key, z = floor.group_key, floor.base_z_mm
                segments: list[Segment] = []
                for s in fit.segments:
                    cuts = [
                        hit
                        for a, b, base in occupied[key]
                        if (base is None or abs(z - base) <= Z_TOL) and (hit := s.overlap(a, b))
                    ]
                    for part in _remaining(entry, s, cuts):
                        segments.extend(_compare((entry, fit, part), peers[key], check))
                if segments:
                    kept.append(replace(fit, segments=tuple(segments)))
            entry.publish(kept)
        for key, pieces in peers.items():
            for _, fit, part in pieces:
                occupied[key].append((part.edge.start, part.edge.end, fit.plan.floor.base_z_mm))


def build_bindings(
    views: Sequence[Source],
    plans: Sequence[Plan],
    *,
    saved: Sequence[FacadeBindingRead] | Mapping[UUID, FacadeBindingRead] = (),
    sections: Sequence[SectionPageFile] = (),
) -> list[FacadeBindingRead]:
    """Сборка для GET. Решения человека возвращаются как есть, без пересчёта и записи."""
    existing = saved.values() if isinstance(saved, Mapping) else saved
    manual = {r.facade_view_id: r for r in existing if r.binding_status == "manual"}
    rejected = {v.view.id for v in views if v.view.status == "rejected"}
    reserved = [r for key, r in manual.items() if key not in rejected]
    result: list[FacadeBindingRead] = []
    automatic = []
    for source in views:
        if source.view.id in manual:
            result.append(manual.pop(source.view.id))
        elif source.view.status != "rejected":
            item = _bind(source, plans, sections)
            if isinstance(item, _Bound):
                automatic.append(item)
                result.append(item.read)
            else:
                result.append(item)
    _deduplicate(automatic, reserved)
    result.extend(manual.values())
    return result
