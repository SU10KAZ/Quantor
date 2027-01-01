"""Контроль пропущенной отметки по сечениям листа и разрезу того же корпуса."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.plan_evidence import Line, Rect


@dataclass(frozen=True)
class SectionCandidate:
    grid: str
    marks: frozenset[str]
    floor: int
    top: int
    pairs: list[tuple[Rect, Rect]]


def section_candidate(
    grid: str,
    marks: frozenset[str],
    floor: int,
    thickness: int,
    plan: Rect,
    lines: list[Line],
) -> SectionCandidate | None:
    from cad_monolith.plan_evidence import section_pairs

    # Только полоса сечений под планом. Подпись из легенды справа и отметки
    # внутри самого плана не могут служить независимым источником.
    outside = [
        s
        for s in lines
        if s.z_mm is not None
        and plan[0] <= s.bounds[0] < s.bounds[2] <= plan[2]
        and s.bounds[1] >= plan[3]
    ]
    if not 4 <= len(outside) <= 256:
        return None
    controls = {s.z_mm for s in outside if s.z_mm is not None}
    pairs = section_pairs(outside, thickness, controls)
    if not pairs or (top := pairs[0][0].z_mm) is None:
        return None
    return SectionCandidate(
        grid, marks, floor, top, [(a.bounds, b.bounds) for a, b in pairs]
    )


def section_levels(
    lines: list[Line],
    grid: str,
    marks: frozenset[str],
    singles: dict[int, Rect] | None = None,
) -> dict[int, tuple[Rect, Rect]]:
    """Два ряда выносок по разные стороны заголовка корпуса, над общей осью разреза."""
    titles = [s for s in lines if s.text.casefold() == f"корпус {grid}".casefold()]
    if len(titles) != 1:
        return {}
    x, y, r, bottom = titles[0].bounds
    mid = (x + r) / 2
    headings = [
        s
        for s in lines
        if re.fullmatch(r"разрез\s+(\w+)\s*[-–—]\s*\1", s.text, re.IGNORECASE)
        and s.bounds[0] <= mid <= s.bounds[2]
        and s.bounds[3] < y
    ]
    if not headings:
        return {}
    axes = [
        s
        for s in lines
        if s.text in marks and s.text.endswith(f"/{grid}") and s.bounds[1] > bottom
    ]
    rows: list[list[Line]] = []
    for axis in sorted(axes, key=lambda s: s.bounds[1]):
        if not rows or rows[-1][0].bounds[3] < axis.bounds[1]:
            rows.append([])
        rows[-1].append(axis)
    baselines = [
        row
        for row in rows
        if len(row) >= 3
        and min(s.bounds[0] for s in row) < mid < max(s.bounds[2] for s in row)
    ]
    if len(baselines) != 1:
        return {}
    (axes,) = baselines
    if len({s.text for s in axes}) != len(axes):
        return {}
    end = axes[0].bounds[1]
    left = min(s.bounds[0] for s in axes)
    right = max(s.bounds[2] for s in axes)
    if not left < mid < right or any(
        re.match(r"разрез\s+", s.text, re.IGNORECASE)
        and bottom < s.bounds[1] < end
        and left < s.bounds[0] < right
        for s in lines
    ):
        return {}
    labels: dict[int, list[Rect]] = {}
    for line in lines:
        a, b, c, d = line.bounds
        if bottom < b < d < end and left < a < c < right and line.z_mm is not None:
            labels.setdefault(line.z_mm, []).append(line.bounds)
    levels: dict[int, tuple[Rect, Rect]] = {}
    for z, boxes in labels.items():
        if len(boxes) != 2:
            continue
        u, v = sorted(boxes)
        if u[2] < mid < v[0] and abs(u[1] - v[1]) <= 0.4 * (u[3] - u[1]):
            levels[z] = u, v
    # Одиночные подписи того же столбца годятся для показа, но не
    # для восстановления пропущенной отметки или подтверждения высоты.
    if singles is not None and len(levels) >= 2:
        for z, boxes in labels.items():
            if len(boxes) != 1:
                continue
            box = boxes[0]
            side = int(box[0] > mid)
            if all(
                max(box[0], row[side][0]) < min(box[2], row[side][2])
                and (box[3] < row[side][1] if z > h else box[1] > row[side][3])
                for h, row in levels.items()
            ):
                singles[z] = box
    return levels


def confirmed_interval(
    candidate: SectionCandidate,
    levels: dict[int, tuple[Rect, Rect]],
    anchors: dict[int, list[int]],
) -> tuple[int, int] | None:
    """Соседние планы ограничивают выбор, сами отметки никогда не интерполируются."""
    floor = candidate.floor
    lo = max((i for i in anchors if i < floor), default=None)
    hi = min((i for i in anchors if i > floor), default=None)
    if lo is None or hi is None or floor in anchors:
        return None
    if len(anchors[lo]) != 1 or len(anchors[hi]) != 1:
        return None
    a, b = anchors[lo][0], anchors[hi][0]
    if a not in levels or b not in levels or not a < candidate.top < b:
        return None
    band = sorted(z for z in levels if a <= z <= b)
    if len(band) != hi - lo + 1 or band[floor - lo] != candidate.top:
        return None
    for side in (0, 1):
        boxes = [levels[z][side] for z in band]
        if any(u[1] <= v[3] for u, v in pairwise(boxes)):
            return None
        if max(box[0] for box in boxes) >= min(box[2] for box in boxes):
            return None
    return lo, hi


def check_sections(
    pdf: pymupdf.Document,
    plans: set[int],
    known: dict[str, dict[int, list[int]]],
    candidates: dict[int, SectionCandidate],
    read_lines: Callable[[pymupdf.Page], list[Line]],
    grids: dict[str, set[str]] | None = None,
    sections: dict[str, dict[str, object]] | None = None,
) -> dict[int, dict[str, object]]:
    """Один проход по тому для восстановления отметок и независимой диагностики.

    Совпавшие разрезы подтверждают друг друга: берётся один, страницы всех — в
    `confirmed_pages`. Любое расхождение между ними по-прежнему снимает доказательство.
    """
    if not candidates and not grids:
        return {}
    # Планы одного этажа с одной отметкой согласны. Разные отметки остаются
    # списком, и confirmed_interval такую опору отклоняет.
    tops = {
        grid: {floor: sorted(set(values)) for floor, values in floors.items()}
        for grid, floors in known.items()
    }
    # Рядом с каждым свидетельством — отметки, по которым сверяются разрезы.
    matches: dict[int, list[tuple[list[int], dict[str, object]] | None]] = {
        n: [] for n in candidates
    }
    found: dict[str, list[tuple[dict[int, int], dict[str, object]]]] = {}
    for i in range(len(pdf)):
        if i + 1 in plans:
            continue
        try:
            page = pdf[i]
            text = page.get_text("text").casefold()
            if "разрез" not in text or "корпус" not in text:
                continue
            lines = read_lines(page)
        except (RuntimeError, ValueError):
            # Не пропускать возможный конкурирующий разрез.
            return {}
        for grid, marks in (grids or {}).items():
            singles: dict[int, Rect] = {}
            paired = section_levels(lines, grid, frozenset(marks), singles)
            if not paired:
                continue
            labels = {z: list(pair) for z, pair in paired.items()}
            labels.update({z: [box] for z, box in singles.items()})
            w, h = page.rect.width, page.rect.height
            row: dict[str, object] = {
                "page": i + 1,
                "labels": {
                    str(z): [(a / w, b / h, c / w, d / h) for a, b, c, d in boxes]
                    for z, boxes in labels.items()
                    if all(0 <= a < c <= w and 0 <= b < d <= h for a, b, c, d in boxes)
                },
            }
            # Сверяются все прочитанные отметки, в том числе не попавшие в показ.
            found.setdefault(grid, []).append(
                ({z: len(b) for z, b in labels.items()}, row)
            )
        for n, c in candidates.items():
            controls = section_levels(lines, c.grid, c.marks)
            if not controls:
                continue
            anchors = tops.get(c.grid, {})
            interval = confirmed_interval(c, controls, anchors)
            if interval is None:
                matches[n].append(None)
                continue
            lo, hi = anchors[interval[0]][0], anchors[interval[1]][0]
            proof: dict[str, object] = {
                "page": i + 1,
                "grid": c.grid,
                "anchor_floors": interval,
                "labels_pt": controls[c.top],
                "pairs_pt": c.pairs,
            }
            matches[n].append((sorted(z for z in controls if lo <= z <= hi), proof))
    proofs: dict[int, dict[str, object]] = {}
    for n, choices in matches.items():
        agreed = [choice for choice in choices if choice is not None]
        # Разрез того же корпуса без подтверждения — возможное противоречие.
        if not agreed or len(agreed) != len(choices):
            continue
        if all(band == agreed[0][0] for band, _ in agreed):
            proofs[n] = _merged([p for _, p in agreed], set())
    if sections is not None:
        for grid, rows in found.items():
            if all(levels == rows[0][0] for levels, _ in rows):
                # Сборка сверяет страницу разреза со страницей доказательства.
                used = {p["page"] for p in proofs.values() if p["grid"] == grid}
                sections[grid] = _merged([r for _, r in rows], used)
    return proofs


def _merged(rows: list[dict[str, object]], preferred: set[object]) -> dict[str, object]:
    """Одно из согласованных свидетельств; при нескольких — со страницами всех."""
    main = next((r for r in rows if r["page"] in preferred), rows[0])
    if len(rows) == 1:
        return main
    return {**main, "confirmed_pages": [r["page"] for r in rows]}


def axis_centers(
    page: pymupdf.Page, labels: set[str]
) -> dict[str, list[tuple[float, float, float]]]:
    """Все одноимённые векторные марки листа, включая узлы за границами вида."""
    from cad_monolith.axis_markers import circles, region_marks

    words = [w[:5] for w in page.get_text("words") if w[4] in labels]
    rect = page.rect * page.derotation_matrix
    marks = region_marks(words, circles(page.get_drawings()), tuple(rect))
    result = {}
    for label, rings in marks.items():
        # Нельзя доказывать единственность, если один из дублей потерял круг.
        if len(rings) != sum(w[4] == label for w in words):
            continue
        result[label] = sorted(
            (b.x, b.y, b.radius)
            if page.rotation == 0
            else (page.rect.width - b.y, b.x, b.radius)
            for b in rings
        )
    return result


def main() -> None:
    """Дополнение старой публикации. Входы уже сверены CAD-исполнителем."""
    import argparse
    import hashlib
    import json
    import sys
    from pathlib import Path

    parser = argparse.ArgumentParser()
    parser.add_argument("--axis-page", type=int)
    parser.add_argument("--zones", action="store_true")
    parser.add_argument("--site", type=Path)
    for arg in ("pdf", "masks", "generators", "out"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [
        str(Path(__file__).resolve().parent),
        str(args.generators / "cad_monolith"),
    ]
    import pymupdf
    from monolith_view_masks import _lines_of, section_grids

    bundle = json.loads(args.masks.read_bytes())
    document = bundle.get("document", bundle)
    expected = (
        bundle["pdf"] if "document" in bundle else document["source"]["pdf_sha256"]
    )
    with args.pdf.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("different_pdf")
    if args.site:
        from monolith_site import build

        with pymupdf.open(args.pdf) as pdf:
            probes = build(pdf, document["pages"], json.loads(args.site.read_bytes()))
        with args.out.open("x", encoding="utf-8") as sink:
            json.dump(
                probes, sink, allow_nan=False, separators=(",", ":"), ensure_ascii=False
            )
        return
    if args.axis_page is not None:
        from monolith_openings import inspect

        (record,) = (p for p in document["pages"] if p["page"] == args.axis_page)
        diag = record["diagnostics"]
        (slab,) = (
            e
            for e in record["elements"]
            if e.get("class", e.get("element_class")) == "slab"
        )
        (part,) = slab["polygons_pt"]
        (view,) = (
            r
            for r in diag["region_candidates"]
            if f"{args.axis_page}.{r['roi']}" == slab["details"]["view"]
        )
        names = {
            name
            for r in diag["region_candidates"]
            for name in r.get("line_confirmed_marks", [])
        }
        with pymupdf.open(args.pdf) as pdf:
            page = pdf[args.axis_page - 1]
            if (
                page.rotation not in (0, 90)
                or page.rotation != diag["rotation"]
                or [round(page.rect.width, 2), round(page.rect.height, 2)]
                != diag["page_size_pt"]
            ):
                raise ValueError("different_frame")
            if args.zones:
                from monolith_zones import scan

                report = scan(page, view["bounds_norm"], part)
            else:
                report = {
                    "centers": axis_centers(page, names),
                    "openings": inspect(page, view["bounds_norm"], part),
                }
        with args.out.open("x", encoding="utf-8") as sink:
            json.dump(report, sink, allow_nan=False)
        return
    plans = {p["page"] for p in document["pages"]}
    grids = section_grids(
        [
            r
            for p in document["pages"]
            for r in p["diagnostics"].get("region_candidates", [])
            if r.get("building_axes")
        ]
    )
    sections: dict[str, dict[str, object]] = {}
    with pymupdf.open(args.pdf) as pdf:
        check_sections(pdf, plans, {}, {}, _lines_of, grids, sections)
    with args.out.open("x", encoding="utf-8") as sink:
        json.dump(sections, sink, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
