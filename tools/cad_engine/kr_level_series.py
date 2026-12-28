"""Гипотеза единого смещения отметок АР относительно верха плит КР.

Только диагностика: высоты КР не меняются, страницы не связываются, accepted и
linked всегда False. Смещение — АР минус КР в мм, совпадение только точное.

Очки сдвига — число разных совпавших уровней, поэтому повтор отметки на
нескольких страницах веса не добавляет. Для series_candidate нужны три уровня,
отрыв от второго сдвига на два уровня и больше половины разных отметок АР.
Регулярный ряд этажей при сдвиге на шаг теряет один уровень и не проходит.

Страницы с одинаковой отметкой неразличимы: уровень они подтверждают один раз,
но в pairs не входят и остаются в rejected.
"""

from collections import Counter
from typing import NotRequired, TypedDict

_LIMIT = 2048
_MIN_LEVELS = 3
_MIN_LEAD = 2


class Pair(TypedDict):
    page: str
    ar_mm: int
    kr_mm: int


class RunnerUp(TypedDict):
    best_score: int
    best_offset_mm: int | None
    second_score: int
    second_offset_mm: int | None


class SeriesResult(TypedDict):
    code: str
    offset_mm: int | None
    pairs: list[Pair]
    rejected: list[str]
    accepted: bool
    linked: bool
    runner_up: NotRequired[RunnerUp]


def _level(z: object) -> bool:
    return type(z) is int and abs(z) < 2**53


def _valid_marks(marks: object) -> bool:
    return (
        isinstance(marks, dict)
        and len(marks) <= _LIMIT
        and all(type(p) is str and p.strip() and _level(z) for p, z in marks.items())
    )


def _valid_levels(levels: object) -> bool:
    return (
        isinstance(levels, list)
        and len(levels) <= _LIMIT
        and all(map(_level, levels))
        and len(set(levels)) == len(levels)
    )


def _refuse(code: str, marks: object, ranked: list[tuple[int, int]]) -> SeriesResult:
    pages = marks if isinstance(marks, dict) else {}
    best: tuple[int | None, int] = ranked[0] if ranked else (None, 0)
    second: tuple[int | None, int] = ranked[1] if len(ranked) > 1 else (None, 0)
    return SeriesResult(
        code=code,
        offset_mm=None,
        pairs=[],
        rejected=sorted(p for p in pages if type(p) is str),
        accepted=False,
        linked=False,
        runner_up=RunnerUp(
            best_score=best[1],
            best_offset_mm=best[0],
            second_score=second[1],
            second_offset_mm=second[0],
        ),
    )


def series(marks: dict[str, int], levels: list[int]) -> SeriesResult:
    """Перебрать все точные сдвиги. При отказе runner_up хранит два лучших."""
    if not _valid_marks(marks):
        return _refuse("invalid_marks", marks, [])
    if not _valid_levels(levels):
        return _refuse("invalid_levels", marks, [])

    repeats = Counter(marks.values())
    scores = Counter(ar - kr for ar in repeats for kr in levels)
    ranked = sorted(scores.items(), key=lambda s: (-s[1], abs(s[0]), s[0]))[:2]
    offset, best = ranked[0] if ranked else (0, 0)
    second = ranked[1][1] if len(ranked) > 1 else 0
    if best < _MIN_LEVELS:
        return _refuse("insufficient_support", marks, ranked)
    if best - second < _MIN_LEAD:
        return _refuse("ambiguous_offset", marks, ranked)
    if 2 * best <= len(repeats):
        return _refuse("no_majority", marks, ranked)

    known = set(levels)
    pairs = [
        Pair(page=page, ar_mm=ar, kr_mm=ar - offset)
        for page, ar in sorted(marks.items(), key=lambda m: (m[1], m[0]))
        if repeats[ar] == 1 and ar - offset in known
    ]
    paired = {p["page"] for p in pairs}
    return SeriesResult(
        code="series_candidate",
        offset_mm=offset,
        pairs=pairs,
        rejected=sorted(set(marks) - paired),
        accepted=False,
        linked=False,
    )
