"""Additional vetoes on 22b hypotheses. No inference of visibility or ownership."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from outline_level_branches import Budget, Ink, Trial, _canonical, investigate
from outline_level_pointers import Box, Face, Mark, Point, Scope, Segment


@dataclass(frozen=True, order=True)
class Hit:
    aliases: tuple[str, ...]
    target: str
    role: str
    kind: str
    point: Point | None = None
    endpoint: bool = False
    at_tip: bool = False
    zones: tuple[Face, ...] = ()
    owner: str = "unknown"

    @property
    def possible_branch(self) -> bool:
        return self.kind == "touch"


@dataclass(frozen=True)
class Diagnosis:
    control: Trial
    hits: tuple[Hit, ...]

    @property
    def pointer(self) -> bool:
        return self.control.pointer and not any(
            h.kind == "overlap" or (h.possible_branch and (h.at_tip or not h.zones))
            for h in self.hits
        )

    @property
    def supported(self) -> bool:
        return self.pointer and self.control.supported and not any(
            h.possible_branch for h in self.hits
        )

    def endpoints(self, *, include_tip: bool = True) -> set[tuple[tuple[str, ...], Point]]:
        # A single endpoint may touch several sign parts and several candidate faces.
        return {
            (h.aliases, h.point)
            for h in self.hits
            if h.endpoint and h.point is not None and h.zones and (include_tip or not h.at_tip)
        }


def _side(s: Segment, p: Point) -> int:
    # Exact on the archived binary coordinates, including near-collinear wings.
    x, y = map(Fraction, s.a)
    u, v = map(Fraction, s.b)
    a, b = map(Fraction, p)
    d = (u - x) * (b - y) - (v - y) * (a - x)
    return (d > 0) - (d < 0)


def _relation(s: Segment, t: Segment) -> tuple[str, Point | None] | None:
    # Canonical, non-degenerate segments: lexicographic interval works also vertically.
    if max(s.a[0], t.a[0]) > min(s.b[0], t.b[0]) or max(
        min(s.a[1], s.b[1]), min(t.a[1], t.b[1])
    ) > min(max(s.a[1], s.b[1]), max(t.a[1], t.b[1])):
        return None
    a, b = _side(t, s.a), _side(t, s.b)
    if a == b == 0:
        lo, hi = max(s.a, t.a), min(s.b, t.b)
        return ("overlap", None) if lo < hi else ("touch", lo)
    c, d = _side(s, t.a), _side(s, t.b)
    if a * b > 0 or c * d > 0:
        return None
    for sign, p in ((a, s.a), (b, s.b), (c, t.a), (d, t.b)):
        if not sign:
            return "touch", p
    return "cross", None


def _tip(path: list[Segment]) -> Point | None:
    stems = [s for s in path if s.a[0] == s.b[0]]
    wings = [s for s in path if not s.horizontal and s.a[0] != s.b[0]]
    if len(stems) != 1 or len(wings) < 2:
        return None
    return next(
        (p for p in (stems[0].a, stems[0].b) if all(p in (w.a, w.b) for w in wings)), None
    )


def _role(s: Segment, tip: Point | None) -> str:
    if s.a[0] == s.b[0]:
        return "stem"
    if not s.horizontal:
        return "wing"
    if tip is None or s.a[1] != tip[1]:
        return "shelf"
    return "bar" if s.a[0] < tip[0] < s.b[0] else "extension"


def diagnose(
    scope: Scope,
    region: Box,
    label: Mark,
    marks: tuple[Mark, ...],
    ink: tuple[Ink, ...],
    *,
    budget: Budget,
) -> Diagnosis:
    control = investigate(scope, region, label, marks, ink, group=True, strict=True, budget=budget)
    raw = control.raw
    if not raw.path:
        return Diagnosis(control, ())
    # Include partial paths. Reserve for regrouping, pair tests, zone scans and ordering.
    n, k, f = len(ink), len(raw.path), len(raw.faces)
    budget.charge(128 * n + n * k * (128 + 16 * f))
    lines, aliases = _canonical(ink, True)
    by_id = {s.address: s for s in lines}
    path = [by_id[key] for key in raw.path]
    tip = _tip(path)
    targets = [(s, _role(s, tip)) for s in path]
    run = [s for s, role in targets if role in ("bar", "extension")]
    zones = []
    if run:
        lo, hi = min(s.a[0] for s in run), max(s.b[0] for s in run)
        for face in raw.faces:
            edge, outline = by_id[face.edge], by_id[face.outline]
            zones.append(
                (max(lo, edge.a[0], outline.a[0]), min(hi, edge.b[0], outline.b[0]), face)
            )
    used = {*raw.path, *(face.outline for face in raw.faces)}
    hits: list[Hit] = []
    # Early vetoes can put several candidates for the same part in raw.path.
    # The designed overlap of bar and extension is not a competing stroke.
    for (a, role), (b, other) in combinations(targets, 2):
        if role == other and _relation(a, b) == ("overlap", None):
            hits.append(Hit(aliases[b.address], a.address, role, "overlap"))
    for s in lines:
        if s.fill or s.address in used or s.a == s.b:
            continue
        for target, role in targets:
            relation = _relation(s, target)
            if relation is None:
                continue
            events = [relation]
            if relation[0] == "overlap":
                # Count a stroke once, but retain both ends if they land on the sign.
                events.extend(("overlap_end", q) for q in (s.a, s.b) if target.a <= q <= target.b)
            for event, point in events:
                faces: tuple[Face, ...] = ()
                if point is not None and tip is not None and point[1] == tip[1]:
                    faces = tuple(face for a, b, face in zones if a <= point[0] <= b)
                hits.append(
                    Hit(
                        aliases[s.address],
                        target.address,
                        role,
                        event,
                        point,
                        point in (s.a, s.b),
                        point is not None and point == tip,
                        faces,
                    )
                )
    return Diagnosis(control, tuple(sorted(hits)))
