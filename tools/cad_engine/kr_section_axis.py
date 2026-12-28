"""Сопоставление ряда осей разреза с рядами планов для проверки инженером."""

from math import isfinite
from statistics import linear_regression
from typing import Literal, TypedDict


class AxisMatch(TypedDict):
    grid: str
    scale: float
    offset: float
    residual_pt: float
    labels: list[str]


class AxisResult(TypedDict):
    ok: bool
    code: str
    accepted: Literal[False]
    matches: list[AxisMatch]


def _check_names[T](rows: dict[str, T]) -> None:
    if not isinstance(rows, dict) or not all(
        isinstance(key, str) and key.strip() for key in rows
    ):
        raise ValueError("Ожидался словарь с непустыми именами")
    if len({key.strip() for key in rows}) != len(rows):
        raise ValueError("Требуются уникальные имена")


def _row(row: dict[str, float]) -> dict[str, float]:
    _check_names(row)
    result: dict[str, float] = {}
    for label, value in row.items():
        if type(value) not in (int, float):
            raise ValueError("Координата оси должна быть числом")
        try:
            coordinate = float(value)
        except OverflowError as exc:
            raise ValueError("Координата оси вне диапазона") from exc
        if not isfinite(coordinate):
            raise ValueError("Координата оси должна быть конечной")
        result[label.strip()] = coordinate
    return result


def _match(
    marks: dict[str, float], grid: str, row: dict[str, float]
) -> AxisMatch | None:
    labels = sorted(marks.keys() & row.keys())
    if len(labels) < 3 or len(set(row.values())) != len(row):
        return None
    x = [marks[label] for label in labels]
    y = [row[label] for label in labels]
    try:
        scale, offset = linear_regression(x, y)
    except (OverflowError, ValueError):
        return None
    if not isfinite(scale) or not scale or not isfinite(offset):
        return None

    # Перестановка близких осей может уложиться в допуск по невязке.
    if sorted(labels, key=marks.__getitem__) != sorted(
        labels, key=row.__getitem__, reverse=scale < 0
    ):
        return None
    residual = max(abs(mm - (scale * pt + offset)) for pt, mm in zip(x, y)) / abs(scale)
    if residual > 1.0:
        return None
    return AxisMatch(
        grid=grid, scale=scale, offset=offset, residual_pt=residual, labels=labels
    )


def fit(marks: dict[str, float], grids: dict[str, dict[str, float]]) -> AxisResult:
    """МНК по всем общим осям, мм = scale × x_pt + offset. ID ряда сохраняется."""
    source = _row(marks)
    _check_names(grids)
    distinct = len(set(source.values())) == len(source)
    matches: list[AxisMatch] = []
    for grid in sorted(grids):
        row = _row(grids[grid])
        if distinct and (match := _match(source, grid, row)) is not None:
            matches.append(match)
    ok = len(matches) == 1
    code = "axis_candidate" if ok else "ambiguous" if matches else "no_match"
    return AxisResult(ok=ok, code=code, accepted=False, matches=matches)
