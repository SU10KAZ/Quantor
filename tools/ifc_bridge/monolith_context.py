"""Контексты листов из cad_monolith.pages.v1 без повторного чтения PDF."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Literal

from tools.ifc_core.context import (
    ContextProvider,
    GridAxis,
    ScaleEvidence,
    SheetContext,
    SheetIssue,
    SlabRegionMask,
    ViewRegion,
)
from tools.ifc_core.contracts import EvidenceRef
from tools.ifc_core.extract import Box, Point, _bbox, _contains, _edges, _intersect
from tools.ifc_core.ifc_io import Ring, _area
from tools.ifc_core.resolver import normalize_mark

_Record = Mapping[str, object]
_Profile = tuple[Ring, tuple[Ring, ...]]
AUTO_PARSED_PREFIX = "auto_parsed:"


def _record(value: object) -> _Record:
    return value if isinstance(value, Mapping) else {}


def _records(value: object, name: str) -> list[_Record]:
    if not isinstance(value, list) or not all(isinstance(v, Mapping) for v in value):
        raise ValueError(f"{name}: ожидается список объектов")
    return value


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return float(value) if isfinite(value) else None
    except OverflowError:
        return None


def _pair(value: object) -> tuple[float, float] | None:
    if not isinstance(value, list | tuple) or len(value) != 2:
        return None
    x, y = map(_number, value)
    return None if x is None or y is None else (x, y)


def _scale(data: _Record) -> ScaleEvidence | None:
    factor = _number(data.get("mm_per_pt"))
    if factor is None or factor <= 0:
        return None
    # Явный отказ имеет приоритет над старым полем status.
    confirmed = data.get("confirmed", data.get("status") == "confirmed") is True
    return ScaleEvidence(factor, _text(data.get("source")) or "unknown", confirmed)


def _axes(data: _Record) -> tuple[GridAxis, ...]:
    axes: list[GridAxis] = []
    families: tuple[Literal["x", "y"], ...] = ("x", "y")
    for family in families:
        for label, raw in _record(data.get(f"{family}_mm")).items():
            coord = _number(raw)
            if _text(label) and coord is not None:
                axes.append(GridAxis(label, family, coord))
    return tuple(axes)


def _ring(
    raw: object, height: float, factor: float, points_pt: list[Point] | None = None
) -> Ring:
    if not isinstance(raw, list | tuple) or not raw:
        raise ValueError("invalid_ring")
    points: list[tuple[float, float]] = []
    for value in raw:
        point = _pair(value)
        if point is None:
            raise ValueError("invalid_point")
        if points_pt is not None:
            points_pt.append(point)
        x, y = point
        converted = (x * factor, (height - y) * factor)
        if not all(map(isfinite, converted)):
            raise ValueError("invalid_point")
        points.append(converted)
    if points[0] != points[-1]:
        raise ValueError("open_ring")
    points.pop()
    ring = tuple(points)
    if len(ring) < 3 or len(set(ring)) != len(ring):
        raise ValueError("degenerate_ring")
    area = _area(ring)
    if not isfinite(area) or area <= 0:
        raise ValueError("degenerate_ring")
    # У соседних рёбер общая вершина допустима. Остальные касания запрещены.
    edges = sorted((min(a, b), max(a, b)) for a, b in _edges(ring))
    for i, (a, b) in enumerate(edges):
        for j in range(i + 1, len(edges)):
            c, d = edges[j]
            if c[0] > b[0]:
                break
            if a not in (c, d) and b not in (c, d) and _intersect(a, b, c, d):
                raise ValueError("self_intersection")
    return ring


def _overlap(first: _Profile, second: _Profile) -> bool:
    """Вложенная часть допустима только целиком внутри отверстия."""
    a, holes_a = first
    b, holes_b = second
    if any(_intersect(p, q, r, s) for p, q in _edges(a) for r, s in _edges(b)):
        return True
    if _contains(a, b):
        return not any(_contains(hole, b) for hole in holes_a)
    if _contains(b, a):
        return not any(_contains(hole, a) for hole in holes_b)
    return False


def _check_disjoint(profiles: Sequence[_Profile], reason: str) -> None:
    if len(profiles) < 2:
        return
    # У плиты бывают сотни отверстий. Сравниваем рёбра только у близких пар.
    ordered = sorted((_bbox(p[0]), p) for p in profiles)
    for i, ((_, low, right, high), first) in enumerate(ordered):
        for j in range(i + 1, len(ordered)):
            (x, y, _, top), second = ordered[j]
            if x > right:
                break
            if y <= high and top >= low and _overlap(first, second):
                raise ValueError(reason)


def _profiles(
    raw: object, height: float, factor: float
) -> tuple[tuple[_Profile, ...], Box]:
    if not isinstance(raw, list | tuple) or not raw:
        raise ValueError("missing_polygons")
    profiles: list[_Profile] = []
    outer_points_pt: list[Point] = []
    for part in raw:
        if not isinstance(part, list | tuple) or not part:
            raise ValueError("missing_outer")
        outer = _ring(part[0], height, factor, outer_points_pt)
        holes = tuple(_ring(r, height, factor) for r in part[1:])
        if any(not _contains(outer, hole) for hole in holes):
            raise ValueError("invalid_hole")
        _check_disjoint([(hole, ()) for hole in holes], "overlapping_holes")
        if sum(map(_area, holes)) >= _area(outer):
            raise ValueError("nonpositive_area")
        profiles.append((outer, holes))
    _check_disjoint(profiles, "overlapping_profiles")
    return tuple(profiles), _bbox(tuple(outer_points_pt))


def _refused(data: _Record) -> bool:
    flags = ("rejected", "refused", "conflict", "conflicts", "tops_disputed", "error")
    statuses = (
        "rejected",
        "refused",
        "conflict",
        "ambiguous_levels",
        "failed",
        "hold_do_not_guess",
    )
    return (
        any(data.get(flag) for flag in flags)
        or data.get("closed") is False
        or data.get("resolution_source") == "skill_assumption"
        or data.get("source") == "skill_assumption"
        or bool(data.get("assumptions"))
        or "skill_assumption" in _record(data.get("parameter_sources")).values()
        or str(data.get("status", "")).lower() in statuses
        or str(data.get("reason", "")).lower() in statuses
    )


def _levels(*sources: _Record) -> set[int] | None:
    """Различаем отсутствие отметки, повторы одного значения и битые данные."""
    levels: set[int] = set()
    for data in sources:
        tops = data.get("tops_mm")
        if tops is None:
            tops = ()
        if not isinstance(tops, list | tuple):
            return None
        for value in (data.get("top_mm"), data.get("level_mm"), *tops):
            if value is not None:
                if type(value) is not int or _number(value) is None:
                    return None
                levels.add(value)
    return levels


def _agree(labels: object, mm: int) -> bool:
    return labels is None or (
        isinstance(labels, list | tuple)
        and all(type(label) is int and label == mm for label in labels)
    )


def _binding(
    plate: _Record | None,
    view: _Record,
    page: _Record,
    element: _Record,
    *,
    allow_unconfirmed_clear: bool,
) -> tuple[int | None, int | None, str | None]:
    if plate is None:
        return None, None, "no_plan_view_plate"
    confirmed = plate.get("confirmed")
    if not allow_unconfirmed_clear and confirmed is not True:
        return None, None, "unconfirmed_plate"
    if confirmed is not None and type(confirmed) is not bool:
        return None, None, "invalid_confirmation"
    if plate.get("zones") or plate.get("unresolved"):
        return None, None, "unresolved_zones"
    if plate.get("reason"):
        return None, None, f"plate_reason:{plate['reason']}"
    details = _record(element.get("details"))
    sheet = _record(page.get("sheet"))
    if any(_refused(s) for s in (plate, view, page, sheet, element, details)):
        return None, None, "source_refusal"

    mm = plate.get("mm")
    if mm is None and allow_unconfirmed_clear:
        mm = view.get("mm")
    if type(mm) is not int:
        return None, None, "missing_elevation_or_thickness"
    if not 0 < mm <= 1500:
        return None, None, "invalid_thickness"
    for other in (view.get("mm"), plate.get("candidate_mm")):
        if other is not None and (type(other) is not int or other != mm):
            return None, None, "conflicting_labels"
    if not all(_agree(src.get("labels_mm"), mm) for src in (plate, view)):
        return None, None, "conflicting_labels"

    if not allow_unconfirmed_clear and plate.get("top_mm") is None:
        return None, None, "missing_elevation_or_thickness"
    levels = _levels(plate, view, page, sheet)
    if not levels:
        return None, None, "missing_elevation_or_thickness"
    if len(levels) != 1:
        return None, None, "conflicting_elevations"
    (top,) = levels
    if not all(_agree(src.get("tops_seen"), top) for src in (plate, view)):
        return None, None, "conflicting_elevations"
    return top, mm, None


def _storey(view: _Record) -> str | None:
    for name, prefix in (("floors", "L"), ("tops_mm", "Z")):
        values = view.get(name)
        if isinstance(values, list) and values and all(type(n) is int for n in values):
            return ",".join(f"{prefix}{n}" for n in values)
    return None


@dataclass
class _View:
    key: str
    data: _Record
    slabs: list[SlabRegionMask] = field(default_factory=list)
    issues: list[SheetIssue] = field(default_factory=list)


def _views(
    page: int,
    page_data: _Record,
    digest: str,
    plans: _Record,
    elements: Sequence[_Record],
    size: tuple[float, float],
    scale: ScaleEvidence | None,
    axes: tuple[GridAxis, ...],
    *,
    allow_unconfirmed_clear: bool,
) -> tuple[tuple[ViewRegion, ...], tuple[EvidenceRef, ...]]:
    views: list[_View] = []
    evidences: list[EvidenceRef] = []
    width, height = size
    plates: dict[str, tuple[_View, _Record] | None] = {}
    for index, data in enumerate(_records(plans.get("views", []), "views"), 1):
        key = _text(data.get("view")) or _text(data.get("key")) or f"p{page}:v{index}"
        view = _View(key, data)
        views.append(view)
        for plate_id, plate in _record(data.get("plates")).items():
            # Повторная привязка не должна молча заменить первую.
            plates[plate_id] = None if plate_id in plates else (view, _record(plate))

    fallback = _View(f"p{page}", {})
    marks: dict[str, str] = {}
    missing = set(plates)
    for index, element in enumerate(elements, 1):
        el_id = _text(element.get("id"))
        if el_id is None:
            raise ValueError("elements.id: требуется непустая строка")
        missing.discard(el_id)
        match = plates.get(el_id)
        view, binding = match if match else (fallback, None)
        if view is fallback and (not views or views[-1] is not fallback):
            views.append(fallback)
        if scale is None:
            continue
        try:
            profiles, bbox = _profiles(
                element.get("polygons_pt"), height, scale.mm_per_pt
            )
            x0, y0, x1, y1 = bbox
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise ValueError("outside_page")
            if bbox == (0, 0, width, height):
                raise ValueError("whole_sheet")
        except (ValueError, OverflowError) as exc:
            view.issues.append(SheetIssue("invalid_geometry", page, f"{el_id}: {exc}"))
            continue
        top, mm, reason = _binding(
            binding,
            view.data,
            page_data,
            element,
            allow_unconfirmed_clear=allow_unconfirmed_clear,
        )
        if match is None and el_id in plates:
            reason = "ambiguous_plan_view_plate"
        # Резолвер не различает регистр. Повтор того же ID оставляем конфликтом.
        mark = f"p{page}:{el_id}"
        suffix = 1
        while marks.setdefault(normalize_mark(mark), el_id) != el_id:
            suffix += 1
            mark = f"p{page}:{el_id}:{suffix}"
        # Привязка из вида без явной отметки или толщины остаётся автоматической.
        confirmed = (
            reason is None
            and binding is not None
            and binding.get("confirmed") is True
            and binding.get("top_mm") is not None
            and binding.get("mm") is not None
            and all(
                data.get("resolution_source") != "auto_parsed"
                and data.get("source") != "auto_parsed"
                for data in (binding, element)
            )
        )
        if not allow_unconfirmed_clear and not confirmed and reason is None:
            top, mm, reason = None, None, "unconfirmed_plate"
        prefix = "confirmed:" if confirmed else AUTO_PARSED_PREFIX
        evidence_id = f"{prefix}{digest[:12]}:{page}:{index}:{view.key}:{mark}"
        evidences.append(
            EvidenceRef(
                id=evidence_id,
                document_sha256=digest,
                revision_id=digest,
                page=page,
                bbox_pt=bbox,
                kind="slab_contour",
                source_text=reason,
            )
        )
        view.slabs.append(
            SlabRegionMask(
                mask_id=el_id,
                kind="floor_slab" if element["class"] == "slab" else "foundation_slab",
                mark=mark,
                outer_mm=profiles[0][0],
                holes_mm=profiles[0][1],
                extra_profiles_mm=profiles[1:],
                top_mm=top,
                thickness_mm=mm,
                confirmed=reason is None,
                issue_reason=reason,
                evidence_ids=(evidence_id,),
                source="confirmed" if confirmed else "auto_parsed",
            )
        )
    for el_id in sorted(missing):
        match = plates[el_id]
        view = match[0] if match else fallback
        if view is fallback and (not views or views[-1] is not fallback):
            views.append(fallback)
        view.issues.append(
            SheetIssue("invalid_geometry", page, f"{el_id}: missing_polygons")
        )
    regions = tuple(
        ViewRegion(
            view_key=v.key,
            page=page,
            title=_text(v.data.get("title")),
            storey=_storey(v.data),
            scale=scale,
            axes=axes,
            slabs=tuple(v.slabs),
            issues=tuple(v.issues),
        )
        for v in views
    )
    return regions, tuple(evidences)


def _sheet(
    data: _Record,
    digest: str,
    elements: Sequence[_Record],
    *,
    allow_unconfirmed_clear: bool,
) -> SheetContext:
    page = data.get("page")
    if type(page) is not int or page < 1:
        raise ValueError("page: требуется целое число от 1")
    issues: list[SheetIssue] = []
    diagnostics = _record(data.get("diagnostics"))
    size = _pair(diagnostics.get("page_size_pt"))
    if size is None or min(size) <= 0:
        size = (841.0, 594.0)
        issues.append(SheetIssue("missing_page_size", page, "Неизвестен размер листа"))
    scale = _scale(_record(data.get("scale")))
    if scale is None or not scale.confirmed:
        issues.append(SheetIssue("unconfirmed_scale", page, "Масштаб не подтверждён"))
    status = str(data.get("status", "")).lower()
    if "raster" in status:
        issues.append(SheetIssue("raster_only", page, "Растровый лист"))
    elif "error" in status or "failed" in status:
        issues.append(SheetIssue("page_error", page, "Ошибка обработки листа"))
    plans = _record(diagnostics.get("plan_views"))
    if plans.get("failed"):
        issues.append(SheetIssue("plan_views_failed", page, "Ошибка разбора видов"))
    if plans.get("unscaled"):
        issues.append(SheetIssue("plan_views_unscaled", page, "Виды без масштаба"))
    axes = _axes(_record(data.get("axes")))
    views, evidences = _views(
        page,
        data,
        digest,
        plans,
        elements,
        size,
        scale,
        axes,
        allow_unconfirmed_clear=allow_unconfirmed_clear,
    )
    return SheetContext(
        document_sha256=digest,
        revision_id=digest,
        page=page,
        width_pt=size[0],
        height_pt=size[1],
        views=views,
        evidences=evidences,
        issues=tuple(issues),
    )


def _isolate_geometry_issues(sheet: SheetContext) -> SheetContext:
    """Ядро блокирует весь вид с замечанием. Каждой битой маске нужен свой вопрос."""
    views: list[ViewRegion] = []
    for view in sheet.views:
        if not view.issues or (not view.slabs and len(view.issues) == 1):
            views.append(view)
            continue
        if view.slabs:
            views.append(replace(view, issues=()))
        for index, issue in enumerate(view.issues, 1):
            key = f"{view.view_key}:invalid_geometry:{index}"
            views.append(replace(view, view_key=key, slabs=(), issues=(issue,)))
    return replace(sheet, views=tuple(views))


class MonolithPagesContextProvider(ContextProvider):
    """Один раз разобрать снимок масок для обоих этапов конвейера."""

    def __init__(
        self,
        monolith_json_path: Path | None = None,
        *,
        payload: Mapping[str, object] | None = None,
        allow_unconfirmed_clear: bool = True,
    ) -> None:
        if (monolith_json_path is None) == (payload is None):
            raise ValueError("Требуется ровно один источник monolith_pages")
        if monolith_json_path is not None:
            raw = monolith_json_path.read_bytes()
            payload = _record(json.loads(raw))
        else:
            raw = None
        if payload is None or payload.get("schema") != "cad_monolith.pages.v1":
            raise ValueError("schema: ожидается cad_monolith.pages.v1")
        digest = _record(payload.get("source")).get("pdf_sha256")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-fA-F]{64}", digest):
            if raw is None:
                raw = json.dumps(
                    dict(payload),
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            digest = sha256(raw).hexdigest()
        sheets: list[SheetContext] = []
        self.slabs_total = 0
        for page in _records(payload.get("pages"), "pages"):
            elements = [
                el
                for el in _records(page.get("elements", []), "elements")
                if el.get("class") in ("slab", "foundation")
            ]
            self.slabs_total += len(elements)
            sheets.append(
                _sheet(
                    page,
                    digest.lower(),
                    elements,
                    allow_unconfirmed_clear=allow_unconfirmed_clear,
                )
            )
        if len({s.page for s in sheets}) != len(sheets):
            raise ValueError("page: повтор номера листа")
        self.views_total = sum(len(s.views) for s in sheets)
        self._sheets = tuple(_isolate_geometry_issues(s) for s in sheets)

    @classmethod
    def from_path(
        cls, path: Path, *, allow_unconfirmed_clear: bool = True
    ) -> MonolithPagesContextProvider:
        return cls(path, allow_unconfirmed_clear=allow_unconfirmed_clear)

    @classmethod
    def from_dict(
        cls, data: Mapping[str, object], *, allow_unconfirmed_clear: bool = True
    ) -> MonolithPagesContextProvider:
        return cls(payload=data, allow_unconfirmed_clear=allow_unconfirmed_clear)

    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]:
        return tuple(
            replace(
                sheet,
                revision_id=revision_id,
                evidences=tuple(
                    replace(ref, revision_id=revision_id) for ref in sheet.evidences
                ),
            )
            for sheet in self._sheets
        )
