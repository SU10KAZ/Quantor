"""Связность масок стен по общей стороне ячеек, без развёртки в плотную матрицу."""

from collections import Counter
from collections.abc import Iterator

from .models import WallConnectivity
from .raster import Rows

type Runs = list[tuple[int, int, int]]


def _overlaps(a: Runs, b: Runs) -> Iterator[tuple[int, int]]:
    i = j = 0
    while i < len(a) and j < len(b):
        x, u, left = a[i]
        y, v, right = b[j]
        if max(x, y) < min(u, v):
            yield left, right
        if u <= v:
            i += 1
        if v <= u:
            j += 1


def _components(rows: Rows) -> tuple[dict[int, Runs], int]:
    # Один узел на слитый интервал. Соседние строки соединяем только при
    # положительном перекрытии: касание углами не доказывает непрерывность.
    parents: list[int] = []

    def root(i: int) -> int:
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    runs: dict[int, Runs] = {}
    for y in sorted(rows):
        line: Runs = []
        for x, u in rows[y]:
            line.append((x, u, len(parents)))
            parents.append(len(parents))
        runs[y] = line
        for a, b in _overlaps(runs.get(y - 1, []), line):
            parents[root(b)] = root(a)
    for y, line in runs.items():
        runs[y] = [(x, u, root(i)) for x, u, i in line]
    return runs, sum(i == p for i, p in enumerate(parents))


def connectivity(ref: Rows, pred: Rows) -> WallConnectivity:
    """Число затронутых компонент, не оценка числа физических проёмов."""
    truth, expected = _components(ref)
    actual, observed = _components(pred)
    links = {pair for y in truth.keys() & actual.keys() for pair in _overlaps(truth[y], actual[y])}
    forward = Counter(a for a, _ in links)
    reverse = Counter(b for _, b in links)
    return WallConnectivity(
        expected=expected,
        observed=observed,
        split=sum(n > 1 for n in forward.values()),
        joined=sum(n > 1 for n in reverse.values()),
        missing=expected - len(forward),
        extra=observed - len(reverse),
    )
