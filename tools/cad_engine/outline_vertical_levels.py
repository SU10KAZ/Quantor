"""Local slab datums from plan passports. No ownership of XY, quantities or heights."""

import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations, pairwise
from typing import NamedTuple

_PLAN = re.compile(r"План несущих конструкций (\d{1,3})-го этажа С(\d+)")
_SCHEME = re.compile(
    r"Схема расположения несущих конструкций (-?\d{1,3})(?:(-| и )(\d{1,3}))? "
    r"этаж(?:а|ей) на отм\. (.+)"
)
_Z = re.compile(r"[+−-]\d{1,3}[.,]\d{3}")
_DEPTH = re.compile(r"(?:тщ\. плиты (\d{2,4}) мм|t=(\d{2,4}))")
_SECTION = re.compile(r"(?:(?:Сечение|Разрез) )?(\d+)-\1")


class Text(NamedTuple):
    value: str
    x: float
    y: float


class Box(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float

    def contains(self, t: Text) -> bool:
        return self.left < t.x < self.right and self.top < t.y < self.bottom


class Tag(NamedTuple):
    top: Text
    depth: Text
    floor: Text | None


class Level(NamedTuple):
    source: str
    page: int
    building: str | None
    floor: int
    top: int
    bottom: int
    section: str | None = None
    revision: str = ""

    @property
    def scope(self) -> tuple[str, str, str | None, str | None]:
        return self.source, self.revision, self.building, self.section


class Barrier(NamedTuple):
    source: str
    building: str | None
    z: int
    section: str | None = None
    revision: str = ""

    def applies(self, level: Level) -> bool:
        # A missing attribute is not evidence that a plan belongs elsewhere.
        return (
            self.source == level.source
            and not (self.revision and level.revision and self.revision != level.revision)
            and not (self.building and level.building and self.building != level.building)
            and not (self.section and level.section and self.section != level.section)
        )


@dataclass(frozen=True)
class Check:
    levels: tuple[Level, ...]
    tags: tuple[Tag, ...]
    sections: tuple[tuple[Text, Text, Text], ...]
    holds: tuple[str, ...]
    detail_holds: tuple[str, ...] = ()
    general_floors: tuple[int, ...] = ()


@dataclass(frozen=True)
class Plan:
    source: str
    page: int
    title: str
    stamp: str
    building: str | None
    axes: tuple[str, ...]
    bounds: Box
    lines: tuple[Text, ...]
    cells: tuple[Box, ...]
    # Exact title of this drawing number in the register, not its PDF page number.
    register: str | None = None
    section_rows: tuple[tuple[int, int], ...] = ()
    sheet: int | None = None
    section_sheet: int | None = None
    registered_section: int | None = None
    applies: tuple[int, int] | None = None
    section_building: str | None = None
    revision: str = ""


def building_labels(lines: tuple[Text, ...]) -> set[str]:
    """Explicit identifiers, not grid prefixes or abbreviated labels on a key plan."""
    return {
        match[1]
        for line in lines
        for match in re.finditer(r"\bкорпус(?:а)?\s*№?\s*(\d+[а-яa-z]?)\b", line.value, re.I)
    }


def technical_marks(title: str) -> set[int]:
    """Blocking evidence is independent of geometry, cells and recognition status."""
    if not re.search(r"\bтех(?:\.|прво|ническ)", title, re.I):
        return set()
    return {mm(z) for z in _Z.findall(title)}


def pointers(plan: Plan, name: str, sheet: int | None) -> list[tuple[Text, Text]]:
    """A pair of aligned printed callouts, not a traced leader or surface assignment."""
    b = plan.bounds
    margin = 180 if plan.sheet else 48
    area = Box(b.left - margin, b.top - margin, b.right + margin, b.bottom + margin)
    labels = [
        t
        for t in plan.lines
        if (area.contains(t) or not name.isdecimal())
        and t.value in {name, f"{name}({sheet})" if sheet is not None else name}
    ]
    if not name.isdecimal():
        return [
            (a, c)
            for a, c in combinations(labels, 2)
            if (
                abs(a.x - c.x) < 3
                and b.left < a.x < b.right
                and min(a.y, c.y) < (b.top + b.bottom) / 2 < max(a.y, c.y)
            )
            or (
                abs(a.y - c.y) < 3
                and b.top < a.y < b.bottom
                and min(a.x, c.x) < (b.left + b.right) / 2 < max(a.x, c.x)
            )
        ]
    maximum = 300
    return [
        (a, c)
        for a, c in combinations(labels, 2)
        if (abs(a.x - c.x) < 3 and 20 < abs(a.y - c.y) < maximum)
        or (abs(a.y - c.y) < 3 and 20 < abs(a.x - c.x) < maximum)
    ]


def section_applies(plan: Plan) -> bool:
    if (
        not plan.sheet
        or not plan.section_sheet
        or plan.registered_section != plan.section_sheet
        or not plan.applies
        or not plan.applies[0] <= plan.sheet <= plan.applies[1]
    ):
        return False
    refs = [
        int(m[1])
        for t in plan.lines
        if (m := re.search(r"Разрезы? А-А, Б-Б см\. лист (\d+)", t.value))
    ]
    if any(n != plan.section_sheet for n in refs):
        return False
    for name in ("А", "Б"):
        pairs = pointers(plan, name, plan.section_sheet)
        if len(pairs) != 1 or (refs and not any("(" in t.value for t in pairs[0])):
            return False
    return True


def mm(value: str) -> int:
    if not _Z.fullmatch(value):
        raise ValueError("invalid_datum")
    return int(value.translate(str.maketrans("−", "-", ".,")))


def _depth(t: Text) -> int:
    m = _DEPTH.fullmatch(t.value)
    if not m:
        raise ValueError("invalid_depth")
    return int(m[1] or m[2])


def tags(plan: Plan) -> tuple[list[Tag], list[str]]:
    """Follow framed cells upwards from thickness; do not sort elevations by value."""
    rows: list[Tag] = []
    holds: list[str] = []
    lines = [t for t in plan.lines if plan.bounds.contains(t)]
    for depth in lines:
        if not _DEPTH.fullmatch(depth.value):
            continue
        boxes = [b for b in plan.cells if b.contains(depth)]
        if len(boxes) != 1:
            holds.append("unframed_depth")
            continue
        box = boxes[0]
        found = False
        while True:
            marks = [t for t in lines if box.contains(t) and _Z.fullmatch(t.value)]
            if len(marks) > 1:
                holds.append("shared_cell")
                break
            if marks:
                mark = marks[0]
                floors = [
                    t
                    for t in lines
                    if re.fullmatch(r"\d+ эт\.", t.value)
                    and 0 < box.left - t.x < 23
                    and box.top < t.y < box.bottom
                ]
                if len(floors) > 1 or mark.y >= depth.y:
                    holds.append("ambiguous_row")
                    break
                rows.append(Tag(mark, depth, floors[0] if floors else None))
                found = True
            above = [
                b
                for b in plan.cells
                if b.top < box.top
                and abs(b.bottom - box.top) < 0.3
                and abs(b.left - box.left) < 0.3
                and abs(b.right - box.right) < 0.3
            ]
            if len(above) > 1:
                holds.append("ambiguous_stack")
            if len(above) != 1:
                break
            box = above[0]
        if not found:
            holds.append("orphan_depth")
    return rows, holds


def _sections(plan: Plan, top: int, bottom: int) -> list[tuple[Text, Text, Text]]:
    outside = [t for t in plan.lines if not plan.bounds.contains(t)]
    titles = [t for t in outside if _SECTION.fullmatch(t.value)]
    marks = [t for t in outside if _Z.fullmatch(t.value)]
    result = []
    for a in marks:
        if mm(a.value) != top:
            continue
        matches = [b for b in marks if abs(a.x - b.x) < 6 and 15 < b.y - a.y < 65]
        captions = [t for t in titles if abs(a.x - t.x) < 110 and 25 < a.y - t.y < 150]
        if len(matches) == 1 and mm(matches[0].value) == bottom and len(captions) == 1:
            caption = captions[0]
            if " " not in caption.value and _PLAN.fullmatch(plan.title):
                continue
            name = caption.value.split()[-1].split("-")[0]
            if len(pointers(plan, name, plan.sheet)) != 1:
                continue
            result.append((caption, a, matches[0]))
    return result


def check(plan: Plan) -> Check:
    rows, holds = tags(plan)
    sections: list[tuple[Text, Text, Text]] = []
    levels: list[Level] = []
    if plan.title != plan.stamp:
        holds.append("stamp")
    direct = _PLAN.fullmatch(plan.title)
    scheme = _SCHEME.fullmatch(plan.title)
    section = direct[2] if direct else None
    if section and any(
        m[1] != section
        for t in plan.lines
        if t.value.startswith("План несущих конструкций")
        for m in re.finditer(r"\b[CС](\d+)\b", t.value)
    ):
        holds.append("section_scope")
    labels = building_labels((*plan.lines, Text(plan.title, 0, 0), Text(plan.stamp, 0, 0)))
    declared = labels | {b for b in (plan.building, plan.section_building) if b}
    if len(declared) > 1:
        holds.append("building_conflict")
    # Require the explicit plan stamp and a separate matching section sheet.
    building = (
        plan.building
        if (
            plan.building
            and labels == {plan.building}
            and plan.section_building == plan.building
            and section_applies(plan)
        )
        else None
    )
    if declared and not building:
        holds.append("building_unverified")
    prefix = section + "." if section else (building or "") + "/"
    suffixes = {a.removeprefix(prefix) for a in plan.axes}
    if (
        not (section or building)
        or not all(a.startswith(prefix) for a in plan.axes)
        or sum(s.isdigit() for s in suffixes) < 3
        or sum(s.isalpha() for s in suffixes) < 3
    ):
        holds.append("grid_scope")
    if scheme and plan.register != plan.title:
        holds.append("register")
    general = bool(scheme and building and section_applies(plan))
    if scheme and not general:
        holds.append("section_scope")
    details = []
    general_floors = []
    for t in plan.lines:
        m = _SECTION.fullmatch(t.value)
        if not m or plan.bounds.contains(t):
            continue
        count = len(pointers(plan, m[1], plan.sheet))
        if not count and scheme:
            holds.append("detail_pointers")
        if count > 1:
            details.append(f"ambiguous_pointers:{m[1]}:{count}")
    if direct:
        floors = [int(direct[1])]
        stated = []
    elif scheme:
        start = int(scheme[1])
        end = int(scheme[3] or start)
        floors = list(range(start, end + 1))
        stated = [mm(v) for v in _Z.findall(scheme[4])]
        if not re.fullmatch(
            r"[+−-]\d{1,3}[.,]\d{3}(?:(?:, \.\.\. | и )[+−-]\d{1,3}[.,]\d{3})?", scheme[4]
        ):
            holds.append("title_qualifier")
        if len(floors) > 1 and len(stated) != 2:
            holds.append("table_range")
        if not floors or not stated or (len(floors) == 1 and len(stated) != 1):
            holds.append("multiple_or_missing_levels")
        if scheme[2] == " и " and end != start + 1:
            holds.append("non_contiguous")
    else:
        return Check((), tuple(rows), (), ("unsupported_title", *holds))
    for f in floors:
        local = [
            r
            for r in rows
            if (r.floor.value == f"{f} эт." if r.floor else len(floors) == 1)
            and (not stated or len(floors) > 1 or mm(r.top.value) in stated)
        ]
        values = {(mm(r.top.value), _depth(r.depth)) for r in local}
        if len(values) != 1:
            holds.append("zoned_or_missing_tag")
            continue
        top, depth = values.pop()
        if depth <= 0:
            holds.append("invalid_depth")
        if (
            scheme
            and len(floors) > 1
            and stated
            and ((f == floors[0] and top != stated[0]) or (f == floors[-1] and top != stated[-1]))
        ):
            holds.append("table_conflict")
        pair = _sections(plan, top, top - depth)
        sections.extend(pair)
        row_marks = {z for floor, z in plan.section_rows if floor == f}
        if row_marks and row_marks != {top}:
            holds.append("section_conflict")
        if general and row_marks == {top}:
            general_floors.append(f)
        if (direct and not pair) or (scheme and not row_marks):
            holds.append("section_missing")
        levels.append(
            Level(plan.source, plan.page, building, f, top, top - depth, section, plan.revision)
        )
    if len(floors) > 1 and (len(rows) != len(floors) or any(not r.floor for r in rows)):
        holds.append("table_scope")
    if any(b.top <= a.top for a, b in pairwise(levels)):
        holds.append("table_order")
    return Check(
        () if holds else tuple(levels),
        tuple(rows),
        tuple(sections),
        tuple(sorted(set(holds))),
        tuple(sorted(set(details))),
        tuple(general_floors),
    )


def neighbors(
    levels: list[Level], barriers: set[Barrier] | set[tuple[str, str, int]]
) -> list[tuple[Level, Level]]:
    """Only explicit adjacent floors. A technical or unnumbered plan may interrupt the run."""
    counts = Counter((v.scope, v.floor) for v in levels)
    stops = [v if isinstance(v, Barrier) else Barrier(*v) for v in barriers]
    result = []
    for a in levels:
        for b in levels:
            if (
                not a.source
                or not (a.building or a.section)
                or a.scope != b.scope
                or a.floor + 1 != b.floor
            ):
                continue
            if counts[a.scope, a.floor] != 1 or counts[b.scope, b.floor] != 1:
                continue
            if not 1500 <= b.bottom - a.top <= 6000:
                continue
            if any(stop.applies(a) and a.top < stop.z < b.top for stop in stops):
                continue
            result.append((a, b))
    return sorted(
        result,
        key=lambda edge: (
            edge[0].source,
            edge[0].revision,
            edge[0].building or "",
            edge[0].section or "",
            edge[0].floor,
        ),
    )
