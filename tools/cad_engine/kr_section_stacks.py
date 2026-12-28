"""Все колонки отметок разреза, подтверждающие заданную пару высот.

Высоты в мм растут снизу вверх, рамки в pt PDF, Y растёт вниз. В отличие от
kr_section_chain подписи могут повторяться сколько угодно раз: проверяется
каждое сочетание нижней и верхней подписи, поэтому колонка между двумя
другими не теряется.

Допуски те же: центры по X расходятся не больше чем на 40% ширины меньшей
подписи, разброс соседних шагов — не больше 4% шага пары. Пропущенные
отметки не достраиваются, посторонние подписи в колонке не мешают.
Подпись, напечатанная дважды почти на том же месте, считается одной.

Цепочка с двумя подписями одной высоты или с разным шагом противоречива и
в matches не входит. Если она делит подпись с единственной верной цепочкой,
выбор между ними не доказан, и ok остаётся False.
"""

from itertools import pairwise
from typing import TypedDict

type Box = tuple[float, float, float, float]
type Mark = tuple[int, Box]
_SCALE_TOL = 0.04
_X_TOL = 0.4
_MIN_LEVELS = 4
_MAX_BOXES = 4096
_MAX_PT = 1e6


class StackMatch(TypedDict):
    scale: float
    levels: list[int]
    boxes: list[list[float]]


class StacksResult(TypedDict):
    ok: bool
    code: str
    accepted: bool
    matches: list[StackMatch]


def _level(z: object) -> bool:
    return type(z) is int and abs(z) < 2**53


def _box(raw: object) -> Box:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError("Рамка подписи — четыре числа")
    if not all(type(v) in (int, float) and abs(v) <= _MAX_PT for v in raw):
        raise ValueError("Координаты рамки должны быть конечными числами")
    x0, y0, x1, y1 = map(float, raw)
    if x0 >= x1 or y0 >= y1:
        raise ValueError("Рамка подписи вырождена")
    return x0, y0, x1, y1


def _offset(a: Box, b: Box) -> tuple[float, float]:
    """Смещение центра b от центра a по X и вверх по листу."""
    return (b[0] + b[2] - a[0] - a[2]) / 2, (a[1] + a[3] - b[1] - b[3]) / 2


def _same(a: Box, b: Box) -> bool:
    dx, dy = _offset(a, b)
    width = min(a[2] - a[0], b[2] - b[0])
    height = min(a[3] - a[1], b[3] - b[1])
    return abs(dx) < width / 2 and abs(dy) < height / 2


def _read(labels: object) -> dict[int, list[Box]]:
    if not isinstance(labels, dict):
        raise ValueError("Подписи — словарь «отметка → рамки»")  # noqa: TRY004 — единая ошибка входных данных
    marks: dict[int, list[Box]] = {}
    total = 0
    for z, row in labels.items():
        if not _level(z) or not isinstance(row, (list, tuple)):
            raise ValueError("Отметка — целое число мм, рамки — список")
        total += len(row)
        if total > _MAX_BOXES:
            raise ValueError("Слишком много подписей")
        kept: list[Box] = []
        for box in sorted(map(_box, row)):
            if not any(_same(box, other) for other in kept):
                kept.append(box)
        marks[z] = kept
    return marks


def _step(a: Mark, b: Mark) -> float:
    """Шаг в pt на мм; 0 — подписи не в одной колонке или не по порядку."""
    (z, lower), (h, upper) = sorted((a, b))
    dx, dy = _offset(lower, upper)
    width = min(lower[2] - lower[0], upper[2] - upper[0])
    if z == h or upper[3] > lower[1] or abs(dx) > _X_TOL * width:
        return 0.0
    return dy / (h - z)


def _collect(marks: dict[int, list[Box]], low: Mark, high: Mark) -> list[Mark]:
    """Пара и все подписи, стоящие на её прямой относительно обоих концов."""
    scale = _step(low, high)
    found = [low, high]
    for z, row in marks.items():
        if z in (low[0], high[0]):
            continue
        for box in row:
            mark = (z, box)
            if all(
                abs(_step(mark, p) - scale) <= _SCALE_TOL * scale for p in (low, high)
            ):
                found.append(mark)
    return sorted(found)


def _consistent(points: list[Mark], scale: float) -> bool:
    if len({z for z, _ in points}) != len(points):
        return False
    steps = [scale, *(_step(a, b) for a, b in pairwise(points))]
    return max(steps) - min(steps) <= _SCALE_TOL * scale


def stacks(labels: dict[int, list[list[float]]], bottom: int, top: int) -> StacksResult:
    """Найти все колонки с парой bottom/top и ещё хотя бы двумя отметками.

    Коды: stack_candidate — цепочка одна (ok); ambiguous_stacks — их несколько
    или единственная делит подписи с противоречивой; conflicting_stacks — есть
    только противоречивые; insufficient_support — мало других отметок;
    misaligned_pair — пара не стоит в одной колонке; missing_pair — одной из
    высот нет. Неверный ввод — ValueError.
    """
    if not _level(bottom) or not _level(top) or bottom >= top:
        raise ValueError("Нужны целые высоты, нижняя меньше верхней")
    marks = _read(labels)
    matches: list[StackMatch] = []

    def result(code: str) -> StacksResult:
        return StacksResult(
            ok=code == "stack_candidate", code=code, accepted=False, matches=matches
        )

    if not marks.get(bottom) or not marks.get(top):
        return result("missing_pair")

    chains: list[list[Mark]] = []
    conflicts: list[list[Mark]] = []
    paired = False
    for lo in marks[bottom]:
        for hi in marks[top]:
            low, high = (bottom, lo), (top, hi)
            step = _step(low, high)
            if step <= 0:
                continue
            paired = True
            points = _collect(marks, low, high)
            if len({z for z, _ in points}) < _MIN_LEVELS:
                continue
            if not _consistent(points, step):
                conflicts.append(points)
                continue
            chains.append(points)
            matches.append(
                StackMatch(
                    scale=1 / step,
                    levels=[z for z, _ in points],
                    boxes=[list(box) for _, box in points],
                )
            )

    if not chains:
        if conflicts:
            return result("conflicting_stacks")
        return result("insufficient_support" if paired else "misaligned_pair")
    if len(chains) > 1 or any(set(chains[0]) & set(c) for c in conflicts):
        return result("ambiguous_stacks")
    return result("stack_candidate")
