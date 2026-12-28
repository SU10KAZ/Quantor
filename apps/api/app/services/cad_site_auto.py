"""Пробная схема из масок одного тома. Каждая независимая сетка — своя сцена."""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from uuid import UUID

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.contracts.cad_slab_preview import (
    CadMaskSiteRead,
    CadSiteLevelRead,
    CadSiteViewRead,
    CadSlabFloorRead,
)
from app.services import (
    cad_floor_text,
    cad_mask_site,
    cad_monolith_estimates,
    cad_site_axes,
    cad_site_passport,
    cad_slab_preview,
)

_LEVEL = re.compile(r"[+−-]\d{1,3}[.,]\d{3}(?!\d)")


@dataclass(frozen=True)
class Draft:
    scenes: dict[str, CadMaskSiteRead]
    excluded: dict[int, str]
    text_checked: set[int]
    reused: int
    passport: cad_site_passport.Passport
    view_sources: dict[str, bytes]


def page_digest(page: MonolithPageFile) -> bytes:
    """Снимок входа конкретной проекции, включая геометрию, сетку и масштаб."""
    return hashlib.sha256(page.model_dump_json().encode()).digest()


@dataclass(frozen=True)
class _Projection:
    page: bytes
    reference: cad_mask_site._Axes | None
    axes: cad_mask_site._Axes
    view: CadSiteViewRead
    frame: cad_mask_site.Projection
    rotation: int


def _copy(view: CadSiteViewRead) -> CadSiteViewRead:
    # Точки — неизменяемые пары float. Не сериализуем и не валидируем их повторно.
    return view.model_copy(
        update={
            "slabs_m": [[ring.copy() for ring in part] for part in view.slabs_m],
            "verticals_m": [[ring.copy() for ring in part] for part in view.verticals_m],
        }
    )


@dataclass
class ProjectionCache:
    """Только предыдущий проход одного тома. Схема высот пересчитывается всегда."""

    views: dict[str, _Projection] = field(default_factory=dict)
    reused: int = 0

    def project(
        self,
        page: MonolithPageFile,
        key: str,
        reference: cad_mask_site._Axes | None,
        observed: dict[str, cad_mask_site._Axes] | None = None,
    ) -> tuple[CadSiteViewRead, cad_mask_site._Axes]:
        old = self.views.get(key)
        source = page_digest(page)
        if old and old.reference == reference and old.page == source:
            self.reused += 1
            if observed is not None:
                observed[key] = old.axes
            return _copy(old.view), old.axes
        frames: dict[str, cad_mask_site.Projection] = {}
        view, axes, verticals = cad_mask_site._view(page, key, reference, frames, observed=observed)
        view.verticals_m = [part for item in verticals for part in item.polygons_m]
        self.views[key] = _Projection(
            source,
            reference,
            axes,
            _copy(view),
            frames[key],
            cad_mask_site.projection_page(page).diagnostics.rotation,
        )
        return view, axes


def _levels(title: str, tops: object) -> list[tuple[int, int]]:
    """Многоточие сокращает заголовок, но никогда не заменяет таблицу."""
    floors = cad_site_passport.floors(title)
    if not floors or floors[0] < 1 or not isinstance(tops, list) or not 1 <= len(tops) <= 64:
        raise ValueError("Нет однозначной пары этажей и отметок")
    if len(floors) != len(tops) or any(
        not isinstance(t, str) or not _LEVEL.fullmatch(t) for t in tops
    ):
        raise ValueError("Неполная таблица отметок")
    values = [cad_floor_text._mm(t.replace("−", "-")) for t in tops]
    marks = [cad_floor_text._mm(t.replace("−", "-")) for t in _LEVEL.findall(title)]
    if marks != values and not (
        len(values) > 2 and marks == [values[0], values[-1]] and re.search(r"\.\.\.|…", title)
    ):
        raise ValueError("Расхождение заголовка и марки")
    if any(x >= y for x, y in pairwise(values)):
        raise ValueError("Нарушен порядок отметок")
    return list(zip(floors, values, strict=True))


def _line_frame(page: MonolithPageFile, snapshot: str) -> tuple[MonolithPageFile, str, float]:
    """В линейном срезе поворот сетки и /Rotate PDF независимы."""
    diag = page.diagnostics
    scale = page.scale
    if (
        page.status != "ready"
        or page.sheet.kind != "combined"
        or diag.view_fallback
        or len(diag.region_candidates) != 1
        or len(diag.page_size_pt) != 2
        or diag.rotation not in (0, 90)
        or not scale
        or not scale.confirmed
        or scale.source != "axis_grid"
        or not scale.mm_per_pt
        or not 0 < scale.mm_per_pt <= 100000
    ):
        raise ValueError("Нет проверенного масштаба одного вида")
    region = diag.region_candidates[0]
    if (
        region.roi != 1
        or len(region.building_axes) != 1
        or region.marker_warnings
        or not region.axes
        or region.axes.rotation_deg not in (0, 90)
        or region.axes != next(iter(region.building_axes.values()))
        or diag.view_scales
    ):
        raise ValueError("Неоднозначная сетка")
    grid = next(iter(region.building_axes))
    view = f"{page.page}.1"
    if any(
        e.details.get("source") != "linework"
        or e.details.get("snapshot") != snapshot
        or e.details.get("view") != view
        for e in page.elements
    ):
        raise ValueError("Контуры листа получены разными способами: проверьте лист")
    slabs = [e for e in page.elements if e.element_class == "slab"]
    if len(slabs) != 1 or slabs[0].details.get("experimental") is not False:
        raise ValueError("Нет однозначного контура плиты")
    # Маски в исходных PDF pt. Меняем только рабочий базис копии, не сам лист.
    size = diag.page_size_pt
    if diag.rotation != region.axes.rotation_deg:
        size = size[::-1]
    local = diag.model_copy(
        update={
            "rotation": region.axes.rotation_deg,
            "page_size_pt": size,
            "view_scales": {f"1.{grid}": scale},
        }
    )
    return page.model_copy(update={"diagnostics": local}), grid, scale.mm_per_pt


def _line_basis(page: MonolithPageFile, snapshot: str) -> tuple[MonolithPageFile, str, float]:
    frame = _line_frame(page, snapshot)
    if any(
        e.element_class in {"zone", "unresolved_zone", "review", "foundation"}
        or e.details.get("outside")
        for e in page.elements
        if not e.engine_part
    ):
        raise ValueError("Проверьте локальные зоны, марки и спорные контуры")
    return frame


def _line_plan(
    page: MonolithPageFile, snapshot: str
) -> tuple[MonolithPageFile, list[CadSlabFloorRead]]:
    local, grid, scale = _line_basis(page, snapshot)
    view = f"{page.page}.1"
    slab = next(e for e in page.elements if e.element_class == "slab")
    labels = [e for e in page.elements if e.element_class == "depth_label"]
    if len(labels) != 1:
        raise ValueError("Проверьте локальные зоны, марки и спорные контуры")
    data = labels[0].details
    thickness, tops = data.get("mm"), data.get("tops")
    if (
        data.get("state") != "inside"
        or type(thickness) is not int
        or not 10 <= thickness <= 9999
        or slab.details.get("tags") != [{"lines": [], "mm": thickness, "tops": tops, "zone": None}]
    ):
        raise ValueError("Марка не привязана к плите")
    levels = _levels(page.sheet.title or "", tops)
    base = cad_monolith_estimates._measured(page, slab, view, scale, levels[0][1], thickness)
    if isinstance(base, str):
        raise ValueError(base)
    rows = [
        CadSlabFloorRead(
            grid=grid,
            floor=floor,
            view=view,
            level_source="table" if len(levels) > 1 else "plan",
            section_page=None,
            top_mm=top,
            thickness_mm=thickness,
            holes=base.holes,
            area_m2=base.area_m2,
            volume_m3=base.volume_m3,
            vertical_top_mm=None,
        )
        for floor, top in levels
    ]
    return local, rows


def _page(row: CadSlabFloorRead) -> int:
    return int(row.view.split(".")[0])


def _check_rows(
    rows: list[CadSlabFloorRead],
    blocks: Sequence[cad_floor_text.Block],
    excluded: dict[int, str],
    checked: set[int],
    passport: cad_site_passport.Passport,
) -> None:
    counts = Counter(r.floor for r in rows)
    local: dict[int, list[cad_floor_text.Block]] = defaultdict(list)
    notes = []
    for block in blocks:
        page, _, kind, body = block
        if kind in ("text", "table") and "корпус" in body.casefold() and "плит" in body.casefold():
            notes.append(block)
        else:
            local[page].append(block)
    for row in rows:
        n = _page(row)
        if counts[row.floor] > 1:
            excluded[n] = "Повтор этажа одной сетки"
        if blocks:
            facts = cad_floor_text.extract([*notes, *local[n]], row, None)
            if facts:
                passport.checks.setdefault(n, []).extend(facts)
            if any(f.status == "conflict" for f in facts):
                excluded[n] = "Конфликт с распознанной документацией"
            elif any(f.status == "match" for f in facts):
                checked.add(n)
    for lo, hi in pairwise(rows):
        if lo.top_mm >= hi.top_mm - hi.thickness_mm:
            excluded[_page(lo)] = excluded[_page(hi)] = "Пересечение уровней или инверсия"


def fragment_sets(document: MonolithPagesFile) -> list[tuple[int, int, int]]:
    """Очередь проверки, не стыковка: основание, вертикали и верх одной области."""
    groups: dict[str, dict[str, list[tuple[int, int]]]] = defaultdict(lambda: defaultdict(list))
    for page in document.pages:
        title = " ".join((page.sheet.title or "").casefold().split())
        if "фрагмент" not in title or title.count("в осях") != 1:
            continue
        kind = page.sheet.kind
        if kind not in ("foundation", "vertical", "horizontal"):
            continue
        subject, tail = title.split("в осях")
        role = "низ" if kind == "vertical" else "верх"
        match = re.fullmatch(rf" ([-\w/–— ]{{1,100}})\.\s*{role} на отм\.\s*(.+)", tail)
        if not match or not _LEVEL.fullmatch(match[2]) or "секци" in subject:
            continue
        key = re.sub(r"\s*[-–—]\s*", "-", match[1].strip())
        if " и " not in key:
            continue
        groups[key][kind].append((page.page, cad_floor_text._mm(match[2].replace("−", "-"))))
    triples = []
    for group in groups.values():
        if not all(len(group[k]) == 1 for k in ("foundation", "vertical", "horizontal")):
            continue
        (base, low), (wall, start), (slab, high) = (
            group[k][0] for k in ("foundation", "vertical", "horizontal")
        )
        if start == low < high:
            triples.append((base, wall, slab))
    return sorted(triples)


def _scene(
    rows: list[CadSlabFloorRead],
    pages: dict[int, MonolithPageFile],
    excluded: dict[int, str],
    revision: UUID,
    job: UUID,
    digest: str,
    cache: ProjectionCache,
    passport: cad_site_passport.Passport,
) -> CadMaskSiteRead | None:
    views: dict[str, CadSiteViewRead] = {}
    levels: list[CadSiteLevelRead] = []
    observed: dict[str, cad_mask_site._Axes] = {}
    reference = None
    for row in rows:
        n = _page(row)
        if n in excluded:
            continue
        if row.view not in views:
            try:
                view, axes = cache.project(pages[n], row.view, reference, observed)
                (part,) = view.slabs_m
                area = cad_slab_preview._area(part[0]) - sum(
                    cad_slab_preview._area(h) for h in part[1:]
                )
                if abs(area - row.area_m2) > 1e-5 or len(part) - 1 != row.holes:
                    raise ValueError("Не совпадает проекция плиты")
            except ValueError as exc:
                excluded[n] = str(exc)
                continue
            reference = reference or axes
            views[row.view] = view
    if views:
        passport.axis_networks[rows[0].grid] = cad_site_axes.audit(
            rows[0].grid, observed, {k: cache.views[k].frame.offset_mm for k in views}
        )
    kept = [r for r in rows if _page(r) not in excluded]
    anchors = {r.floor for r in kept if r.level_source in ("plan", "table")}
    for row in kept:
        ev = pages[_page(row)].diagnostics.plan_evidence
        if row.level_source == "section" and (
            not ev or not ev.section or not anchors.issuperset(ev.section.anchor_floors)
        ):
            excluded[_page(row)] = "Утрачена опора разреза"
            views.pop(row.view, None)
    kept = [r for r in kept if _page(r) not in excluded]
    for row in kept:
        levels.append(
            CadSiteLevelRead(
                label=f"К{row.grid} · этаж {row.floor}",
                zone="tower",
                grid=row.grid,
                slab_view=row.view,
                vertical_view=row.view if views[row.view].verticals_m else None,
                top_mm=row.top_mm,
                thickness_mm=row.thickness_mm,
                vertical_top_mm=None,
                note="Автосхема. Высота до следующей плиты условна; примыкания не проверены.",
            )
        )
    if not levels:
        return None
    for level, (lo, hi) in zip(levels[:-1], pairwise(kept), strict=True):
        if level.vertical_view and hi.floor == lo.floor + 1:
            if not passport.axis_networks[lo.grid].allows(lo.view, hi.view):
                level.note = "Прямая проверка соседних сеток не пройдена."
                continue
            between = passport.intermediate(lo.grid, lo.top_mm, hi.top_mm)
            if between:
                passport.blocked_links[f"{lo.grid}:{lo.floor}"] = between
                level.note = "Между этажами есть технический уровень, антресоль или покрытие."
                continue
            level.vertical_top_mm = hi.top_mm - hi.thickness_mm
    return CadMaskSiteRead(
        revision_id=revision,
        job_id=job,
        masks_sha256=digest,
        reference=next(iter(views)),
        levels=levels,
        views=views,
        accepted=False,
    )


def build(
    document: MonolithPagesFile,
    revision: UUID,
    job: UUID,
    digest: str,
    *,
    snapshot: str | None = None,
    blocks: Sequence[cad_floor_text.Block] = (),
    cache: ProjectionCache | None = None,
) -> Draft:
    cache = cache or ProjectionCache()
    cache.reused = 0
    pages = {p.page: p for p in document.pages}
    if len(pages) != len(document.pages):
        raise ValueError("Повтор листа")
    passport = cad_site_passport.collect(document, revision, digest, blocks)
    excluded: dict[int, str] = {}
    checked: set[int] = set()
    groups: dict[str, list[CadSlabFloorRead]] = defaultdict(list)
    for n, page in pages.items():
        if page.diagnostics.line_warning == "roof_floor_conflict":
            excluded[n] = "Конфликт названий: кровля и этаж"
        elif re.search(r"\b(?:фрагмент\w*|часть\s*№?\s*\d+)\b", page.sheet.title or "", re.I):
            excluded[n] = "Фрагмент: требуется проверка стыков"
        elif page.diagnostics.view_fallback == "composite_axis_marks":
            excluded[n] = "Составные марки осей: нет подтверждённой сетки"
        elif page.status == "sheet_kind_unknown":
            excluded[n] = "Не определён тип листа"
        elif page.status == "no_plan":
            excluded[n] = "Не найдена сетка плана"
        elif page.diagnostics.view_fallback:
            excluded[n] = f"Нет привязки вида: {page.diagnostics.view_fallback}"
        elif passport.plans[n].issues:
            excluded[n] = "Конфликт паспорта: " + passport.plans[n].issues[0]
    if snapshot:
        for n in pages:
            if n in excluded:
                continue
            try:
                pages[n], rows = _line_plan(pages[n], snapshot)
            except ValueError as exc:
                excluded[n] = str(exc)
                continue
            groups[rows[0].grid].extend(rows)
    else:
        plans, skipped, _ = cad_monolith_estimates.plan_rows(
            document, pages.keys() - excluded.keys()
        )
        for key, reason in skipped.items():
            excluded.setdefault(int(key), reason)
        for plan in plans:
            if not plan.grid or not plan.floor or not plan.level_source:
                excluded[plan.page] = "Нет привязки этажа к сетке"
                continue
            groups[plan.grid].append(
                CadSlabFloorRead.model_validate({**plan.model_dump(), "vertical_top_mm": None})
            )
    scenes = {}
    for grid, rows in sorted(groups.items()):
        rows.sort(key=lambda r: (r.floor, _page(r)))
        _check_rows(rows, blocks, excluded, checked, passport)
        scene = _scene(rows, pages, excluded, revision, job, digest, cache, passport)
        if scene:
            scenes[grid] = scene
    cache.views = {k: cache.views[k] for s in scenes.values() for k in s.views}
    passport.reconcile([row for rows in groups.values() for row in rows], excluded)
    return Draft(
        scenes,
        excluded,
        checked,
        cache.reused,
        passport,
        {k: v.page for k, v in cache.views.items()},
    )
