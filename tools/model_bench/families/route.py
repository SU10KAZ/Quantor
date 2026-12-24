"""Трассировка: допустимое решение найти легко, лучшее неизвестно — потолка у балла нет."""

import heapq
import json
import random
from itertools import pairwise
from pathlib import Path
from typing import Any

from tools.model_bench.families.base import Truth

Cell = tuple[int, int]
BEND, CROSS, MISSING = 3, 8, 300

TASK = f"""# Задача

`grid.json`: поле `width`×`height`, `blocked` — занятые клетки `[x, y]`, `nets` — трассы с \
концами `a` и `b`.
Проложи все трассы с наименьшей общей стоимостью.

- Трасса — список соседних по стороне клеток от `a` до `b` без повторов; занятые клетки и чужие \
концы проходить нельзя.
- Две трассы могут делить клетку, только если обе идут через неё прямо и под прямым углом \
(пересечение).
  Три трассы в одной клетке — нельзя.
- Стоимость = число шагов + {BEND} за каждый поворот + {CROSS} за каждое пересечение.
- Непроложенная или нарушающая правила трасса — штраф {MISSING}. При нарушении между двумя \
трассами штраф получает та,
  что стоит в `nets` позже.

Запиши `answer.json`: `{{"<id трассы>": [[x, y], ...], ...}}`. Можно писать и запускать код \
(Python).
На всё 12 минут: сначала сохрани любое допустимое решение, потом улучшай.
"""


def _turns(path: list[Cell]) -> int:
    steps = [(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(path)]
    return sum(p != q for p, q in pairwise(steps))


def _axis(path: list[Cell], i: int) -> str | None:
    """Направление прямого прохода через клетку; None — поворот или конец."""
    if i in (0, len(path) - 1):
        return None
    (ax, ay), (bx, by) = path[i - 1], path[i + 1]
    return "h" if ay == by else "v" if ax == bx else None


def cost(answer: Any, task: dict[str, Any]) -> int:
    """Стоимость решения по правилам задачи, со штрафами."""
    blocked = {(x, y) for x, y in task["blocked"]}
    ends = {tuple(n[k]): n["id"] for n in task["nets"] for k in ("a", "b")}
    used: dict[Cell, list[str | None]] = {}
    total = 0
    for net in task["nets"]:
        raw = answer.get(net["id"]) if isinstance(answer, dict) else None
        try:
            path = [(int(x), int(y)) for x, y in raw or []]
        except (TypeError, ValueError):
            path = []
        good = len(path) > 1 and len(set(path)) == len(path)
        good = good and {path[0], path[-1]} == {tuple(net["a"]), tuple(net["b"])}
        good = good and all(abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 for a, b in pairwise(path))
        crossings = 0
        for i, cell in enumerate(path if good else []):
            inside = 0 <= cell[0] < task["width"] and 0 <= cell[1] < task["height"]
            if not inside or cell in blocked or ends.get(cell, net["id"]) != net["id"]:
                good = False
                break
            others = used.get(cell, [])
            if others:
                crossings += 1
                if len(others) > 1 or {others[0], _axis(path, i)} != {"h", "v"}:
                    good = False
                    break
        if not good:
            total += MISSING
            continue
        for i, cell in enumerate(path):
            used.setdefault(cell, []).append(_axis(path, i))
        total += len(path) - 1 + BEND * _turns(path) + CROSS * crossings
    return total


def _greedy(task: dict[str, Any]) -> dict[str, list[list[int]]]:
    """Точка отсчёта: трассы по очереди, каждая — кратчайшая с учётом уже проложенных."""
    blocked = {(x, y) for x, y in task["blocked"]}
    ends = {tuple(n[k]) for n in task["nets"] for k in ("a", "b")}
    used: dict[Cell, list[str | None]] = {}
    result: dict[str, list[list[int]]] = {}
    for net in sorted(
        task["nets"], key=lambda n: abs(n["a"][0] - n["b"][0]) + abs(n["a"][1] - n["b"][1])
    ):
        start, goal = tuple(net["a"]), tuple(net["b"])
        queue: list[tuple[int, Cell, Cell]] = [(0, start, (0, 0))]
        best = {(start, (0, 0)): 0}
        back: dict[tuple[Cell, Cell], tuple[Cell, Cell]] = {}
        final = None
        while queue:
            d, cell, move = heapq.heappop(queue)
            if d > best[(cell, move)]:
                continue
            if cell == goal:
                final = (cell, move)
                break
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                # Через чужую трассу — только прямо.
                if used.get(cell) and step != move:
                    continue
                nxt = (cell[0] + step[0], cell[1] + step[1])
                if not (0 <= nxt[0] < task["width"] and 0 <= nxt[1] < task["height"]):
                    continue
                if nxt in blocked or (nxt in ends and nxt != goal):
                    continue
                price = d + 1 + (BEND if move not in ((0, 0), step) else 0)
                others = used.get(nxt, [])
                if others:
                    if len(others) > 1 or others[0] != ("v" if step[0] else "h"):
                        continue
                    price += CROSS
                if price < best.get((nxt, step), 1 << 30):
                    best[(nxt, step)] = price
                    back[(nxt, step)] = (cell, move)
                    heapq.heappush(queue, (price, nxt, step))
        if final is None:
            continue
        path = [final[0]]
        while final in back:
            final = back[final]
            path.append(final[0])
        path.reverse()
        # Петля через саму себя недопустима — такую трассу оставляем непроложенной.
        if len(set(path)) != len(path):
            continue
        for i, cell in enumerate(path):
            used.setdefault(cell, []).append(_axis(path, i))
        result[net["id"]] = [list(c) for c in path]
    return result


def generate(work: Path, seed: int, level: int) -> Truth:
    rng = random.Random(f"route-{seed}-{level}")  # noqa: S311 — воспроизводимые задачи, не криптография
    width, height, count = 40 + 12 * level, 28 + 8 * level, 14 + 10 * level
    blocked: set[Cell] = set()
    for _ in range(8 + 5 * level):
        x, y, w, h = (
            rng.randrange(width),
            rng.randrange(height),
            rng.randint(2, 8),
            rng.randint(2, 6),
        )
        blocked |= {
            (i, j) for i in range(x, min(x + w, width)) for j in range(y, min(y + h, height))
        }
    # Концы — в наибольшей связной области, иначе трасса заведомо невозможна.
    free = {(x, y) for x in range(width) for y in range(height)} - blocked
    region: set[Cell] = set()
    left = set(free)
    while left:
        stack, part = [min(left)], set()
        while stack:
            x, y = stack.pop()
            if (x, y) in left:
                left.remove((x, y))
                part.add((x, y))
                stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
        region = max(region, part, key=len)
    points = rng.sample(sorted(region), count * 2)
    nets = [{"id": f"T{i + 1}", "a": points[2 * i], "b": points[2 * i + 1]} for i in range(count)]
    task: dict[str, Any] = {
        "width": width,
        "height": height,
        "blocked": sorted(blocked),
        "nets": nets,
    }
    task = json.loads(json.dumps(task))
    (work / "grid.json").write_text(json.dumps(task), encoding="utf-8")
    (work / "task.md").write_text(TASK, encoding="utf-8")
    greedy = _greedy(task)
    return {"task": task, "baseline": cost(greedy, task), "greedy": greedy}


def score(answer: Any, truth: Truth) -> float:
    """Во сколько раз решение дешевле простого жадного; 1 — вровень с ним, больше — лучше."""
    return float(truth["baseline"]) / cost(answer, truth["task"])
