"""Парное сравнение двух моделей на одинаковых задачах."""

from dataclasses import dataclass
from math import sqrt
from statistics import mean, stdev

# задача -> баллы повторов
Scores = dict[str, list[float]]
MIN_TASKS = 5
# Двусторонние 95 % точки распределения Стьюдента; ключ — наименьшее число степеней свободы.
T95 = {
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    14: 2.145,
    16: 2.120,
    19: 2.093,
    24: 2.064,
    29: 2.045,
    39: 2.023,
    59: 2.001,
}


@dataclass(frozen=True)
class Comparison:
    tasks: int
    old: float
    new: float
    diff: float
    low: float
    high: float
    verdict: str


def compare(old: Scores, new: Scores) -> Comparison | None:
    """Разница «новая − старая» и 95 % интервал по задачам; повторы задачи усредняются."""
    tasks = sorted(k for k in old.keys() & new.keys() if old[k] and new[k])
    if not tasks:
        return None
    diffs = [mean(new[t]) - mean(old[t]) for t in tasks]
    diff, margin = mean(diffs), float("inf")
    if len(tasks) >= MIN_TASKS:
        # Бутстреп на десятке задач занижает разброс, поэтому интервал Стьюдента.
        point = T95[max(k for k in T95 if k <= len(tasks) - 1)]
        margin = point * stdev(diffs) / sqrt(len(tasks))
    low, high = diff - margin, diff + margin
    old_mean, new_mean = (mean(mean(s[t]) for t in tasks) for s in (old, new))
    if len(tasks) < MIN_TASKS:
        verdict = f"мало задач (нужно от {MIN_TASKS})"
    elif low > 0:
        verdict = "новая лучше"
    elif high < 0:
        verdict = "новая хуже"
    else:
        verdict = "разница не доказана"
    return Comparison(len(tasks), old_mean, new_mean, diff, low, high, verdict)
