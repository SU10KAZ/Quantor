"""«Ведомость отметок» листа: верх и низ плиты каждого этажа, когда в заголовке плана отметок нет.

Марка на плане пишет «Отм.1 / t=200», а числа стоят в таблице. Читается только напечатанное: каждый
этаж заголовка обязан стоять в таблице ровно одной строкой, верх минус низ — равняться толщине
марки. Описка в номере или порядке строк — отказ, число не подбирается.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise
from typing import Any, Final

from cad_monolith import line_plans
from cad_monolith.plan_evidence import Line

type Box = tuple[float, float, float, float]

_HEAD: Final = re.compile(r"ведомость\s+отметок\b.*", re.IGNORECASE)
_NAME: Final = re.compile(r"отм\.\s*(\d)", re.IGNORECASE)
_NUMBER: Final = re.compile(r"\d{1,3}")
_PLAIN: Final = re.compile(
    rf"(?:{line_plans.TITLE.pattern})\s+(\d{{1,3}})(?:\s*[-–—]\s*(\d{{1,3}}))?\s*этаж(?:а|ей)?",
    re.IGNORECASE,
)


# Заголовок, который движок не узнал: «Схема несущих конструкций», «несущих конструкци».
_LOOSE: Final = re.compile(
    r"схема\s+(?:расположения\s+)?несущих\s+конструкци[йи]?\s+"
    r"(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?\s*этаж(?:а|ей)?",
    re.IGNORECASE,
)
_STAMP: Final = re.compile(
    r"корпус\s+\d{1,2}\s*[-–—.]\s*схема\s+расположения\s+несущих", re.IGNORECASE
)
_STAMP_TAIL: Final = re.compile(
    r"конструкций\s+(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?\s*этаж(?:а|ей)?", re.IGNORECASE
)


def _middle(box: Box) -> float:
    return (box[0] + box[2]) / 2


def plain_title(lines: Sequence[Line], original: str) -> str | None:
    """Единственный заголовок плана с этажами и без отметок, тот же, что выбрал движок."""
    found = {" ".join(s.text.split()) for s in lines if _PLAIN.fullmatch(" ".join(s.text.split()))}
    if len(found) != 1 or any(
        "отм." in s.text.casefold() for s in lines if line_plans.TITLE.match(s.text)
    ):
        return None
    title = found.pop()
    return title if title.casefold() == " ".join(original.split()).casefold() else None


def stamped_title(lines: Sequence[Line]) -> str | None:
    """Заголовок с опиской. Этажи обязан повторить штамп листа, иначе отказ.

    Возвращается обычная форма названия: дальше по ней читаются этажи.
    """
    texts = [(s, " ".join(s.text.split())) for s in lines]
    found = {m.group(1, 2) for _, t in texts if (m := _LOOSE.fullmatch(t))}
    stamps: set[tuple[str | Any, ...]] = set()
    for s, text in texts:
        if not _STAMP.fullmatch(text):
            continue
        x, y, u, v = s.bounds
        below = [
            m.group(1, 2)
            for q, t in texts
            if x < _middle(q.bounds) < u
            and 0.8 * (v - y) <= q.bounds[1] - y <= 1.8 * (v - y)
            and (m := _STAMP_TAIL.fullmatch(t))
        ]
        if len(below) != 1:
            return None
        stamps.add(below[0])
    if len(found) != 1 or found != stamps:
        return None
    low, high = found.pop()
    floors = f"{low}-{high}" if high else low
    return f"Схема расположения несущих конструкций {floors} этажа"


def title_floors(title: str) -> list[int]:
    match = _PLAIN.fullmatch(title)
    if not match:
        return []
    low, high = int(match[1]), int(match[2] or match[1])
    return list(range(low, high + 1)) if 0 < low <= high < low + 64 else []


def tag_name(lines: Sequence[Line], tag: Line) -> str | None:
    """Имя отметки прямо над подписью толщины: «Отм.1»."""
    x, y, u, v = tag.bounds
    names = {
        m[1]
        for s in lines
        if (m := _NAME.fullmatch(s.text))
        and x <= _middle(s.bounds) <= u
        and 0.6 * (v - y) <= y - s.bounds[1] <= 1.8 * (v - y)
    }
    return names.pop() if len(names) == 1 else None


def table_rows(
    lines: Sequence[Line], floors: Sequence[int], name: str, thickness: int
) -> list[dict[str, Any]]:
    """Строки этажей заголовка. Пусто, если таблица прочитана не полностью или спорит с маркой."""
    heads = [s for s in lines if _HEAD.fullmatch(s.text)]
    if len(heads) != 1 or not floors:
        return []
    x, y, u, v = heads[0].bounds
    high = v - y
    columns = {
        m[1]: s.bounds
        for s in lines
        if (m := _NAME.fullmatch(s.text))
        and v < s.bounds[1] < v + 8 * high
        and x - 6 * high < s.bounds[0] < u + 6 * high
    }
    other = str(int(name) + 1)
    if name not in columns or other not in columns:
        return []
    top_at, low_at = _middle(columns[name]), _middle(columns[other])
    if not top_at < low_at:
        return []
    start = max(columns[name][3], columns[other][3])

    def column(center: float) -> list[Line]:
        return [
            s
            for s in lines
            if s.z_mm is not None
            and s.bounds[1] > start
            and abs(_middle(s.bounds) - center) <= high
        ]

    tops, lows = column(top_at), column(low_at)
    rows: list[dict[str, Any]] = []
    previous = start
    for top in sorted(tops, key=lambda s: s.bounds[1]):
        # Таблица кончилась: ниже по листу стоят отметки разрезов.
        if top.bounds[1] - previous > 3 * high:
            break
        previous = top.bounds[3]
        level = [s for s in lows if abs(s.bounds[1] - top.bounds[1]) < 0.3 * high]
        number = [
            s
            for s in lines
            if _NUMBER.fullmatch(s.text)
            and abs(s.bounds[1] - top.bounds[1]) < 0.3 * high
            and 0 < top.bounds[0] - s.bounds[2] <= 6 * high
        ]
        if len(level) != 1 or len(number) != 1:
            return []
        rows.append(
            {
                "floor": int(number[0].text),
                "floor_pt": number[0].bounds,
                "top_mm": top.z_mm,
                "top_pt": top.bounds,
                "bottom_mm": level[0].z_mm,
                "bottom_pt": level[0].bounds,
            }
        )
    numbers = [r["floor"] for r in rows]
    if len(set(numbers)) != len(numbers) or any(a >= b for a, b in pairwise(numbers)):
        return []
    if any(a["top_mm"] >= b["top_mm"] for a, b in pairwise(rows)):
        return []
    own = [r for r in rows if r["floor"] in floors]
    if [r["floor"] for r in own] != list(floors) or any(
        r["top_mm"] - r["bottom_mm"] != thickness for r in own
    ):
        return []
    return own
