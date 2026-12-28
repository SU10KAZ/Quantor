"""Чей монолит у этажа - АР или КР: сопоставление этажей «Здания» с видами КР (ADR-0074).

Этаж АР и вид КР - пара, когда вид встаёт на оси этого листа, а верх его плиты - на отметке этажа.
Номер этажа пару не создаёт, но другой номер её отменяет. Лист КР этажа - вертикали этого этажа и
плита под ним, поэтому стыкуются отметки, а не номера. Контур плиты АР движок строит по стенам и
остеклению, без балконов и террас: разница контуров называется, но этаж не разводит.

- `matched` - место доказано подтверждёнными осями, каждый участок стен и колонн в пределах допуска
  с обеих сторон, прочитанные толщины плит те же;
- `diverged` - место доказано, а бетон, толщина плиты или сама ось - нет;
- `unknown` - сравнить нельзя или есть сомнение, что лист свой: нет листа, отметки, признаков осей,
  другой номер этажа, свой лист не прочитан, лист подходит двум секциям, листы разных частей этажа.

Ложное «сошлось» хуже лишнего «не сравнить»: по нему автоматика заменит монолит АР.

`source` - чей монолит станет главным, когда листы КР примет человек. Сейчас его не читает никто:
объёмы, ВОР, 3D, IFC и выпуск базы считаются по-прежнему.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_monolith_source import (
    CadMonolithSheetState,
    CadMonolithSource,
    CadMonolithSourceFloorRead,
    CadMonolithSourceOutcome,
    CadMonolithSourceReport,
    CadMonolithSourceSheetRead,
)
from app.services import monolith_compare, monolith_doubts
from app.services.monolith_compare import Comparison, Excess
from app.services.monolith_pairs import ArFloor, KrView, Pairs, at_level, near_level
from app.services.plan_raster import PlanSizeError

# Какие листы КР заменяют монолит АР: только принятые человеком. Решение владельца меняет только
# эту строку.
REPLACING_STATUSES: Final = frozenset({"approved"})
# Плиты одной толщины; разбег - округление подписей.
THICKNESS_MM: Final = 5
# Кромка плиты, о которой стоит говорить: уже - балконы и пироги фасада.
SLAB_NOTE_SHARE: Final = 0.02
MASONRY_NOTE_M2: Final = 0.1


@dataclass(frozen=True, slots=True)
class _Verdict:
    outcome: CadMonolithSourceOutcome
    reason: str
    views: tuple[KrView, ...] = ()
    result: Comparison | None = None
    differences: tuple[str, ...] = ()


def _number(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _area(value: float) -> str:
    """Площадь, м²: пропавший кусок в полметра стены не должен читаться как «0,0»."""
    return _number(value, 1 if value >= 1 else 2)


def level_text(mm: int) -> str:
    sign = "+" if mm > 0 else "-" if mm < 0 else "±"
    return f"{sign}{abs(mm) / 1000:.3f}".replace(".", ",")


def _share(part: float, total: float | None) -> float | None:
    return None if not total else part / total


def _only(whose: str, other: str, excess: Excess, total: float) -> str:
    """«Только в КР: 3,2 м² из 22,4, участков 2: 3,1 м² у осей 3.3 / 3.Б; 0,10 м² у осей …»."""
    text = f"Только в {whose}: {_area(excess.m2)} м² из {_number(total)}"
    if excess.count:
        rows = [
            f"{_area(spot.m2)} м²" + (f" у осей {spot.axes}" if spot.axes else "")
            for spot in excess.largest
        ]
        if excess.count > len(rows):
            rest = excess.spots_m2 - sum(spot.m2 for spot in excess.largest)
            rows.append(f"ещё {excess.count - len(rows)} на {_area(rest)} м²")
        text += f", участков {excess.count}: {'; '.join(rows)}"
    if excess.outside_m2 >= monolith_compare.SPOT_M2:
        text += f". За пределами листа {other} - {_area(excess.outside_m2)} м²"
    return text


def _concrete(found: Comparison) -> list[str]:
    if not found.moved:
        ar, kr = _number(found.ar_monolith_m2), _number(found.kr_monolith_m2)
        text = f"Сечение стен и колонн этажа: в АР {ar} м², в КР {kr} м²"
        return [text] if found.resized else []
    rows = [
        _only(whose, other, excess, total)
        for whose, other, excess, total in (
            ("КР", "АР", found.kr_only, found.kr_monolith_m2),
            ("АР", "КР", found.ar_only, found.ar_monolith_m2),
        )
        if excess.m2 >= monolith_compare.SPOT_M2
    ]
    if found.masonry_m2 >= MASONRY_NOTE_M2:
        rows.append(f"В АР кладка, а в КР на этом месте бетон: {_number(found.masonry_m2)} м²")
    return rows


def _worst(found: Comparison) -> str:
    """Где больше всего бетона не на месте - для причины, которую видно сразу."""
    whose, excess = max(
        (("КР", found.kr_only), ("АР", found.ar_only)),
        key=lambda row: max((spot.m2 for spot in row[1].largest), default=0.0),
    )
    if not excess.largest:
        total = found.kr_only.m2 + found.ar_only.m2
        return f"Сдвиг мелкий, но по всему этажу: {_area(total)} м² дальше допуска"
    spot = excess.largest[0]
    return f"Больше всего - только в {whose}, {_area(spot.m2)} м²" + (
        f" у осей {spot.axes}" if spot.axes else ""
    )


def _slabs(found: Comparison, ar_mm: int | None) -> list[str]:
    rows = []
    for own, other, moved, total in (
        ("КР", "АР", found.kr_slab_moved_m2, found.kr_slab_m2),
        ("АР", "КР", found.ar_slab_moved_m2, found.ar_slab_m2),
    ):
        if total and moved > SLAB_NOTE_SHARE * total:
            rows.append(
                f"Плита {own} выходит за плиту {other} на {_number(moved)} м² из {_number(total)}"
            )
    rows += [
        f"Толщина плиты: в АР {ar_mm} мм, в КР {kr_mm} мм"
        for kr_mm in dict.fromkeys(found.plates_mm)
        if _thickness_differs(ar_mm, kr_mm)
    ]
    return rows


def _thickness_differs(ar_mm: int | None, kr_mm: int | None) -> bool:
    return ar_mm is not None and kr_mm is not None and abs(ar_mm - kr_mm) > THICKNESS_MM


def _unread(what: str, ending: str, in_ar: bool, in_kr: bool) -> list[str]:
    """Чего не хватило: «толщина плиты не сверена: не прочитана в АР и КР»."""
    sides = " и ".join(side for side, missing in (("АР", in_ar), ("КР", in_kr)) if missing)
    return [f"{what} не сверен{ending}: не прочитан{ending} в {sides}"] if sides else []


def _unchecked(floor: ArFloor, views: Sequence[KrView], found: Comparison) -> list[str]:
    """Оговорки к итогу. Номер этажа не нужен уровню без номера, если он назван с обеих сторон."""
    rows = _unread("толщина плиты", "а", floor.sheet.slab_mm is None, None in found.plates_mm)
    if floor.special is None or any(view.special != floor.special for view in views):
        numbered = all(view.numbers for view in views)
        rows = _unread("номер этажа", "", floor.number is None, not numbered) + rows
    return rows


def _partial(found: Comparison) -> str | None:
    """Листы показывают разные части этажа: сравнивать бетон целиком нельзя. Стены на листе КР могут
    быть все, а плита - только под частью этажа: и тогда монолит этажа на листе не весь."""
    for whose, other, outside, total in (
        ("АР", "плиты КР", found.uncovered_m2, found.ar_monolith_m2),
        ("КР", "листа АР", found.kr_only.outside_m2, found.kr_monolith_m2),
    ):
        if outside > monolith_compare.PARTIAL_SHARE * total:
            return (
                f"Листы показывают разные части этажа: за пределами {other} стоит "
                f"{_area(outside)} м² бетона {whose} из {_number(total)}"
            )
    return None


def _axes_problem(floor: ArFloor, found: Comparison) -> str | None:
    if not floor.sheet.flagged:
        return "Оси листа АР ещё не проверены, нужен пересчёт листа"
    if floor.axes_confirmed is None:
        return "Лист АР поставлен в здание не по осям"
    if not floor.axes_confirmed:
        return "Место листа АР в здании не подтверждено осями"
    if found.axes_confirmed is None:
        return "Оси листа КР ещё не проверены: пропустите лист через «PDF → CAD»"
    if found.axes_shared:
        return "Марки осей есть и у других зданий: чья это секция, оси не доказывают"
    if not found.axes_confirmed:
        return "Подтверждённых общих осей АР и КР не хватает, чтобы доказать место"
    return None


def _compared(floor: ArFloor, views: tuple[KrView, ...], found: Comparison) -> _Verdict:
    rows = [*_concrete(found), *(slabs := _slabs(found, floor.sheet.slab_mm))]
    if found.stray is not None:
        rows.insert(0, f"Ось {found.stray[0]} в КР стоит в стороне на {found.stray[1]:.0f} мм")

    def verdict(outcome: CadMonolithSourceOutcome, reason: str) -> _Verdict:
        return _Verdict(outcome, reason, views, found, tuple(rows))

    if not found.kr_monolith_m2:
        return verdict("unknown", "На листе КР не найдены стены и колонны")
    if found.lost:
        return verdict("unknown", f"Лист КР с разрывом: не определено место {found.lost} элементов")
    if found.kr_slab_m2 is None:
        return verdict("unknown", "На листе КР нет плиты: какую часть этажа он показывает, неясно")
    if (partial := _partial(found)) is not None:
        return verdict("unknown", partial)
    faults = []
    if found.stray is not None:
        faults.append("положение осей")
    if found.moved:
        faults.append("бетон стен и колонн")
    elif found.resized:
        faults.append("сечение стен и колонн")
    if any(_thickness_differs(floor.sheet.slab_mm, kr_mm) for kr_mm in found.plates_mm):
        faults.append("толщина плиты")
    # Разошедшаяся ось сама подтверждена линиями на обоих листах: это расхождение, а не незнание.
    problem = None if found.stray is not None else _axes_problem(floor, found)
    if problem is not None:
        preview = f"расходится {', '.join(faults)}" if faults else "контуры совпадают"
        return verdict("unknown", f"{problem}. Предварительно: {preview}")
    unchecked = _unchecked(floor, views, found)
    if faults:
        parts = [f"Расходится: {', '.join(faults)}", *([_worst(found)] if found.moved else [])]
        parts += [text[0].upper() + text[1:] for text in unchecked]
        return verdict("diverged", ". ".join(parts))
    parts = ["Стены и колонны стоят на одних местах", *unchecked]
    if slabs:
        parts.append("контур плиты отличается, это на итог не влияет")
    return verdict("matched", "; ".join(parts))


def _absent(floor: ArFloor, level: int, views: Sequence[KrView], pairs: Pairs) -> _Verdict:
    """Листа КР на отметке этажа нет: назвать лист того же этажа, если он есть."""
    if floor.number is not None:
        for view in views:
            if floor.number in view.floors and view.levels_mm and pairs.here(floor.sheet, view):
                levels = ", ".join(level_text(top) for top in view.levels_mm)
                return _Verdict(
                    "unknown",
                    f"Номер этажа тот же, а отметка другая: АР {level_text(level)}, "
                    f"КР {levels} ({view.name})",
                )
    if (missing := monolith_doubts.own_missing(floor, (), views, pairs)) is not None:
        return _Verdict("unknown", missing)
    # Лист этажа мог оказаться среди непрочитанных: «нет» тогда было бы неправдой.
    unread = sum(view.view is None for view in views)
    note = f"; не прочитано листов КР: {unread}" if unread else ""
    return _Verdict("unknown", f"На отметке {level_text(level)} листа КР нет{note}")


def _verdict(floor: ArFloor, views: Sequence[KrView], pairs: Pairs) -> _Verdict:
    if floor.level_mm is None:
        return _Verdict("unknown", "У этажа АР не определена отметка")
    if not floor.sheet.monolith:
        return _Verdict("unknown", "На плане АР нет монолитных стен и колонн")
    if not floor.sheet.lines:
        return _Verdict("unknown", "На плане АР не прочитаны оси")
    try:
        found = tuple(v for v in views if at_level(floor, v) and pairs.here(floor.sheet, v))
        if not found:
            return _absent(floor, floor.level_mm, views, pairs)
        for view in found:
            if (foreign := monolith_doubts.foreign(floor, view, pairs)) is not None:
                return _Verdict("unknown", foreign, found)
        if (missing := monolith_doubts.own_missing(floor, found, views, pairs)) is not None:
            return _Verdict("unknown", missing, found)
        for view in found:
            if (twin := pairs.twin(floor, view)) is not None:
                return _Verdict(
                    "unknown",
                    f"Лист КР подходит двум зданиям, второе - {twin}: чей он, не доказано "
                    f"({view.name})",
                    found,
                )
        result = pairs.compare(floor, found)
    except PlanSizeError as exc:
        return _Verdict("unknown", str(exc))
    if isinstance(result, str):
        return _Verdict("unknown", result, found)
    return _compared(floor, found, result)


def _source(verdict: _Verdict) -> CadMonolithSource:
    """Чей монолит главный: КР - только принятый и только на доказанном месте."""
    found = verdict.result
    if verdict.outcome == "unknown" or found is None or found.stray is not None:
        return "ar"
    accepted = [view.status in REPLACING_STATUSES for view in verdict.views]
    return "kr" if all(accepted) else "mixed" if any(accepted) else "ar"


def _warnings(floor: ArFloor, verdict: _Verdict) -> list[str]:
    rows: list[str] = []
    for view in verdict.views:
        if floor.dated and view.dated and view.dated < floor.dated:
            (kr_year, kr_month), (ar_year, ar_month) = view.dated, floor.dated
            rows.append(
                f"Лист КР выпущен раньше листа АР: {kr_month:02d}.{kr_year} и "
                f"{ar_month:02d}.{ar_year}"
            )
        if floor.number is None and view.numbers:
            numbers = ", ".join(map(str, view.numbers))
            rows.append(f"Номер этажа АР не прочитан, в КР - {numbers}")
        rows += view.warnings
    return list(dict.fromkeys(rows))


def _floor_read(floor: ArFloor, verdict: _Verdict) -> CadMonolithSourceFloorRead:
    found = verdict.result
    levels = [
        top
        for view in verdict.views
        if floor.level_mm is not None and (top := near_level(floor.level_mm, view)) is not None
    ]
    read = CadMonolithSourceFloorRead(
        key=floor.key,
        group_key=floor.group_key,
        group_label=floor.group_label,
        label=floor.label,
        level_mm=floor.level_mm,
        revision_id=floor.revision_id,
        page=floor.page,
        typical=floor.typical,
        outcome=verdict.outcome,
        reason=verdict.reason,
        source=_source(verdict),
        kr_sheets=[view.key for view in verdict.views],
        kr_level_mm=levels[0] if levels else None,
        differences=list(verdict.differences),
        warnings=_warnings(floor, verdict),
    )
    if found is None:
        return read
    return read.model_copy(
        update={
            "ar_verticals_m2": round(found.ar_monolith_m2, 2),
            "kr_verticals_m2": round(found.kr_monolith_m2, 2),
            "ar_slab_m2": None if found.ar_slab_m2 is None else round(found.ar_slab_m2, 1),
            "kr_slab_m2": None if found.kr_slab_m2 is None else round(found.kr_slab_m2, 1),
            "kr_openings_m2": round(found.kr_openings_m2, 1),
            "kr_moved_share": _share(found.kr_only.m2, found.kr_monolith_m2),
            "ar_moved_share": _share(found.ar_only.m2, found.ar_monolith_m2),
        }
    )


def _sheet_read(
    view: KrView, verdicts: Sequence[_Verdict], floors: Sequence[ArFloor], pairs: Pairs
) -> CadMonolithSourceSheetRead:
    mine = [v for v in verdicts if any(own.key == view.key for own in v.views)]
    state: CadMonolithSheetState = "unplaced"
    reason: str | None = None
    if any(v.result is not None for v in mine):
        state = "used"
    elif mine:
        state, reason = "ambiguous", mine[0].reason
    elif view.unread is not None:
        reason = view.unread
    else:
        reason = _unplaced(view, floors, pairs)
    return CadMonolithSourceSheetRead(
        key=view.key,
        document_id=view.document_id,
        revision_id=view.revision_id,
        filename=view.filename,
        page=view.page,
        title=view.title,
        levels_mm=list(view.levels_mm),
        accepted=view.status in REPLACING_STATUSES,
        state=state,
        reason=reason,
    )


def _unplaced(view: KrView, floors: Sequence[ArFloor], pairs: Pairs) -> str:
    same = [f for f in floors if at_level(f, view)]
    levels = ", ".join(level_text(top) for top in view.levels_mm)
    if not same:
        return f"На отметке {levels} этажа АР нет"
    if any(not isinstance(pairs.fit(f.sheet, view), str) for f in same if f.sheet.lines):
        return "Место на планах АР не доказано: марки осей без номера секции, бетон не совпал"
    return f"По осям не встал ни на один план АР на отметке {levels}"


def _ordered(floors: Sequence[ArFloor]) -> list[ArFloor]:
    """Здания - как в «Здании», этажи - по отметке, затем по номеру; без отметки - в конце."""
    groups = {key: at for at, key in enumerate(dict.fromkeys(f.group_key for f in floors))}
    return sorted(
        floors,
        key=lambda f: (
            groups[f.group_key],
            (f.level_mm is None, f.level_mm or 0),
            (f.number is None, f.number or 0),
        ),
    )


def resolve(
    floors: Sequence[ArFloor],
    views: Sequence[KrView],
    notes: Sequence[str] = (),
    unread_volumes: Sequence[str] = (),
) -> CadMonolithSourceReport:
    """Сравнить этажи с видами КР. Чистый расчёт на секунды: вызывать в потоке. `unread_volumes` -
    тома КР, листов которых не видно совсем."""
    floors = _ordered(floors)
    pairs = Pairs(floors, tuple(unread_volumes))
    verdicts = [_verdict(floor, views, pairs) for floor in floors]
    outcomes = [verdict.outcome for verdict in verdicts]
    return CadMonolithSourceReport(
        matched=outcomes.count("matched"),
        diverged=outcomes.count("diverged"),
        unknown=outcomes.count("unknown"),
        floors=[_floor_read(f, v) for f, v in zip(floors, verdicts, strict=True)],
        sheets=[_sheet_read(view, verdicts, floors, pairs) for view in views],
        notes=list(notes),
    )
