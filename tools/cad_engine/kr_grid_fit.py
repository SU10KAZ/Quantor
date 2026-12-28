"""Предложение инженеру по совмещению декартовых сеток КР в миллиметрах.

target = R(angle) · source + shift, угол в градусах против часовой стрелки.
Проверяются четыре собственных поворота. Марки сравниваются посимвольно.
common содержит числа общих марок по X и Y цели, evidence — сами марки
и худшую невязку каждого поворота с подходящими направлениями осей.
На отказе параметры посадки пусты. grid_candidate требует проверки инженером.
"""

from typing import NamedTuple, TypedDict

type Grid = dict[str, dict[str, float]]
_LIMIT_MM = 10.0
# Для каждой координаты цели заданы исходная ось и знак после поворота.
_ROTATIONS = (
    (0, ("x", 1), ("y", 1)),
    (90, ("y", -1), ("x", 1)),
    (180, ("x", -1), ("y", -1)),
    (270, ("y", 1), ("x", -1)),
)


class Trial(TypedDict):
    angle: int
    worst_mark: str
    residual_mm: float


class GridEvidence(TypedDict):
    x: list[str]
    y: list[str]
    trials: list[Trial]


class GridResult(TypedDict):
    ok: bool
    code: str
    angle: int | None
    shift: list[float] | None
    residual_mm: float | None
    common: list[int]
    evidence: GridEvidence


def _valid(grid: Grid) -> bool:
    return (
        isinstance(grid, dict)
        and grid.keys() == {"x", "y"}
        and all(
            isinstance(row, dict)
            and all(
                type(name) is str
                and name.strip()
                and type(value) in (int, float)
                and abs(value) < 2**52
                for name, value in row.items()
            )
            for row in grid.values()
        )
    )


class _Axis(NamedTuple):
    shift: float
    residual: float
    worst: str
    ordered: bool


def _axis(
    source: dict[str, float], target: dict[str, float], marks: list[str], sign: int
) -> _Axis:
    """Середина крайних переносов минимизирует максимальную невязку оси."""
    offsets = {m: target[m] - sign * source[m] for m in marks}
    shift = (min(offsets.values()) + max(offsets.values())) / 2
    worst = max(marks, key=lambda m: abs(offsets[m] - shift))
    order = sorted(marks, key=target.__getitem__)
    ordered = order == sorted(marks, key=source.__getitem__, reverse=sign < 0)
    return _Axis(shift, abs(offsets[worst] - shift), worst, ordered)


def fit(source: Grid, target: Grid) -> GridResult:
    """Требуются минимум три общие марки в каждом направлении и остаток ≤10 мм."""
    proof = GridEvidence(x=[], y=[], trials=[])

    def refuse(code: str) -> GridResult:
        return GridResult(
            ok=False,
            code=code,
            angle=None,
            shift=None,
            residual_mm=None,
            common=[len(proof["x"]), len(proof["y"])],
            evidence=proof,
        )

    if not _valid(source) or not _valid(target):
        return refuse("invalid_grid")
    names = source["x"].keys() | source["y"].keys()
    xs = names & target["x"].keys()
    ys = names & target["y"].keys()
    proof["x"], proof["y"] = sorted(xs), sorted(ys)
    for grid in (source, target):
        if grid["x"].keys() & grid["y"].keys():
            return refuse("ambiguous_mark")
        if any(len(set(row.values())) < len(row) for row in grid.values()):
            return refuse("degenerate_grid")
    if min(len(xs), len(ys)) < 3:
        return refuse("insufficient_common")

    fits: list[tuple[int, _Axis, _Axis]] = []
    for angle, (sx, sign_x), (sy, sign_y) in _ROTATIONS:
        # Даже одна общая марка поперечного направления исключает этот поворот.
        if xs - source[sx].keys() or ys - source[sy].keys():
            continue
        x = _axis(source[sx], target["x"], proof["x"], sign_x)
        y = _axis(source[sy], target["y"], proof["y"], sign_y)
        worst = max(x, y, key=lambda a: a.residual)
        proof["trials"].append(
            Trial(angle=angle, worst_mark=worst.worst, residual_mm=worst.residual)
        )
        if worst.residual <= _LIMIT_MM:
            fits.append((angle, x, y))
    if not proof["trials"]:
        return refuse("axis_conflict")
    if not fits:
        return refuse("residual_exceeded")
    if len(fits) > 1:
        return refuse("ambiguous_rotation")
    angle, x, y = fits[0]
    if not x.ordered or not y.ordered:
        return refuse("order_conflict")
    return GridResult(
        ok=True,
        code="grid_candidate",
        angle=angle,
        shift=[x.shift, y.shift],
        residual_mm=max(x.residual, y.residual),
        common=[len(xs), len(ys)],
        evidence=proof,
    )
