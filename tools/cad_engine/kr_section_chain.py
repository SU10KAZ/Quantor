"""Кандидат по явно подписанным отметкам одного разреза, без привязки к сетке.

Высоты в мм растут снизу вверх, Y рамок растёт вниз. Сначала нужна ровно
одна пара неперекрывающихся по Y подписей в одном столбце. Центры по X
могут расходиться на 40% ширины меньшей подписи, максимум на 1% листа.
Каждую дополнительную высоту сверяем с обеими рамками и шагом пары.
Выбросы не задают масштаб. Разброс соседних шагов по Y на мм высоты
не должен превышать 4% шага пары. Так дальние совпадения не скрывают
перестановку соседних выносок или смену масштаба.

Только chain_candidate даёт ok. ambiguous_pair означает несколько пар
ещё до подсчёта опор, insufficient_support — меньше двух других высот,
inconsistent_chain — противоречие внутри отобранной цепочки.
"""

from itertools import pairwise
from typing import TypedDict

type Box = tuple[float, float, float, float]
type Mark = tuple[int, Box]
_SCALE_TOL = 0.04


class ChainEvidence(TypedDict, total=False):
    bottom_mm: int
    top_mm: int
    pairs: int
    bottom_box: list[float]
    top_box: list[float]
    support_count: int
    support_mm: list[int]
    support_boxes: list[list[float]]
    dy_per_mm: float
    scale_spread: float


class ChainResult(TypedDict):
    ok: bool
    code: str
    evidence: ChainEvidence


def _level(z: int) -> bool:
    return type(z) is int and abs(z) < 2**53


def _valid(box: Box) -> bool:
    return (
        isinstance(box, (tuple, list))
        and len(box) == 4
        and all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
        and box[0] < box[2]
        and box[1] < box[3]
    )


def _valid_row(row: list[Box]) -> bool:
    """Две рамки одной высоты должны быть независимыми по X в любом порядке."""
    if not isinstance(row, list) or not 1 <= len(row) <= 2 or not all(map(_valid, row)):
        return False
    return len(row) == 1 or row[0][2] < row[1][0] or row[1][2] < row[0][0]


def _aligned(a: Box, b: Box) -> bool:
    dx = abs((a[0] + a[2]) - (b[0] + b[2])) / 2
    return dx <= min(0.01, 0.4 * min(a[2] - a[0], b[2] - b[0]))


def _step(lower: Mark, upper: Mark) -> float:
    if lower[0] > upper[0]:
        lower, upper = upper, lower
    z, a = lower
    h, b = upper
    if b[3] > a[1] or not _aligned(a, b):
        return 0.0
    return ((a[1] + a[3]) - (b[1] + b[3])) / (2 * (h - z))


def chain(labels: dict[int, list[Box]], bottom: int, top: int) -> ChainResult:
    """Проверить пару без интерполяции. В отчёте остаются две ближайшие опоры."""
    proof: ChainEvidence = {}

    def result(code: str) -> ChainResult:
        return ChainResult(ok=code == "chain_candidate", code=code, evidence=proof)

    if not _level(bottom) or not _level(top) or bottom >= top:
        return result("invalid_levels")
    proof["bottom_mm"], proof["top_mm"] = bottom, top
    if (
        not isinstance(labels, dict)
        or len(labels) > 2048
        or not all(_level(z) and _valid_row(row) for z, row in labels.items())
    ):
        return result("invalid_labels")
    if bottom not in labels or top not in labels:
        return result("missing_pair")
    pairs = [
        (lo, hi)
        for lo in labels[bottom]
        for hi in labels[top]
        if _step((bottom, lo), (top, hi)) > 0
    ]
    proof["pairs"] = len(pairs)
    if len(pairs) != 1:
        return result("ambiguous_pair" if pairs else "misaligned_pair")

    lo, hi = pairs[0]
    low, high = (bottom, lo), (top, hi)
    scale = _step(low, high)
    proof["bottom_box"], proof["top_box"] = list(lo), list(hi)
    proof["dy_per_mm"] = scale
    supports: list[Mark] = []
    for z, row in sorted(labels.items()):
        if z in (bottom, top):
            continue
        for box in row:
            mark = (z, box)
            if all(
                abs(_step(mark, p) - scale) <= _SCALE_TOL * scale for p in (low, high)
            ):
                supports.append(mark)
    proof["support_count"] = len(supports)
    if len(supports) < 2:
        return result("insufficient_support")
    points = sorted([low, high, *supports])
    steps = [scale, *(_step(a, b) for a, b in pairwise(points))]
    spread = (max(steps) - min(steps)) / scale
    proof["scale_spread"] = spread
    if spread > _SCALE_TOL:
        return result("inconsistent_chain")
    nearest = sorted(supports, key=lambda m: min(abs(m[0] - z) for z in (bottom, top)))
    sample = sorted(nearest[:2])
    proof["support_mm"] = [z for z, _ in sample]
    proof["support_boxes"] = [list(b) for _, b in sample]
    return result("chain_candidate")
