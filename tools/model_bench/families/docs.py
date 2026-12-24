"""Количества по документации: нормы, исключения и изменения, отменяющие друг друга."""

import random
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from tools.model_bench.families.base import Truth

ITEMS = [
    "Клапан противопожарный",
    "Шкаф пожарный",
    "Щит этажный",
    "Коллектор отопления",
    "Кран шаровой",
    "Извещатель дымовой",
    "Люк ревизионный",
    "Светильник аварийный",
    "Решётка вытяжная",
    "Счётчик воды",
    "Гильза стальная",
    "Компенсатор сильфонный",
]


@dataclass(frozen=True)
class Building:
    sections: int
    floors: int
    tech: frozenset[int]


@dataclass(frozen=True)
class Norm:
    per_floor: int
    scope: str  # typical — без 1-го и технических; above — все надземные; tech — технические
    skip: frozenset[int] = frozenset()
    extra: int = 0
    same_as: int | None = None  # норма как в другом корпусе


@dataclass(frozen=True)
class Change:
    number: int
    kind: str
    building: int = 0
    item: str = ""
    values: tuple[int, ...] = field(default=())


def _floors(values: frozenset[int] | tuple[int, ...]) -> str:
    return ", ".join(str(v) for v in sorted(values))


def resolve(
    buildings: dict[int, Building], norms: dict[tuple[int, str], Norm], changes: list[Change]
) -> dict[str, int]:
    """Эталон: какие изменения действуют, затем применение по номерам."""
    cancelled: set[int] = set()
    moved: dict[int, int] = {}
    # Отмена сама может быть отменена более поздним изменением, поэтому идём с конца.
    for change in sorted(changes, key=lambda c: -c.number):
        if change.number in cancelled:
            continue
        if change.kind == "cancel":
            cancelled.add(change.values[0])
        elif change.kind == "erratum":
            moved.setdefault(change.values[0], change.building)
    houses, rules = dict(buildings), dict(norms)
    for change in sorted(changes, key=lambda c: c.number):
        if change.number in cancelled or change.kind in ("cancel", "erratum"):
            continue
        b = moved.get(change.number, change.building)
        key = (b, change.item)
        if change.kind == "floors":
            houses[b] = replace(houses[b], floors=houses[b].floors + change.values[0])
        elif change.kind == "norm":
            rules[key] = replace(rules[key], per_floor=change.values[0], same_as=None)
        elif change.kind == "skip":
            rules[key] = replace(rules[key], skip=rules[key].skip | set(change.values))
        elif change.kind == "extra":
            rules[key] = replace(rules[key], extra=rules[key].extra + change.values[0])
        elif change.kind == "same":
            rules[key] = replace(rules[key], same_as=change.values[0])
    result: dict[str, int] = {}
    for (b, item), own in rules.items():
        norm = own
        while norm.same_as is not None:
            norm = rules[(norm.same_as, item)]
        house = houses[b]
        above = set(range(1, house.floors + 1))
        scope = {"above": above, "tech": above & house.tech, "typical": above - house.tech - {1}}
        count = len(scope[norm.scope] - norm.skip)
        result[f"К{b} {item}"] = count * house.sections * norm.per_floor + norm.extra
    return result


def _norm_text(rng: random.Random, item: str, b: int, n: Norm) -> str:
    scope = {
        "typical": rng.choice(["на каждом типовом этаже", "на всех типовых этажах, на этаж"]),
        "above": rng.choice(["на каждом надземном этаже", "на всех надземных этажах, на этаж"]),
        "tech": rng.choice(
            ["на каждом техническом этаже", "только на технических этажах, на этаж"]
        ),
    }[n.scope]
    text = f"{item}: в корпусе {b} {scope} каждой секции — {n.per_floor} шт."
    if n.skip:
        text += f" На этажах {_floors(n.skip)} не предусматривается."
    if n.extra:
        text += f" Сверх этого — {n.extra} шт. на корпус (резерв и узел ввода)."
    return text


def _change_text(rng: random.Random, c: Change) -> str:
    v = c.values
    first = v[0]
    bodies = {
        "floors": [
            f"Корпус {c.building}: этажность увеличена на {first}; технические этажи прежние.",
            f"К корпусу {c.building} добавлено надземных этажей: {first}. "
            "Технические этажи не меняются.",
        ],
        "norm": [
            f"«{c.item}», корпус {c.building}: на этаж секции принять {first} шт.",
            f"В корпусе {c.building} количество на этаж секции по позиции «{c.item}» — {first}.",
        ],
        "skip": [
            f"«{c.item}» в корпусе {c.building} дополнительно исключить на этажах {_floors(v)}.",
            f"Этажи {_floors(v)} корпуса {c.building}: «{c.item}» не устанавливать.",
        ],
        "extra": [f"«{c.item}», корпус {c.building}: добавить {first} шт. на корпус."],
        "same": [
            f"«{c.item}» в корпусе {c.building} выполнить по корпусу {first}.",
            f"Для корпуса {c.building} по позиции «{c.item}» действует решение корпуса {first}.",
        ],
        "cancel": [
            f"Изменение № {first} аннулировать.",
            f"Изм. {first} не применять.",
        ],
        "erratum": [f"Опечатка: изменение № {first} относится к корпусу {c.building}."],
    }
    return f"**Изменение № {c.number}.** {rng.choice(bodies[c.kind])}"


def _changes(
    rng: random.Random, houses: dict[int, Building], items: list[str], n: int
) -> list[Change]:
    result: list[Change] = []
    kinds = ["floors", "norm", "skip", "extra", "same", "cancel", "erratum"]
    for number in range(1, n + 1):
        kind = rng.choices(kinds, [1, 4, 4, 2, 3, 4, 3])[0]
        b, item = rng.choice(list(houses)), rng.choice(items)
        movable = [c.number for c in result if c.kind in ("norm", "skip", "extra")]
        impossible = {"same": b == 1, "cancel": not result, "erratum": not movable}
        if impossible.get(kind):
            kind = "norm"
        values: tuple[int, ...] = (rng.randint(1, 9),)
        if kind == "floors":
            values = (rng.randint(1, 3),)
        elif kind == "skip":
            values = tuple(sorted(rng.sample(range(2, 16), rng.randint(1, 4))))
        elif kind == "same":
            values = (rng.randint(1, b - 1),)  # ссылка только на меньший номер — без циклов
        elif kind == "cancel":
            values = (rng.choice(result[-12:]).number,)
        elif kind == "erratum":
            values = (rng.choice(movable),)
        named = kind in ("norm", "skip", "extra", "same")
        result.append(Change(number, kind, b, item if named else "", values))
    return result


RULES = """# Задача

Ниже документация на 5 корпусов: `01_zdaniya.md`, `02_normy.md`, `03_izmeneniya.md`.
Определи итоговое количество по каждой позиции каждого корпуса с учётом всех изменений.

Правила чтения:

1. Этаж 1 — нетиповой. Типовые — все надземные, кроме 1-го и технических. Надземные — все, \
включая 1-й и технические.
2. Изменения действуют по возрастанию номеров; в файле они стоят не по порядку.
3. Аннулированное изменение не действует, как будто его нет, в том числе если оно само что-то \
аннулировало
   или исправляло. Действует ли аннулирование, решают изменения с большими номерами.
4. «Опечатка» меняет корпус в указанном изменении; если опечаток на одно изменение несколько — \
верна последняя
   действующая.
5. «По корпусу N»: берётся вся норма корпуса N (этажи, исключения, штук на этаж, количество на \
корпус) в итоговой
   редакции; этажность, технические этажи и секции — свои. Более позднее изменение количества на \
этаж отменяет
   ссылку и возвращает собственную норму корпуса с этим количеством; исключения и добавки к \
собственной норме
   копятся, но пока ссылка действует, не применяются.
6. Исключённый этаж, которого нет или который не входит в область нормы, ни на что не влияет.

Ответ — только JSON: `{"К1 Шкаф пожарный": 123, ...}` — все позиции всех корпусов, целые числа.
"""


def generate(work: Path, seed: int, level: int) -> Truth:
    rng = random.Random(f"docs-{seed}-{level}")  # noqa: S311 — воспроизводимые задачи, не криптография
    houses = {}
    for b in range(1, 6):
        floors = rng.randint(14, 26)
        tech = frozenset(rng.sample(range(3, floors), rng.randint(1, 3)))
        houses[b] = Building(rng.randint(1, 4), floors, tech)
    items = ITEMS[: 6 + 2 * min(level, 3)]
    norms = {}
    for b in houses:
        for item in items:
            skip = rng.sample(range(2, 14), rng.choice([0, 0, 2, 3]))
            scope = rng.choices(["typical", "above", "tech"], [5, 3, 1])[0]
            norms[(b, item)] = Norm(
                rng.randint(1, 8), scope, frozenset(skip), rng.choice([0, 0, 2, 5])
            )
    changes = _changes(rng, houses, items, 40 * level)
    (work / "task.md").write_text(RULES, encoding="utf-8")
    text = [
        f"Корпус {b}: секций — {h.sections}, надземных этажей — {h.floors}, "
        f"технические этажи: {_floors(h.tech)}."
        for b, h in houses.items()
    ]
    (work / "01_zdaniya.md").write_text("\n\n".join(text), encoding="utf-8")
    lines = [_norm_text(rng, item, b, n) for (b, item), n in norms.items()]
    rng.shuffle(lines)
    (work / "02_normy.md").write_text("\n\n".join(lines), encoding="utf-8")
    lines = [_change_text(rng, c) for c in changes]
    rng.shuffle(lines)
    (work / "03_izmeneniya.md").write_text("\n\n".join(lines), encoding="utf-8")
    return {"quantities": resolve(houses, norms, changes)}


def score(answer: Any, truth: Truth) -> float:
    """Доля позиций с точным количеством."""
    expected: dict[str, int] = truth["quantities"]
    if not isinstance(answer, dict):
        return 0.0
    hits = sum(1 for k, v in expected.items() if answer.get(k) == v)
    return hits / len(expected)
