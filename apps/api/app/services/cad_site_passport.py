"""Паспорт одной ревизии КР до сборки. Свидетельство не создаёт геометрию."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations
from statistics import median
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_floor_check import CadFloorTextRead
from app.contracts.cad_monolith import MonolithAxesMeta, MonolithAxisStudy, MonolithPagesFile
from app.contracts.cad_slab_preview import CadSlabFloorRead
from app.services import cad_floor_text, cad_mask_site, cad_site_axes
from app.services.calc.adapters.recognized import parse_stamp

_NUMBER = r"([+−-]?\d{1,3})\s*(?:-?\s*(?:го|й|ый|ой|м))?"
_FLOORS = re.compile(
    rf"(?<![\w.,+−-]){_NUMBER}(?:\s*(по|и|[-–—])\s*{_NUMBER})?"
    r"\s*этаж(?:а|ей|и|е|ах|ом)?\b",
    re.I,
)
_LEVEL = re.compile(r"[+−-]\d{1,3}[.,]\d{3}(?!\d)")
_GRID = re.compile(r"\bкорпус\s*№?\s*(\d{1,3})\b", re.I)
_FLOOR_GRID = re.compile(r"\bэтаж(?:а|ей)\s+корпуса\s*№\s*(\d{1,3})\b", re.I)
_COUNT = re.compile(
    r"\b(корпус|секция)\s*№?\s*(\d{1,3}(?:\s*,\s*\d{1,3})*)\s*"
    r"(?:\(|[-–—])\s*(\d{1,3})\s*-?\s*(?:эт\.|этаж(?:а|ей|ное|ный)?\b)",
    re.I,
)
_SCHEDULE = re.compile(r"^\|\s*лист\s*\|\s*наименование(?: листа)?\s*\|", re.I)
_ENTRY = re.compile(r"^\|\s*(\d{1,4})\s*\|\s*([^|]{1,500})\|")
_SIZE = re.compile(r"(?<![\d.,хx×])(\d{3,4})\s*[xх×]\s*(\d{3,4})(?!\d|[.,]\d|\s*[хx×])", re.I)
_SPECIAL = {
    "technical": (
        r"\bтех(?:ническ\w*|\.)\s*(?:этаж|пространств|подполь|чердак)|трассировки коммуникаций"
    ),
    "mezzanine": r"антресол",
    "foundation": r"фундаментн\w* плит",
    "roof": r"кровл|покрыти",
    "podium": r"стилобат",
    "parking": r"паркинг|автостоянк",
    "fragment": r"фрагмент|часть\s*№?\s*\d",
}


def floors(title: str) -> list[int]:
    """Различаем диапазон, перечисление и подвал; «над этажом» — не номер плиты."""
    matches = list(_FLOORS.finditer(title))
    if len(matches) != 1:
        return []
    prefix = title[: matches[0].start()]
    if re.search(r"\bнад\s*$|\d\s*(?:[,;–—-]|и)\s*$|[−-]\s*$", prefix, re.I):
        return []
    a, join, b = matches[0].groups()
    lo, hi = int(a.replace("−", "-")), int((b or a).replace("−", "-"))
    if lo * hi <= 0 or (join and hi <= lo) or hi - lo >= 64:
        return []
    return [lo, hi] if join and join.casefold() == "и" else list(range(lo, hi + 1))


class Citation(BaseModel):
    page: int
    region: UUID
    quote: str


class Declaration(Citation):
    scope: str
    count: int


class ColumnList(Citation):
    sizes_mm: list[tuple[int, int]]


class Entry(Citation):
    code: str
    sheet: str
    target: int | None = None
    floors: list[int]


class ViewPair(BaseModel):
    """Гипотеза соответствия видов, не назначение отметки бетонирования."""

    floor: int
    mark_mm: int
    slab_roi: int
    vertical_roi: int
    residual_mm: float | None
    slab_to_vertical_mm: tuple[float, float] | None


class Plan(BaseModel):
    title: str
    kind: str | None
    grids: list[str]
    floors: list[int]
    marks_mm: list[int]
    thickness_mm: list[int]
    special: list[str]
    stamps: list[Citation] = Field(default_factory=list)
    schedule: Entry | None = None
    issues: list[str] = Field(default_factory=list)
    axes: list[MonolithAxisStudy]
    separate_roofs: dict[int, int] = Field(default_factory=dict)
    pairs: list[ViewPair] = Field(default_factory=list)
    section_page: int | None
    excluded: str | None = None
    grid_anchors: list[int] = Field(default_factory=list)
    grid_hold: str | None = None
    disputed_grid: str | None = None


class Grid(BaseModel):
    declared: list[int] = Field(default_factory=list)
    plans: dict[int, list[int]] = Field(default_factory=dict)
    built: dict[int, str] = Field(default_factory=dict)
    tops_mm: dict[int, int] = Field(default_factory=dict)
    thickness_mm: dict[int, int] = Field(default_factory=dict)
    missing: list[int] = Field(default_factory=list)
    gaps: list[int] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class Passport(BaseModel):
    pdf_revision: UUID
    masks_sha256: str
    plans: dict[int, Plan]
    declarations: list[Declaration] = Field(default_factory=list)
    column_lists: list[ColumnList] = Field(default_factory=list)
    unlinked: list[Entry] = Field(default_factory=list)
    sections: list[Entry] = Field(default_factory=list)
    grids: dict[str, Grid] = Field(default_factory=dict)
    checks: dict[int, list[CadFloorTextRead]] = Field(default_factory=dict)
    blocked_links: dict[str, list[int]] = Field(default_factory=dict)
    axis_networks: dict[str, cad_site_axes.Network] = Field(default_factory=dict)

    def intermediate(self, grid: str, bottom: int, top: int) -> list[int]:
        return [
            n
            for n, plan in self.plans.items()
            if (grid in plan.grids or grid == plan.disputed_grid)
            and {"technical", "mezzanine", "roof"}.intersection(plan.special)
            and any(bottom < z < top for z in plan.marks_mm)
        ]

    def reconcile(self, rows: list[CadSlabFloorRead], excluded: dict[int, str]) -> None:
        for n, plan in self.plans.items():
            plan.excluded = excluded.get(n)
            if len(plan.grids) == 1:
                grid = self.grids.setdefault(plan.grids[0], Grid())
                for floor in plan.floors:
                    grid.plans.setdefault(floor, []).append(n)
        for row in rows:
            if int(row.view.split(".")[0]) not in excluded:
                grid = self.grids[row.grid]
                grid.built[row.floor] = row.view
                grid.tops_mm[row.floor] = row.top_mm
                grid.thickness_mm[row.floor] = row.thickness_mm
        for key, grid in self.grids.items():
            grid.declared = sorted(
                {d.count for d in self.declarations if d.scope == f"корпус {key}"}
            )
            grid.missing = sorted(grid.plans.keys() - grid.built.keys())
            positive = [n for n in grid.plans if n > 0]
            if len(grid.declared) > 1:
                grid.issues.append("Разная этажность в документации")
            elif grid.declared and positive and max(positive) > grid.declared[0]:
                grid.issues.append("Номер этажа выше заявленной этажности")
            # Гипотеза для поиска планов, не список подтверждённых этажей.
            if len(grid.declared) == 1:
                grid.gaps = sorted(set(range(1, grid.declared[0] + 1)) - grid.plans.keys())
            elif positive:
                grid.gaps = sorted(set(range(min(positive), max(positive))) - grid.plans.keys())


def _text(passport: Passport, block: cad_floor_text.Block, code: str | None) -> list[Entry]:
    page, rid, _, body = block
    entries = []
    table = False
    for raw in body.splitlines():
        line = raw.replace("**", "").strip()
        if not line.startswith("|"):
            table = False
        if not line or line.startswith(">") or len(line) > 2048 or "http" in line.casefold():
            continue
        if _SCHEDULE.match(line):
            table = True
        elif table and code and (entry := _ENTRY.match(line)):
            title = entry[2].strip()
            if re.match(
                r"^(?:схема расположения|план|плита|фрагмент|схема вертикальных|разрезы?)\b",
                title,
                re.I,
            ):
                entries.append(
                    Entry(
                        page=page,
                        region=rid,
                        quote=title,
                        code=code,
                        sheet=entry[1],
                        floors=floors(title),
                    )
                )
        for match in _COUNT.finditer(line):
            if int(match[3]) and not re.search(
                r"корпус\s*\d+\s*[-–—]\s*$", line[: match.start()], re.I
            ):
                passport.declarations.append(
                    Declaration(
                        page=page,
                        region=rid,
                        quote=match[0],
                        scope=f"{match[1].casefold()} {match[2].replace(' ', '')}",
                        count=int(match[3]),
                    )
                )
        if re.search(r"\b(?:колонн?ы|пилоны)\b", line, re.I) and "сечени" in line.casefold():
            for clause in re.split(r"(?<=\.)\s+", line):
                if re.search(r"сварн|труб|металл|стальн", clause, re.I):
                    continue
                sizes = [(int(x), int(y)) for x, y in _SIZE.findall(clause)]
                if sizes and "мм" in clause.casefold() and re.search(r"колон|пилон", clause, re.I):
                    passport.column_lists.append(
                        ColumnList(page=page, region=rid, quote=clause, sizes_mm=sizes)
                    )
    return entries


def _marks(title: str) -> list[int]:
    return [cad_floor_text._mm(s.replace("−", "-")) for s in _LEVEL.findall(title)]


def _translation(
    a: MonolithAxisStudy,
    b: MonolithAxisStudy,
    *,
    within: MonolithAxisStudy | None = None,
    fixed_mm: tuple[float, float] | None = None,
) -> tuple[tuple[float, float], float] | None:
    """Общие серии. Для проверки секции — только её оси и уже вычисленный перенос."""
    ka, kb = a.candidate_mm_per_pt, b.candidate_mm_per_pt
    if not ka or not kb:
        return None
    equations: list[tuple[float, float, list[float], str]] = []
    for source in a.series:
        for target in b.series:
            if (source.family, source.suffix) != (target.family, target.suffix):
                continue
            keys = source.positions.keys() & target.positions.keys()
            if within is not None:
                keys.intersection_update(
                    key
                    for series in within.series
                    if (series.family, series.suffix) == (source.family, source.suffix)
                    for key in series.positions
                )
            if not keys:
                continue
            if abs(math.remainder(source.angle - target.angle, 180)) > 0.1:
                return None
            sign = 1 if abs(source.angle - target.angle) < 90 else -1
            offsets = [sign * target.positions[k] * kb - source.positions[k] * ka for k in keys]
            angle = math.radians(source.angle)
            equations.append((math.cos(angle), math.sin(angle), offsets, source.suffix))
    eligible = [e for e in equations if len(e[2]) >= 3]
    for (x, y, d, first), (u, v, t, second) in combinations(eligible, 2):
        det = x * v - y * u
        if first != second or abs(det) < math.sqrt(0.5):
            continue
        if fixed_mm is not None:
            dx, dy = fixed_mm
        else:
            dx = (v * median(d) - y * median(t)) / det
            dy = (x * median(t) - u * median(d)) / det
        worst = max(abs(i * dx + j * dy - z) for i, j, ds, _ in equations for z in ds)
        if worst <= cad_mask_site._MAX_RESIDUAL_MM:
            return (round(dx, 6), round(dy, 6)), round(worst, 3)
    return None


def _separate_roofs(plan: Plan, entry: Entry) -> dict[int, int]:
    """Дополнительный вид покрытия вне перечня перекрытий; не терять его отметку."""
    if not re.search(r"\bплит[ыа]?\s+перекрыти[яй]\b", entry.quote, re.I) or re.search(
        r"покрыти|кровл|секци|фрагмент|антресол|чердак", entry.quote, re.I
    ):
        return {}
    expected = _marks(entry.quote)
    if len(expected) != 1 or len(entry.floors) != 1 or len(plan.axes) != 3:
        return {}
    roofs = [
        v
        for v in plan.axes
        if re.fullmatch(
            r"Схема расположения плиты покрытия на отм\.\s*[+−-]\d{1,3}[.,]\d{3}",
            v.title or "",
            re.I,
        )
    ]
    if len(roofs) != 1:
        return {}
    roof = roofs[0]
    z = _marks(roof.title or "")[0]
    if z <= expected[0]:
        return {}
    left, top, right, bottom = roof.bounds_norm
    others = [v for v in plan.axes if v.roi != roof.roi]
    if len(others) != 2 or any(
        max(left, x) < min(right, u) and max(top, y) < min(bottom, v)
        for x, y, u, v in (a.bounds_norm for a in others)
    ):
        return {}
    if not any(
        "перекрыти" in (v.title or "").casefold() and _marks(v.title or "") == expected
        for v in others
    ):
        return {}
    return {roof.roi: z}


def _pairs(plan: Plan, entry: Entry) -> list[ViewPair]:
    """Только полный перечень PDF и независимая ведомость того же листа."""
    if not entry.floors or not plan.axes or plan.issues:
        return []
    slabs: dict[int, MonolithAxisStudy] = {}
    walls: dict[int, MonolithAxisStudy] = {}
    for view in plan.axes:
        if view.roi in plan.separate_roofs:
            continue
        title = (view.title or "").casefold()
        if not title or re.search(r"секци|технич|тех\.|фрагмент|часть|…|\.\.\.|,$", title):
            return []
        if "вертикальн" in title and "плит" not in title:
            numbers = floors(title)
            if not numbers or walls.keys() & set(numbers):
                return []
            walls.update(dict.fromkeys(numbers, view))
        elif "плит" in title and "перекрыти" in title and "вертикальн" not in title:
            values = _marks(title)
            if not values or values != sorted(set(values)) or slabs.keys() & set(values):
                return []
            slabs.update(dict.fromkeys(values, view))
        else:
            return []
    if sorted(walls) != entry.floors or len(slabs) != len(walls):
        return []
    expected = _marks(entry.quote)
    if expected != sorted(slabs) and not (
        re.search(r"\.\.\.|…", entry.quote) and expected == [min(slabs), max(slabs)]
    ):
        return []
    pairs = []
    for floor, z in zip(entry.floors, sorted(slabs), strict=True):
        transform = _translation(slabs[z], walls[floor])
        pairs.append(
            ViewPair(
                floor=floor,
                mark_mm=z,
                slab_roi=slabs[z].roi,
                vertical_roi=walls[floor].roi,
                residual_mm=transform[1] if transform else None,
                slab_to_vertical_mm=transform[0] if transform else None,
            )
        )
    return pairs


def _compare(plan: Plan, title: str, *, schedule: bool = False) -> None:
    other = floors(title)
    observed = set(plan.floors)
    marks = set(plan.marks_mm)
    if schedule:
        for view in plan.axes:
            if view.roi in plan.separate_roofs:
                continue
            heading = view.title or ""
            if re.search(r"\(секция\s+\d+\)", heading, re.I):
                for clause in re.split(r"\(секция\s+[\d–—-]+\)", heading, flags=re.I):
                    observed.update(floors(clause))
            else:
                observed.update(floors(heading))
            marks.update(_marks(view.title or ""))
    if observed and other and observed != set(other):
        plan.issues.append("Расходятся номера этажей")
    expected = _marks(title)
    if (
        marks
        and expected
        and set(expected) != marks
        and not (re.search(r"\.\.\.|…", title) and expected == [min(marks), max(marks)])
    ):
        plan.issues.append("Расходятся отметки")
    buildings = set(_GRID.findall(title))
    if len(plan.grids) == len(buildings) == 1 and buildings != set(plan.grids):
        plan.issues.append("Корпус не совпадает с сеткой")


def qualified_axes(marks: MonolithAxesMeta, grid: str) -> bool:
    names = marks.x_pt.keys() | marks.y_pt.keys()
    return bool(names) and (
        all(re.fullmatch(rf"{re.escape(grid)}[/.]\w+", n) for n in names)
        or all(re.fullmatch(rf"\w+[/.]{re.escape(grid)}", n) for n in names)
    )


def ambiguous_grid(title: str, grid: str) -> bool:
    return bool(
        (set(_GRID.findall(title)) | set(_FLOOR_GRID.findall(title))) - {grid}
        or re.search(r"секци|корпус\w*\s*№?\s*\d+\s*(?:[,–—/+-]|\.\d|и\s*№?\s*\d)", title, re.I)
    )


def _plain_axes(marks: MonolithAxesMeta, grid: str, k: float) -> cad_mask_site._Axes | None:
    """Без выбора между префиксом и суффиксом по отдельной числовой оси."""
    names = marks.x_pt.keys() | marks.y_pt.keys()
    prefix = all(re.fullmatch(rf"{re.escape(grid)}[/.]\w+", n) for n in names)

    def label(name: str) -> str:
        return re.split(r"[/.]", name)[-1 if prefix else 0]

    result: cad_mask_site._Axes = ({}, {})
    for i, group in enumerate((marks.x_pt, marks.y_pt)):
        sign = -1 if i or marks.rotation_deg == 90 else 1
        result[i].update({(grid, label(n)): sign * value * k for n, value in group.items()})
        if len(result[i]) != len(group) or len(set(result[i].values())) < 4:
            return None
    return result


def _consistent_network(grid: str, bases: dict[str, cad_mask_site._Axes]) -> bool:
    """Каждый лист сверяется с каждым, включая шаг и замыкание через опору."""
    if len(bases) > 64:
        return False
    reference = next(iter(bases.values()))
    offsets = {}
    for key, basis in bases.items():
        if any(a.keys() != b.keys() for a, b in zip(basis, reference, strict=True)):
            return False
        try:
            dx, dy, _ = cad_mask_site._align(basis, reference)
        except ValueError:
            return False
        offsets[key] = (dx, dy)
    network = cad_site_axes.audit(grid, bases, offsets)
    return len(network.edges) == len(bases) * (len(bases) - 1) // 2 and all(
        not edge.issues
        and all(
            abs(a - b) <= network.tolerance_mm
            for direction in edge.directions.values()
            for a, b in direction.spans_mm
        )
        for edge in network.edges
    )


def _bind_plain_grids(document: MonolithPagesFile, passport: Passport) -> None:
    """Привязка паспорта, а не разрешение на перенос контуров из другого окна."""
    if not any(p.diagnostics.view_fallback == "unassigned_grid" for p in document.pages):
        return
    anchors: dict[str, dict[int, cad_mask_site._Axes]] = defaultdict(dict)
    groups: dict[tuple[str, tuple[int, ...]], dict[int, cad_mask_site._Axes]] = defaultdict(dict)
    for p in document.pages:
        plan = passport.plans[p.page]
        diag = p.diagnostics
        if (
            plan.issues
            or p.status != "ok"
            or diag.view_fallback
            or diag.line_warning
            or len(diag.region_candidates) != 1
            or len(plan.grids) != 1
        ):
            continue
        view = diag.region_candidates[0]
        grid = plan.grids[0]
        axes = view.building_axes[grid]
        scale = diag.view_scales.get(f"{view.roi}.{grid}")
        if (
            view.marker_warnings
            or not qualified_axes(axes, grid)
            or ambiguous_grid(plan.title, grid)
            or view.axes != axes
            or axes.rotation_deg not in (0, 90)
            or set(view.line_confirmed_marks) != axes.x_pt.keys() | axes.y_pt.keys()
            or not scale
            or not scale.confirmed
            or not scale.mm_per_pt
            or not 0 < scale.mm_per_pt <= 100000
            or scale.source not in ("axis_grid", "dimension_chains")
            or scale.engine_status != "dimension_checks_passed"
        ):
            continue
        if basis := _plain_axes(axes, grid, scale.mm_per_pt):
            anchors[grid][p.page] = basis

    for p in document.pages:
        diag = p.diagnostics
        if diag.view_fallback != "unassigned_grid":
            continue
        plan = passport.plans[p.page]
        plan.grid_hold = "Нет единственной сетки с проверенным масштабом"
        scale = p.scale
        if (
            p.status != "ok"
            or plan.issues
            or plan.grids
            or len(diag.axis_checks) != 1
            or not p.axes
            or not scale
            or not scale.confirmed
            or scale.source != "axis_grid"
            or scale.engine_status != "dimension_checks_passed"
            or not scale.mm_per_pt
            or not 0 < scale.mm_per_pt <= 100000
            or diag.line_warning
        ):
            continue
        view = diag.axis_checks[0]
        local = view.axes
        if (
            not local
            or view.marker_warnings
            or view.building_axes
            or local.rotation_deg != p.axes.rotation_deg
            or local.rotation_deg not in (0, 90)
            or local.x_pt != p.axes.x_pt
            or local.y_pt != p.axes.y_pt
            or set(view.line_confirmed_marks) != local.x_pt.keys() | local.y_pt.keys()
            or any(re.search(r"[/.]", n) for n in view.line_confirmed_marks)
        ):
            plan.grid_hold = "Оси локальной рамки расходятся с осями листа"
            continue
        titles = [plan.title, *(s.quote for s in plan.stamps)]
        if plan.schedule:
            titles.append(plan.schedule.quote)
        direct = {g for title in titles for g in _GRID.findall(title)}
        named = direct | {g for title in titles for g in _FLOOR_GRID.findall(title)}
        if not named:
            plan.grid_hold = "Нет явной подписи корпуса"
            continue
        if len(named) > 1 or any(ambiguous_grid(t, next(iter(named))) for t in titles):
            plan.grid_hold = "Неоднозначная подпись корпуса или секции"
            continue
        possible: dict[str, list[int]] = {}
        conflicts = set()
        for grid, candidates in anchors.items():
            basis = _plain_axes(local, grid, scale.mm_per_pt)
            if not basis:
                continue
            for n, ref in candidates.items():
                if any(a.keys() != b.keys() for a, b in zip(basis, ref, strict=True)):
                    continue
                network = cad_site_axes.audit(grid, {"local": basis, "ref": ref}, {"ref": (0, 0)})
                if network.allows("local", "ref"):
                    possible.setdefault(grid, []).append(n)
                else:
                    conflicts.add(grid)
        matches = sorted(possible)
        if len(matches) != 1 or named != set(matches) or named & conflicts:
            plan.grid_hold = "Нет согласия подписи корпуса и независимых опорных сеток"
            continue
        grid = matches[0]
        refs = tuple(sorted(possible[grid]))
        if not direct and len(refs) < 2:
            plan.grid_hold = "Для подписи в названии этажа нужны две опорные сетки"
            plan.disputed_grid = grid
            continue
        basis = _plain_axes(local, grid, scale.mm_per_pt)
        if basis:
            groups[grid, refs][p.page] = basis

    # Обычный лист не становится новой опорой. Разные составы осей независимы.
    for (grid, refs), pages in groups.items():
        aligned = {str(n): anchors[grid][n] for n in refs}
        aligned.update({str(n): basis for n, basis in pages.items()})
        consistent = _consistent_network(grid, aligned)
        for n in pages:
            plan = passport.plans[n]
            if not consistent:
                plan.grid_hold = "Не согласованы пролёты или привязки листов к опорным сеткам"
                # Снятие привязки не должно разрешать переход сквозь техэтаж.
                plan.disputed_grid = grid
                continue
            plan.grids = [grid]
            plan.grid_anchors = list(refs)
            plan.grid_hold = None


def collect(
    document: MonolithPagesFile, revision: UUID, digest: str, blocks: Sequence[cad_floor_text.Block]
) -> Passport:
    passport = Passport(pdf_revision=revision, masks_sha256=digest, plans={})
    for page in document.pages:
        diag = page.diagnostics
        title = " ".join((page.sheet.title or "").split())
        ev = diag.plan_evidence
        thickness = set(ev.thickness_mm if ev else [])
        if diag.slab_frames:
            thickness.update(f.thickness_mm for f in diag.slab_frames.frames)
        for element in page.elements:
            mm = element.details.get("mm")
            if element.element_class == "depth_label" and type(mm) is int and 10 <= mm <= 9999:
                thickness.add(mm)
        plan = Plan(
            title=title,
            kind=page.sheet.kind,
            grids=sorted({g for v in diag.region_candidates for g in v.building_axes}),
            floors=floors(title),
            marks_mm=_marks(title),
            thickness_mm=sorted(thickness),
            special=[k for k, pattern in _SPECIAL.items() if re.search(pattern, title, re.I)],
            axes=diag.axis_series,
            section_page=ev.section.page if ev and ev.section else None,
        )
        if ev and ev.floors and len(plan.grids) == 1:
            if plan.floors and plan.floors != ev.floors:
                plan.issues.append("Этажи заголовка не совпадают с таблицей")
            elif not plan.floors and not re.search(r"\bнад\b", title, re.I):
                plan.floors = ev.floors
        passport.plans[page.page] = plan

    targets: dict[tuple[str, str], set[int]] = defaultdict(set)
    keys: dict[int, set[tuple[str, str]]] = defaultdict(set)
    entries: dict[tuple[str, str], list[Entry]] = defaultdict(list)
    names: dict[int, set[str]] = defaultdict(set)
    seen: set[tuple[int, str]] = set()
    for n, rid, kind, raw in blocks:
        body = cad_floor_text._PAGE.split(raw, maxsplit=1)[0]
        stamp = parse_stamp(body)
        code = stamp.code.value if stamp and stamp.code else None
        if code and stamp and stamp.sheet:
            key = code, stamp.sheet.value
            targets[key].add(n)
            keys[n].add(key)
        name = stamp.name.value.strip(" |") if stamp and stamp.name else ""
        if name:
            names[n].add(name)
        if stamp and n in passport.plans:
            note = " | ".join(
                x for x in (code, stamp.sheet.value if stamp.sheet else "", name) if x
            )
            if note and (n, note) not in seen:
                seen.add((n, note))
                plan = passport.plans[n]
                plan.stamps.append(Citation(page=n, region=rid, quote=note))
                _compare(plan, name)
        if kind in ("text", "table"):
            for entry in _text(passport, (n, rid, kind, body), code):
                entries[entry.code, entry.sheet].append(entry)

    for key, variants in entries.items():
        candidates = targets[key]
        # Нумерация записки и графической части может начинаться с 1 дважды.
        # Различаем только при совпадении явного имени раздела и перезапуске нумерации.
        start = variants[0].page
        if (
            len(candidates) > 1
            and keys[start] == {(key[0], "1")}
            and len(names[start]) == 1
            and all(v.page == start for v in variants)
            and all(n < start or names[n] == names[start] for n in candidates)
        ):
            candidates = {n for n in candidates if n >= start}
        if len(candidates) == 1:
            n = next(iter(candidates))
            if (
                len(keys[n]) == 1
                and len({v.quote for v in variants}) == 1
                and re.match(r"^разрезы?\s", variants[0].quote, re.I)
            ):
                passport.sections.append(variants[0].model_copy(update={"target": n}))
                continue
            if n in passport.plans and len(keys[n]) == 1:
                plan = passport.plans[n]
                if len({v.quote for v in variants}) == 1:
                    entry = variants[0]
                    entry.target = n
                    plan.schedule = entry
                    plan.separate_roofs = _separate_roofs(plan, entry)
                    _compare(plan, entry.quote, schedule=True)
                    plan.pairs = _pairs(plan, entry)
                    continue
                plan.issues.append("Разные названия в ведомости")
        passport.unlinked.extend(variants)
    _bind_plain_grids(document, passport)
    return passport
