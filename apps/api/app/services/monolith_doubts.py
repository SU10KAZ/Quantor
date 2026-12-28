"""Сомнения сверки: тот ли лист КР взят на отметке этажа АР (ADR-0074).

Ответ - причина «не сравнить» словами отчёта или `None`: сомнения нет.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.monolith_pairs import ArFloor, KrView, Pairs, at_level


def _may_be_own(floor: ArFloor, view: KrView, pairs: Pairs) -> bool:
    """Может ли лист, на котором нужного номера нет, быть листом этого этажа."""
    if view.numbers:
        # Номер этажа АР не прочитан: чужой только лист, чей номер занят другим этажом здания.
        nameless = floor.number is None and floor.special is None
        return nameless and not pairs.numbers(floor).issuperset(view.numbers)
    # Техэтаж или кровля пятым этажом быть не могут, а такому же уровню АР - могут.
    return view.special is None or (floor.number is None and floor.special in (None, view.special))


def own_missing(
    floor: ArFloor, found: Sequence[KrView], views: Sequence[KrView], pairs: Pairs
) -> str | None:
    """Свой лист этажа среди остальных есть или может быть, но в пару он не встал.

    Прямо названный номер у взятых листов закрывает вопрос: посторонние непрочитанные листы тогда ни
    при чём. Уровень без номера («техпространство») чужим нумерованному этажу считается сразу."""
    if found and floor.number is not None and all(floor.number in v.floors for v in found):
        return None
    taken = {view.key for view in found}
    names = "; ".join(view.name for view in found)
    other = f", а на отметке этажа другой лист ({names})" if found else ""
    nameless: KrView | None = None
    for view in views:
        if view.key in taken or not pairs.related(floor, view):
            continue
        if floor.number is not None and floor.number in view.numbers:
            if view.view is None:
                return f"Лист КР этого этажа не прочитан ({view.name}): {view.unread}{other}"
            if view.unread is not None and pairs.here(floor.sheet, view):
                return f"На листе КР этого этажа не прочитана отметка ({view.name}){other}"
            if (view.unread is not None or at_level(floor, view)) and (
                found or pairs.related(floor, view, surely=True)
            ):
                return f"Лист КР этого этажа не встал на план АР ({view.name}){other}"
        elif nameless is None and view.unread is not None and _may_be_own(floor, view, pairs):
            nameless = view
    if not found:
        return None
    why = "номер этажа АР не прочитан" if floor.number is None else "номера этажа на нём нет"
    level_only = f"Лист КР взят только по отметке, {why} ({names})"
    if nameless is not None:
        return (
            f"{level_only}, а среди непрочитанных листов может быть свой ({nameless.name}): "
            f"{nameless.unread}"
        )
    if pairs.unread_volumes:
        return (
            f"{level_only}, а свой может быть в непрочитанном томе "
            f"({'; '.join(pairs.unread_volumes)})"
        )
    return None


def foreign(floor: ArFloor, view: KrView, pairs: Pairs) -> str | None:
    """Подпись взятого листа говорит, что он от другого этажа или секции. Подробности - в скобках:
    их портал отбрасывает, когда считает этажи по причинам."""
    if floor.sections and view.sections and not floor.sections & view.sections:
        ours, theirs = (", ".join(map(str, sorted(own))) for own in (floor.sections, view.sections))
        return f"На этой отметке лист КР другой секции (АР {ours}, КР {theirs}; {view.name})"
    numbers = ", ".join(map(str, view.numbers))
    if floor.number is not None:
        if view.numbers and floor.number not in view.numbers:
            return (
                f"Отметка та же, а номер этажа другой (АР {floor.number}, КР {numbers}; "
                f"{view.name})"
            )
        if not view.numbers and view.special is not None:
            return (
                f"На отметке этажа лист КР другого уровня (АР {floor.number} эт., "
                f"КР {view.special}; {view.name})"
            )
        return None
    if floor.special is not None:
        named = f"{numbers} эт." if numbers else view.special
        if named is not None and named != floor.special:
            return f"Отметка та же, а уровень другой (АР {floor.special}, КР {named}; {view.name})"
    if taken := pairs.numbers(floor).intersection(view.numbers):
        return (
            f"Номер этажа АР не прочитан, а лист КР относится к другому этажу здания "
            f"({', '.join(map(str, sorted(taken)))}; {view.name})"
        )
    return None
