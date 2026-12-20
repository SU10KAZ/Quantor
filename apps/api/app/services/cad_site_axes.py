"""Контроль связей пробной площадки. Не меняет опору и не достраивает привязки."""

from itertools import combinations, pairwise
from statistics import median

from pydantic import BaseModel, Field

from app.services import cad_mask_site as site


class Direction(BaseModel):
    marks: list[str]
    ordered: bool
    spans_mm: list[tuple[float, float]]
    shift_mm: float
    residuals_mm: dict[str, float]
    # Крайняя марка не участвует в оценке контрольного сдвига.
    control_mm: float | None


class Edge(BaseModel):
    source: str
    target: str
    directions: dict[str, Direction]
    issues: list[str] = Field(default_factory=list)
    via_reference_mm: tuple[float, float] | None = None
    closure_mm: tuple[float, float] | None = None


class Network(BaseModel):
    reference: str
    purpose: str = "Сдвиг масок КР и невязка цикла по координатам, не допуск АР"
    tolerance_mm: float = site._MAX_RESIDUAL_MM
    isolated: list[str]
    edges: list[Edge] = Field(default_factory=list)
    # Вид вне сцены → промежуточный вид → сдвиг к опоре. Только для перепроверки.
    alternatives_mm: dict[str, dict[str, tuple[float, float]]] = Field(default_factory=dict)
    conflicting_alternatives: list[str] = Field(default_factory=list)

    def complete(self, view_count: int) -> bool:
        """Для одинакового состава осей нужны все пары, включая пары без опоры."""
        return len(self.edges) == view_count * (view_count - 1) // 2 and all(
            not edge.issues for edge in self.edges
        )

    def allows(self, a: str, b: str) -> bool:
        if a == b:
            return a not in self.isolated
        return any(not edge.issues and {edge.source, edge.target} == {a, b} for edge in self.edges)


def _direction(
    src: dict[tuple[str, str], float], dst: dict[tuple[str, str], float]
) -> Direction | None:
    keys = sorted(src.keys() & dst.keys(), key=lambda k: (src[k], k))
    if not keys:
        return None
    spans = [(src[b] - src[a], dst[b] - dst[a]) for a, b in pairwise(keys)]
    delta = [dst[k] - src[k] for k in keys]
    shift = median(delta)
    return Direction(
        marks=[k[1] for k in keys],
        ordered=all(a > 0 and b > 0 for a, b in spans),
        spans_mm=spans,
        shift_mm=shift,
        residuals_mm={k[1]: dst[k] - src[k] - shift for k in keys},
        control_mm=delta[-1] - median(delta[:-1]) if len(keys) >= 4 else None,
    )


def _axis_pair(a: str, b: str, left: site._Axes, right: site._Axes, tolerance: float) -> Edge:
    edge = Edge(source=a, target=b, directions={})
    for name, src, dst in zip("xy", left, right, strict=True):
        d = _direction(src, dst)
        if d:
            edge.directions[name] = d
        if not d or len(d.marks) < 3:
            edge.issues.append(f"{name}: мало общих осей")
            continue
        if not d.ordered:
            edge.issues.append(f"{name}: порядок марок")
        if max(map(abs, d.residuals_mm.values())) > tolerance:
            edge.issues.append(f"{name}: несовместимые пролёты")
        if d.control_mm is not None and abs(d.control_mm) > tolerance:
            edge.issues.append(f"{name}: контрольная ось")
    return edge


def candidate_anchor(grid: str, local: site._Axes, ref: site._Axes) -> bool:
    """Только отбор для общей проверки. Спорный пролёт должен заблокировать всю группу."""
    return (
        all({k[0] for k in group} == {grid} for group in (*local, *ref))
        and not _axis_pair("local", "ref", local, ref, site._MAX_RESIDUAL_MM).issues
    )


def audit(
    grid: str,
    axes: dict[str, site._Axes],
    offsets: dict[str, tuple[float, float]],
) -> Network:
    ref = next(iter(offsets))
    result = Network(reference=ref, isolated=sorted(axes.keys() - offsets.keys()))
    for (a, left), (b, right) in combinations(axes.items(), 2):
        if any({k[0] for k in group} != {grid} for group in (*left, *right)):
            continue
        edge = _axis_pair(a, b, left, right, result.tolerance_mm)
        result.edges.append(edge)
        # Противоположные отклонения двух осей складываются в одном пролёте.
        for name, d in edge.directions.items():
            if not all(abs(u - v) <= result.tolerance_mm for u, v in d.spans_mm):
                edge.issues.append(f"{name}: разность шагов осей превышает допуск")
        # Фундаментальные циклы звезды: прямое A→B против A→опора→B.
        if ref in (a, b) or a not in offsets or b not in offsets:
            continue
        x, y = offsets[a]
        u, v = offsets[b]
        edge.via_reference_mm = (x - u, y - v)
        if len(edge.directions) == 2 and all(
            d.ordered and len(d.marks) >= 3 for d in edge.directions.values()
        ):
            edge.closure_mm = (
                edge.directions["x"].shift_mm - (x - u),
                edge.directions["y"].shift_mm - (y - v),
            )
            if max(map(abs, edge.closure_mm)) > result.tolerance_mm:
                edge.issues.append("Не замкнут цикл через опору")
    # Сравниваем двухшаговые пути только через прямые, проверенные связи
    # с опорой. Через другую гипотезу переносить положение нельзя.
    anchors = {
        e.target if e.source == ref else e.source
        for e in result.edges
        if ref in (e.source, e.target) and not e.issues
    } & offsets.keys()
    for edge in result.edges:
        if edge.issues:
            continue
        a, b = edge.source, edge.target
        if a not in offsets and b in anchors:
            key, via, sign = a, b, 1
        elif b not in offsets and a in anchors:
            key, via, sign = b, a, -1
        else:
            continue
        x, y = offsets[via]
        result.alternatives_mm.setdefault(key, {})[via] = (
            x + sign * edge.directions["x"].shift_mm,
            y + sign * edge.directions["y"].shift_mm,
        )
    for key, paths in sorted(result.alternatives_mm.items()):
        if any(max(v) - min(v) > result.tolerance_mm for v in zip(*paths.values(), strict=True)):
            result.conflicting_alternatives.append(key)
    return result
