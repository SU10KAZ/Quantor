"""Подготовка проверяемых пар для отдельной пробной сцены CAD."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TypedDict
from uuid import NAMESPACE_URL, uuid5

from app.contracts.cad_monolith import MonolithAxisStudy, MonolithPagesFile
from app.services import cad_floor_text, cad_site_passport

_COLUMN = re.compile(
    r"^\|\s*([^|]{1,32})\|\s*(Колонна|Пилон)\s+монолитн(?:ая|ый)\s+"
    r"(\d{3,4})\s*[xх×]\s*(\d{3,4})\s*(?:мм)?\s*\|\s*(\d{1,5})\s*\|$",
    re.I,
)
_SPECIAL = re.compile(r"технич|\bтех\.|антресол|покрыти|чердак", re.I)


def _columns(blocks: Sequence[cad_floor_text.Block]) -> dict[int, list[dict[str, object]]]:
    result: dict[int, list[dict[str, object]]] = defaultdict(list)
    for n, region, kind, body in blocks:
        if kind not in ("text", "table"):
            continue
        active = False
        for line in cad_floor_text._PAGE.split(body, maxsplit=1)[0].splitlines():
            line = line.strip().replace("**", "")
            if not line or line.startswith(">"):
                continue
            if line.strip("| ").casefold() == "ведомость колонн и пилонов":
                active = True
            elif not line.startswith("|"):
                active = bool(re.fullmatch(r"ведомость колонн и пилонов", line.lstrip("# "), re.I))
            elif active and (match := _COLUMN.fullmatch(line)):
                result[n].append(
                    {
                        "region": str(region),
                        "mark": match[1].strip(),
                        "kind": "column" if match[2].casefold() == "колонна" else "pylon",
                        "size": sorted((int(match[3]), int(match[4]))),
                        "count": int(match[5]),
                        "quote": line,
                    }
                )
    return result


def _visual(view: MonolithAxisStudy, rotation: int, width: float) -> MonolithAxisStudy:
    """Уравнение прямой n·p=c при повороте (x,y) → (width-y,x)."""
    if rotation == 0:
        return view
    if rotation != 90:
        raise ValueError("unsupported_rotation")
    series = []
    for s in view.series:
        angle = (s.angle + 90) % 180
        sign = -1 if s.angle >= 90 else 1
        dx = math.cos(math.radians(angle)) * width
        positions = {key: sign * value + dx for key, value in s.positions.items()}
        series.append(s.model_copy(update={"angle": angle, "positions": positions}))
    return view.model_copy(update={"series": series})


def _intermediate(
    passport: cad_site_passport.Passport, code: str, bottom: int, top: int
) -> list[int]:
    """Проверять и листы без разобранных осей: в ведомости бывает отдельное покрытие."""
    pages = []
    for n, plan in passport.plans.items():
        if plan.schedule and plan.schedule.code != code:
            continue
        texts = [plan.title, *(v.title or "" for v in plan.axes)]
        if plan.schedule:
            texts.append(plan.schedule.quote)
        if any(
            _SPECIAL.search(text) and any(bottom < z < top for z in cad_site_passport._marks(text))
            for text in texts
        ):
            pages.append(n)
    return sorted(pages)


class _Adjacent(TypedDict):
    slab_view: str
    vertical_view: str
    floors: list[int]
    marks: list[int]
    sheets: list[str]
    residual_mm: float


def _adjacent(
    document: MonolithPagesFile,
    passport: cad_site_passport.Passport,
    code: str,
    reference: MonolithAxisStudy,
    views: dict[str, dict[str, object]],
) -> list[_Adjacent]:
    """Соседство по ведомости даёт только кандидата. Нужны ещё отметки на вертикалях."""
    result: list[_Adjacent] = []
    pages = {p.page: p for p in document.pages}
    for n, plan in passport.plans.items():
        wall = passport.plans.get(n + 1)
        if not wall or not plan.schedule or not wall.schedule:
            continue
        if (
            plan.schedule.code != code
            or wall.schedule.code != code
            or int(plan.schedule.sheet) + 1 != int(wall.schedule.sheet)
            or any(p.pairs or p.issues or p.special or len(p.axes) != 1 for p in (plan, wall))
            or plan.kind != "horizontal"
            or wall.kind != "vertical"
            or wall.marks_mm
            or cad_site_passport._marks(wall.schedule.quote)
            or not wall.floors
            or wall.floors[0] <= 0
            or wall.floors != wall.schedule.floors
            or plan.floors
            or not plan.marks_mm
            or sorted(set(plan.marks_mm)) != plan.marks_mm
            or plan.marks_mm != cad_site_passport._marks(plan.schedule.quote)
            or len(plan.marks_mm) < len(wall.floors)
            or "перекрыти" not in plan.schedule.quote.casefold()
            or "вертикальн" not in wall.schedule.quote.casefold()
        ):
            continue
        slab_view, wall_view = plan.axes[0], wall.axes[0]
        if (
            cad_site_passport._marks(slab_view.title or "") != plan.marks_mm
            or cad_site_passport.floors(wall_view.title or "") != wall.floors
            or "перекрыти" not in (slab_view.title or "").casefold()
            or "вертикальн" not in (wall_view.title or "").casefold()
            or cad_site_passport._marks(wall_view.title or "")
            or any(
                re.search(r"секци|фрагмент|часть|технич|тех\.|покрыти|…|\.\.\.|,$", text, re.I)
                for text in (
                    slab_view.title or "",
                    wall_view.title or "",
                    plan.schedule.quote,
                    wall.schedule.quote,
                )
            )
        ):
            continue
        candidates: dict[str, dict[str, object]] = {}
        aligned = []
        for page, v, role in [(n, slab_view, "slab"), (n + 1, wall_view, "vertical")]:
            diag = pages[page].diagnostics
            if diag.rotation not in (0, 90) or len(diag.page_size_pt) != 2:
                break
            local = _visual(v, diag.rotation, diag.page_size_pt[0])
            transform = cad_site_passport._translation(local, reference)
            if not transform:
                break
            (dx, dy), residual = transform
            aligned.append((local, dx, dy))
            candidates[f"{page}.{v.roi}"] = {
                "page": page,
                "role": role,
                "size_pt": diag.page_size_pt,
                "rotation": diag.rotation,
                "offset_mm": (dx, -dy),
                "residual_mm": residual,
                "mm_per_pt": v.candidate_mm_per_pt,
                "bounds": v.bounds_norm,
                "marks": plan.marks_mm,
            }
        if len(candidates) != 2:
            continue
        (a, ax, ay), (b, bx, by) = aligned
        check = cad_site_passport._translation(a, b, within=reference, fixed_mm=(ax - bx, ay - by))
        if not check:
            continue
        views.update(candidates)
        result.append(
            {
                "slab_view": f"{n}.{slab_view.roi}",
                "vertical_view": f"{n + 1}.{wall_view.roi}",
                "floors": wall.floors,
                "marks": plan.marks_mm,
                "sheets": [plan.schedule.sheet, wall.schedule.sheet],
                "residual_mm": check[1],
            }
        )
    return result


def _foreign_marks(quote: str, titles: list[str], marks: set[int], section: str) -> list[int]:
    """Исключить отметку лишь при явном диапазоне другой секции в двух источниках."""
    result = []
    for z in sorted(marks):
        labels = [text for text in titles if z in cad_site_passport._marks(text)]
        if not labels or cad_site_passport._marks(quote).count(z) != 1:
            continue
        ranges = set()
        for label in labels:
            match = re.search(r"\bсекци[яи]\s*(\d+)\s*[-–]\s*(\d+)\)?\s*$", label, re.I)
            if not match or re.search(r"\bсекци", label[: match.start()], re.I):
                break
            ranges.add(match.groups())
        else:
            if len(ranges) != 1:
                continue
            ((lo, hi),) = ranges
            if int(lo) >= int(hi) or int(lo) <= int(section) <= int(hi):
                continue
            for clause in re.split(r"\)\s+и\s+", quote, flags=re.I):
                if z not in cad_site_passport._marks(clause):
                    continue
                span = rf"{lo}\s*[-–]\s*{hi}"
                if re.fullmatch(
                    rf"(?:(?!\bсекци)[^()])*\((?:секци[ия]\s*{span}|{span}\s*секци[ия])\)\s*",
                    clause,
                    re.I,
                ):
                    result.append(z)
    return result


def _supplements(
    document: MonolithPagesFile,
    passport: cad_site_passport.Passport,
    code: str,
    reference: MonolithAxisStudy,
    views: dict[str, dict[str, object]],
    first: int,
    bottom: int,
    used: set[int],
) -> dict[str, object]:
    """Поиск пропусков. Назначение этажа требует ещё независимой строки разреза."""
    pages = {p.page: p for p in document.pages}
    slabs: dict[str, list[int]] = {}
    walls: dict[str, list[int]] = {}
    basis: dict[str, tuple[MonolithAxisStudy, float, float]] = {}
    sections: dict[str, str] = {}
    stamps: dict[str, dict[str, str]] = {}
    roofs = []
    special: dict[int, list[int]] = {}
    for n, plan in passport.plans.items():
        if not plan.schedule or plan.schedule.code == code:
            for text in [plan.title, plan.schedule.quote if plan.schedule else ""] + [
                v.title or "" for v in plan.axes
            ]:
                if _SPECIAL.search(text):
                    special.setdefault(n, []).extend(cad_site_passport._marks(text))
        if plan.pairs:
            continue
        diag = pages[n].diagnostics
        if len(diag.page_size_pt) != 2 or diag.rotation not in (0, 90):
            continue
        for view in plan.axes:
            title = (view.title or "").casefold()
            if not title or re.search(r"технич|тех\.|фрагмент|часть|…|\.\.\.|,$", title):
                continue
            local = _visual(view, diag.rotation, diag.page_size_pt[0])
            transform = cad_site_passport._translation(local, reference)
            if not transform:
                continue
            (dx, dy), residual = transform
            name = f"{n}.{view.roi}"
            entry = plan.schedule
            missing = entry is None
            if missing and {s.quote for s in plan.stamps} == {code}:
                matches = [
                    e
                    for e in passport.unlinked
                    if e.code == code and e.quote.casefold().startswith(title + " и ")
                ]
                if len(matches) == 1:
                    entry = matches[0]
            if not entry or entry.code != code:
                continue
            marks = cad_site_passport._marks(title)
            expected = cad_site_passport._marks(entry.quote)
            if "плит" in title and "вертикальн" not in title:
                if not marks or marks != sorted(set(marks)) or not set(marks) <= set(expected):
                    continue
                if "покрыти" in title and "покрыти" in entry.quote.casefold():
                    if len(marks) != 1 or missing:
                        continue
                    roofs.append(name)
                elif "перекрыти" in title and 0 < min(marks) <= max(marks) < bottom:
                    # Локальная привязка даже на смешанном листе: номер секции
                    # должен стоять непосредственно у этой отметки в ведомости.
                    section = re.search(r"\bсекция\s*(\d+)$", title)
                    if section:
                        if len(marks) != 1 or not re.search(
                            rf"{re.escape(cad_site_passport._LEVEL.findall(title)[0])}"
                            rf"\s*\({section[1]}\s+секция\)",
                            entry.quote,
                            re.I,
                        ):
                            continue
                        if set(plan.issues) - {"Расходятся отметки"}:
                            continue
                        sections[name] = section[1]
                    elif plan.issues or expected != marks or "секци" in title:
                        continue
                    slabs[name] = marks
                else:
                    continue
                role = "slab"
            elif "вертикальн" in title and "плит" not in title:
                numbers = cad_site_passport.floors(title.split("отм.")[0])
                if (
                    not numbers
                    or plan.issues
                    or numbers != entry.floors
                    or not 0 < min(numbers) <= max(numbers) < first
                    or used.intersection(numbers)
                    or "вертикальн" not in entry.quote.casefold()
                ):
                    continue
                if marks:
                    match = re.search(r"отм\.\s*([+\d,. ]+)\(секция (\d+)\)", title)
                    if not match:
                        continue
                    marks = cad_site_passport._marks(match[1])
                    if len(marks) != len(numbers):
                        continue
                    sections[name] = match[2]
                elif "секци" in title:
                    section = re.search(r"\((\d+)\s+секция\)$", title)
                    if not section or section[0] not in entry.quote.casefold():
                        continue
                    sections[name] = section[1]
                walls[name] = numbers
                role = "vertical"
            else:
                continue
            basis[name] = local, dx, dy
            if missing:
                stamps[name] = {"code": code, "sheet": entry.sheet}
            views[name] = {
                "page": n,
                "role": role,
                "size_pt": diag.page_size_pt,
                "rotation": diag.rotation,
                "offset_mm": (dx, -dy),
                "residual_mm": residual,
                "mm_per_pt": view.candidate_mm_per_pt,
                "bounds": view.bounds_norm,
                "marks": marks,
            }
    compatible = {}
    for slab in slabs:
        a, x, y = basis[slab]
        for wall in walls:
            if slab in sections and wall in sections and sections[slab] != sections[wall]:
                continue
            b, u, v = basis[wall]
            check = cad_site_passport._translation(a, b, within=reference, fixed_mm=(x - u, y - v))
            if check:
                compatible[f"{slab}/{wall}"] = check[1]
    foreign = {}
    for section_id in sorted(set(sections.values())):
        by_page = {}
        for n, marks in special.items():
            plan = passport.plans[n]
            if not plan.schedule or plan.schedule.code != code or not plan.stamps:
                continue
            if set(plan.issues) - {"Расходятся отметки"}:
                continue
            other = _foreign_marks(
                plan.schedule.quote,
                [plan.title, *(v.title or "" for v in plan.axes)],
                set(marks),
                section_id,
            )
            if other:
                by_page[str(n)] = other
        if by_page:
            foreign[section_id] = by_page
    return {
        "view_sections": sections,
        "foreign": foreign,
        "sections": [e.model_dump(mode="json") for e in passport.sections if e.code == code],
        "slabs": slabs,
        "walls": walls,
        "roofs": roofs,
        "stamps": stamps,
        "compatible": compatible,
        "special": {str(n): sorted(set(z)) for n, z in special.items() if z},
    }


def prepare(
    document: MonolithPagesFile,
    passport: cad_site_passport.Passport,
    pdf: str,
    blocks: Sequence[cad_floor_text.Block],
) -> dict[str, object]:
    if uuid5(NAMESPACE_URL, pdf) != passport.pdf_revision:
        raise ValueError("different_revision")
    columns = _columns(blocks)
    counts = Counter(pair.floor for p in passport.plans.values() for pair in p.pairs)
    reference = None
    scope = None
    views: dict[str, dict[str, object]] = {}
    levels: list[cad_site_passport.ViewPair] = []
    sources: dict[int, int] = {}
    held: list[dict[str, object]] = []
    for page in sorted(document.pages, key=lambda p: p.page):
        n = page.page
        plan = passport.plans[n]
        if not plan.pairs:
            continue
        diag = page.diagnostics
        local = {v.roi: v for v in plan.axes}
        if len(local) != len(plan.axes) or not plan.schedule or plan.issues:
            raise ValueError("ambiguous_plan")
        for pair in plan.pairs:
            reason = None
            if counts[pair.floor] != 1 or pair.floor <= 0:
                reason = "ambiguous_floor"
            elif scope is not None and plan.schedule.code != scope:
                reason = "different_document_code"
            elif pair.residual_mm is None or pair.slab_to_vertical_mm is None:
                reason = "unverified_pair"
            elif len(diag.page_size_pt) != 2 or diag.rotation not in (0, 90):
                reason = "unsupported_page"
            if reason:
                held.append({"page": n, "floor": pair.floor, "reason": reason})
                continue
            slab, wall = local[pair.slab_roi], local[pair.vertical_roi]
            basis = _visual(slab, diag.rotation, diag.page_size_pt[0])
            target = reference or basis
            offsets = [
                cad_site_passport._translation(
                    _visual(v, diag.rotation, diag.page_size_pt[0]), target
                )
                for v in (slab, wall)
            ]
            if not offsets[0] or not offsets[1]:
                held.append({"page": n, "floor": pair.floor, "reason": "inconsistent_axes"})
                continue
            reference = target
            scope = plan.schedule.code
            for v, role, transform in zip((slab, wall), ("slab", "vertical"), offsets, strict=True):
                assert transform is not None
                (dx, dy), residual = transform
                key = f"{n}.{v.roi}"
                data: dict[str, object] = {
                    "page": n,
                    "role": role,
                    "size_pt": diag.page_size_pt,
                    "rotation": diag.rotation,
                    "offset_mm": (dx, -dy),
                    "residual_mm": residual,
                    "mm_per_pt": v.candidate_mm_per_pt,
                    "bounds": v.bounds_norm,
                    "marks": cad_site_passport._marks(v.title or ""),
                }
                if key in views and views[key] != data:
                    raise ValueError("inconsistent_view")
                views[key] = data
            levels.append(pair)
            sources[pair.floor] = n
    anchor = f"{sources[levels[0].floor]}.{levels[0].slab_roi}" if levels else None
    levels.sort(key=lambda pair: pair.floor)
    adjacent = []
    supplements: dict[str, object] = {}
    if levels and reference and scope:
        adjacent = _adjacent(document, passport, scope, reference, views)
        supplements = _supplements(
            document,
            passport,
            scope,
            reference,
            views,
            levels[0].floor,
            levels[0].mark_mm,
            {f for item in adjacent for f in item["floors"]},
        )
    tops = {pair.floor: pair.mark_mm for pair in levels}
    for candidate in adjacent:
        for floor, mark in zip(candidate["floors"], candidate["marks"], strict=False):
            tops.setdefault(floor, mark)
    blockers = {
        floor: _intermediate(passport, scope, mark, tops[floor + 1])
        for floor, mark in tops.items()
        if scope and floor + 1 in tops
    }
    rows = []
    for pair in levels:
        n = sources[pair.floor]
        rows.append(
            {
                "floor": pair.floor,
                "top_mm": pair.mark_mm,
                "slab_view": f"{n}.{pair.slab_roi}",
                "vertical_view": f"{n}.{pair.vertical_roi}",
                "intermediate_pages": blockers.get(pair.floor, []),
            }
        )
    return {
        "accepted": False,
        "pdf": pdf,
        "revision_id": str(passport.pdf_revision),
        "job_id": str(uuid5(passport.pdf_revision, passport.masks_sha256)),
        "masks_sha256": passport.masks_sha256,
        "views": views,
        "levels": rows,
        "reference": anchor,
        "supplements": supplements,
        "adjacent": adjacent,
        "adjacent_blockers": {
            str(floor): blockers[floor]
            for candidate in adjacent
            for floor in candidate["floors"]
            if floor in blockers
        },
        "columns": {key: columns[int(key)] for key in sorted({k.split(".")[0] for k in views})},
        "held": held,
    }
