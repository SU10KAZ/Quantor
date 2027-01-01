"""Сомнения сверки: тот ли лист КР взят на отметке этажа АР (ADR-0074).

Для отчёта возвращаем текст, для автоматической сверки — код причины.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services.monolith_pairs import ArFloor, HoldReason, KrView, Pairs, at_level
from app.services.plan_raster import PlanSizeError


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
    """Свой лист этажа среди остальных есть или может быть, но в пару он не встал."""
    missing = _own_missing(floor, found, views, pairs)
    return missing[1] if missing is not None else None


def _own_missing(
    floor: ArFloor, found: Sequence[KrView], views: Sequence[KrView], pairs: Pairs
) -> tuple[HoldReason, str] | None:
    """Прямо названный номер у взятых листов закрывает вопрос: посторонние непрочитанные листы тогда
    ни при чём. Уровень без номера («техпространство») чужим нумерованному этажу считается сразу."""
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
                return (
                    HoldReason.UNREAD_KR_SHEET_OR_VOLUME,
                    f"Лист КР этого этажа не прочитан ({view.name}): {view.unread}{other}",
                )
            if view.unread is not None and pairs.here(floor.sheet, view):
                return (
                    HoldReason.LEVEL_MISSING_KR,
                    f"На листе КР этого этажа не прочитана отметка ({view.name}){other}",
                )
            if (view.unread is not None or at_level(floor, view)) and (
                found or pairs.related(floor, view, surely=True)
            ):
                return (
                    view.unread_reason or HoldReason.FLOOR_IDENTITY_CONFLICT,
                    f"Лист КР этого этажа не встал на план АР ({view.name}){other}",
                )
        elif nameless is None and view.unread is not None and _may_be_own(floor, view, pairs):
            nameless = view
    if not found:
        return None
    why = "номер этажа АР не прочитан" if floor.number is None else "номера этажа на нём нет"
    level_only = f"Лист КР взят только по отметке, {why} ({names})"
    if nameless is not None:
        return (
            nameless.unread_reason or HoldReason.UNREAD_KR_SHEET_OR_VOLUME,
            f"{level_only}, а среди непрочитанных листов может быть свой ({nameless.name}): "
            f"{nameless.unread}",
        )
    if pairs.unread_volumes:
        return (
            HoldReason.UNREAD_KR_SHEET_OR_VOLUME,
            f"{level_only}, а свой может быть в непрочитанном томе "
            f"({'; '.join(pairs.unread_volumes)})",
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


def hold_reason_for_doubt(
    floor: ArFloor, found: Sequence[KrView], views: Sequence[KrView], pairs: Pairs
) -> HoldReason | None:
    """Первое сомнение в выборе листов в порядке проверок отчёта."""
    if floor.level_mm is None:
        return HoldReason.LEVEL_MISSING_AR
    for view in found:
        if view.unread_reason is not None:
            return view.unread_reason
        if not at_level(floor, view) or foreign(floor, view, pairs) is not None:
            return HoldReason.FLOOR_IDENTITY_CONFLICT
    try:
        if missing := _own_missing(floor, found, views, pairs):
            return missing[0]
        if not found and (
            pairs.unread_volumes
            or any(view.view is None and pairs.related(floor, view) for view in views)
        ):
            return HoldReason.UNREAD_KR_SHEET_OR_VOLUME
        if any(pairs.twin(floor, view) is not None for view in found):
            return HoldReason.TWIN_SECTION_AMBIGUOUS
    except PlanSizeError:
        return HoldReason.INVALID_PLAN_EXTENT
    return None
