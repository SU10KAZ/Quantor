"""Семейства задач: генератор по зерну и уровню плюс оценка скриптом."""

from tools.model_bench.families import docs, plan, route
from tools.model_bench.families.base import Family

FAMILIES: dict[str, Family] = {
    "docs": Family("Количества по запутанной документации", docs.generate, docs.score, code=False),
    "plan": Family("Чтение чертежа: трассы и знаки", plan.generate, plan.score, code=False),
    "route": Family("Трассировка без потолка качества", route.generate, route.score, code=True),
}
