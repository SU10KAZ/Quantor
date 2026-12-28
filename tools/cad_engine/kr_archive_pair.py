"""Взаимная привязка видов одного тома КР к архиву без переноса приёмки."""

import re
from collections import defaultdict
from typing import Literal, NamedTuple, TypedDict

from kr_axis_lock import Grid, solve
from kr_axis_lock import Result as AxisResult


class View(TypedDict):
    grid: Grid
    bounds: list[float] | None
    title: str


class Result(TypedDict):
    mapping: dict[str, str]
    shifts: dict[str, list[float]]
    rejected: dict[str, str]
    unmatched_before: list[str]
    accepted: Literal[False]


type _Position = Literal["same", "apart", "uncertain", "missing", "invalid"]


class _Comparison(NamedTuple):
    fit: AxisResult
    position: _Position


def _sheet(key: str) -> str | None:
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", key):
        return key.partition(".")[0]
    return None


def _valid(box: list[float]) -> bool:
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) in (int, float) for v in box)
        and 0 <= box[0] < box[2] <= 1
        and 0 <= box[1] < box[3] <= 1
    )


def _position(a: list[float] | None, b: list[float] | None) -> _Position:
    if any(box is not None and not _valid(box) for box in (a, b)):
        return "invalid"
    if a is None or b is None:
        return "missing"
    width = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    overlap = width * height
    first = (a[2] - a[0]) * (a[3] - a[1])
    second = (b[2] - b[0]) * (b[3] - b[1])
    # Для совпадения нужна большая общая часть (IoU от 0,7). Слабого IoU
    # для исключения конкурента мало, малая рамка может лежать внутри большой.
    if overlap <= 0.2 * min(first, second):
        return "apart"
    if overlap >= 0.7 * (first + second - overlap):
        return "same"
    return "uncertain"


def _choose(options: dict[str, _Comparison]) -> tuple[str | None, str]:
    """Один и тот же выбор по строке и столбцу полной матрицы листа."""
    fits = [key for key, item in options.items() if item.fit["ok"]]
    same = [key for key, item in options.items() if item.position == "same"]
    if len(same) > 1:
        return None, "ambiguous"
    if same:
        key = same[0]
        if not options[key].fit["ok"]:
            # На этом месте сетка не сошлась. Подменять вид соседним нельзя.
            return None, options[key].fit["code"]
        if any(options[k].position != "apart" for k in fits if k != key):
            return None, "ambiguous"
        return key, ""
    if not fits:
        codes = {item.fit["code"] for item in options.values()}
        return None, codes.pop() if len(codes) == 1 else "no_axis_match"
    if len(fits) > 1:
        return None, "ambiguous"
    key = fits[0]
    position = options[key].position
    if position == "invalid":
        return None, "invalid_bounds"
    if position != "missing":
        return None, "bounds_conflict"
    return key, ""


def _title(view: View) -> str:
    return " ".join(view["title"].casefold().split())


def pair(before: dict[str, View], after: dict[str, View]) -> Result:
    """Текущий вид → архивный. Сдвиг в мм прибавляется к текущей сетке.

    Без рамок допустимо лишь взаимно единственное решение по осям. Заголовки
    могут остановить перенос, но не разрешают ничью. Выбор без вычёркивания
    уже найденных пар, чтобы порядок обхода не устранял неоднозначность.
    """
    sheets: dict[str, list[str]] = defaultdict(list)
    for old in before:
        if sheet := _sheet(old):
            sheets[sheet].append(old)

    forward: dict[str, dict[str, _Comparison]] = {}
    reverse: dict[str, dict[str, _Comparison]] = defaultdict(dict)
    rejected: dict[str, str] = {}
    for new in sorted(after):
        sheet = _sheet(new)
        if sheet is None or sheet not in sheets:
            rejected[new] = "invalid_key" if sheet is None else "no_sheet"
            continue
        forward[new] = {}
        for old in sheets[sheet]:
            comparison = _Comparison(
                solve(before[old]["grid"], after[new]["grid"]),
                _position(before[old]["bounds"], after[new]["bounds"]),
            )
            forward[new][old] = reverse[old][new] = comparison

    targets = {old: _choose(options)[0] for old, options in reverse.items()}
    mapping: dict[str, str] = {}
    shifts: dict[str, list[float]] = {}
    for new, options in forward.items():
        source, code = _choose(options)
        if source is None:
            rejected[new] = code
            continue
        if targets[source] != new:
            rejected[new] = "not_mutual"
            continue
        previous, current = _title(before[source]), _title(after[new])
        if previous and current and previous != current:
            rejected[new] = "title_conflict"
            continue
        shift = options[source].fit["shift_mm"]
        assert shift is not None
        mapping[new] = source
        shifts[new] = shift

    return Result(
        mapping=mapping,
        shifts=shifts,
        rejected=rejected,
        unmatched_before=sorted(before.keys() - set(mapping.values())),
        accepted=False,
    )
