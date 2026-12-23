"""Counterfactual diagnostics on frozen 22 strokes. Never replace the original vetoes."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import NamedTuple

from outline_level_pointers import Box, Mark, Point, Scope, Segment, Trace, trace


class Ink(NamedTuple):
    line: Segment
    paint: str
    dash: str
    opacity: float


@dataclass
class Budget:
    remaining: int = 300_000_000

    def charge(self, comparisons: int) -> None:
        if comparisons > self.remaining:
            raise ValueError("search:budget")
        self.remaining -= comparisons


class Issue(NamedTuple):
    reason: str
    address: str
    point: Point | None = None


@dataclass(frozen=True)
class Trial:
    raw: Trace
    aliases: tuple[tuple[str, ...], ...]
    branches: tuple[Issue, ...]
    contacts: tuple[Issue, ...]

    @property
    def pointer(self) -> bool:
        return not self.raw.pointer_hold and not self.branches

    @property
    def supported(self) -> bool:
        return self.pointer and not self.raw.face_hold and not self.contacts


def _canonical(
    ink: tuple[Ink, ...], group: bool
) -> tuple[tuple[Segment, ...], dict[str, tuple[str, ...]]]:
    # Missing style information cannot establish equivalence. Never merge fill owners.
    seen: dict[Ink, list[str]] = defaultdict(list)
    if len({s.line.address for s in ink}) != len(ink):
        raise ValueError("input:duplicate_address")
    for item in ink:
        s = item.line
        if not s.address or not all(map(isfinite, (*s.a, *s.b, s.width, item.opacity))):
            raise ValueError("input:invalid_segment")
        a, b = sorted((s.a, s.b))
        shared = group and not s.fill and item.paint and item.dash and item.opacity > 0
        key = item._replace(line=Segment("" if shared else s.address, a, b, s.width, s.fill))
        seen[key].append(s.address)
    lines = []
    aliases = {}
    for item, ids in seen.items():
        names = tuple(sorted(ids))
        aliases[names[0]] = names
        lines.append(item.line._replace(address=names[0]))
    return tuple(sorted(lines)), aliases


def _touch(p: Point, line: Segment) -> bool:
    x, y = p
    (a, b), (c, d) = line.a, line.b
    return a <= x <= c and min(b, d) <= y <= max(b, d) and (x - a) * (d - b) == (y - b) * (c - a)


def _inspect(
    result: Trace, marks: tuple[Mark, ...], lines: tuple[Segment, ...], budget: Budget
) -> tuple[tuple[Issue, ...], tuple[Issue, ...]]:
    ids = set(result.path)
    path = [s for s in lines if s.address in ids]
    stems = [s for s in path if s.a[0] == s.b[0]]
    if len(stems) != 1:
        return (), ()
    stem = stems[0]
    horizontals = [s for s in path if s.horizontal]
    shelves = [s for s in horizontals if stem.a in (s.a, s.b) or stem.b in (s.a, s.b)]
    # For completed paths, the end touching the wings distinguishes shelf from extension.
    wings = [s for s in path if s != stem and not s.horizontal]
    if len(wings) != 2:
        return (), ()
    tips = [p for p in (stem.a, stem.b) if all(p in (s.a, s.b) for s in wings)]
    if len(tips) != 1:
        return (), ()
    tip = tips[0]
    shelves = [s for s in shelves if s.a[1] != tip[1]]
    if len(shelves) != 1:
        return (), ()
    shelf = shelves[0]
    faults: set[Issue] = set()
    contacts: set[Issue] = set()
    for m in marks:
        if m == result.label:
            continue
        x, y, r, b = m.box
        if max(x, shelf.a[0]) < min(r, shelf.b[0]) and y - (b - y) <= shelf.a[1] <= b + (b - y):
            faults.add(Issue("shelf:partial_competitor", m.address))
    for i in (0, 1):
        u, v = [abs((s.b if s.a == tip else s.a)[i] - tip[i]) for s in wings]
        if abs(u - v) > 0.15 * min(u, v):
            faults.add(Issue("tip:asymmetric", stem.address))
    run = [s for s in horizontals if s != shelf]
    if not run:
        return tuple(sorted(faults)), ()
    lo = min(s.a[0] for s in run)
    hi = max(s.b[0] for s in run)
    by_id = {s.address: s for s in lines}
    # Even rejected contours are not free branches. Keep these contacts as
    # unresolved, never promote a clipped or ambiguous target.
    budget.charge(len(lines) * (256 + 8 * len(result.faces)) + 64 * len(marks))
    outlines = {f.outline for f in result.faces}
    zones = []
    for face in result.faces:
        edge, contour = by_id[face.edge], by_id[face.outline]
        zones.append((max(lo, edge.a[0], contour.a[0]), min(hi, edge.b[0], contour.b[0])))
    for s in lines:
        if s.fill or s.address in ids or s.address in outlines or s.a == s.b:
            continue
        if s.horizontal and s.a[1] == tip[1] and max(lo, s.a[0]) < min(hi, s.b[0]):
            faults.add(Issue("line:other_stroke", s.address))
            continue
        for p in (s.a, s.b):
            if p == tip:
                faults.add(Issue("tip:extra", s.address, p))
            elif p[1] == tip[1] and lo <= p[0] <= hi:
                if any(a <= p[0] <= b for a, b in zones):
                    kind = "vertical" if s.a[0] == s.b[0] else "diagonal"
                    if s.horizontal:
                        kind = "horizontal"
                    stage = "unresolved" if result.face_hold else "contact"
                    contacts.add(Issue(f"{stage}:{kind}", s.address, p))
                else:
                    faults.add(Issue("line:free_branch", s.address, p))
            elif any(_touch(p, w) for w in wings):
                faults.add(Issue("wing:branch", s.address, p))
    return tuple(sorted(faults)), tuple(sorted(contacts))


def investigate(
    scope: Scope,
    region: Box,
    label: Mark,
    marks: tuple[Mark, ...],
    ink: tuple[Ink, ...],
    *,
    group: bool,
    strict: bool,
    budget: Budget,
) -> Trial:
    n, m = len(ink), len(marks)
    if n > 20000 or m > 4096:
        raise ValueError("input:budget")
    # Reserve before sorting or calling 22. Its extension scan is quadratic in <=128
    # row strokes; <=200000 contour/edge comparisons each scan <=128 strokes.
    budget.charge(1024 * (n + m + 1) + 32 * min(128, n) ** 2 + 1280 * min(n * n, 200000))
    if strict and any(
        not all(map(isfinite, b)) or b[0] >= b[2] or b[1] >= b[3]
        for b in (region, label.box, *(mark.box for mark in marks))
    ):
        raise ValueError("label:invalid_box")
    if strict and len({mark.address for mark in marks}) != m:
        raise ValueError("label:duplicate_address")
    lines, aliases = _canonical(ink, group)
    raw = trace(scope, region, label, marks, lines)
    if "budget" in raw.pointer_hold:
        raise ValueError(raw.pointer_hold)
    branches, contacts = _inspect(raw, marks, lines, budget) if strict else ((), ())
    used = {*raw.path, *(f.outline for f in raw.faces)}
    grouped = tuple(sorted(aliases[k] for k in used if len(aliases[k]) > 1))
    return Trial(raw, grouped, branches, contacts)


class Claim(NamedTuple):
    window: str
    level: str
    side: str
    trial: Trial


def conflicts(claims: tuple[Claim, ...], budget: Budget) -> dict[Claim, tuple[str, ...]]:
    """Compare claims across all views on a PDF page, including failed partial paths."""
    budget.charge(128 * len(claims))
    owners: dict[tuple[str, int, str, str], set[tuple[str, ...]]] = defaultdict(set)
    resources: list[list[tuple[str, int, str, str]]] = []
    for claim in claims:
        t = claim.trial
        raw = t.raw
        pdf, page, view, area = raw.scope
        if not all((*raw.scope, claim.window, claim.level, claim.side)):
            raise ValueError("owner:unknown")
        owner = view, area, claim.window, claim.level
        budget.charge(128 * (1 + len(raw.path) + len(raw.faces) + sum(map(len, t.aliases))))
        keys = []
        strokes = {*raw.path, *(a for group in t.aliases for a in group)}
        strokes.update(f.outline for f in raw.faces)
        for kind, names in (
            ("label", (raw.label.address,)),
            ("path", strokes),
            ("body", {f.body for f in raw.faces}),
        ):
            for name in names:
                key = pdf, page, kind, name
                owners[key].add(owner if kind == "body" else (*owner, claim.side))
                keys.append(key)
        resources.append(keys)
    return {
        claim: tuple(sorted(f"{key[2]}:{key[3]}" for key in keys if len(owners[key]) > 1))
        for claim, keys in zip(claims, resources, strict=True)
    }
