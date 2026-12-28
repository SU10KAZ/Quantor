"""Какие отметки тома КР документированы внутри зазора по высоте.

Свидетельство только по Z: есть ли тело над этим местом плана, отсюда не следует. Модель хранит лишь
этажи с телами, поэтому пустой ответ не доказывает, что промежуточного этажа нет.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from copy import deepcopy
from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from app.contracts.cad_slab_preview import (
        CadSheetBuildingRead,
        CadSheetFloorRead,
        CadSheetSlabRead,
        CadSheetVerticalRead,
    )

# confirmed — отметка вида, у этажа есть плиты и вертикали, замечаний нет;
# incomplete — отметка вида есть, но часть тел или высот не подтверждена, см. `issues`;
# slab_mark — своя отметка плиты, не равная отметке её вида: уровнем этажа не считается.
Status = Literal["confirmed", "incomplete", "slab_mark"]

# Не пропуск тела этого вида: повтор на другом листе, лестница, соседняя схема листа.
_NOT_A_LOSS = ("Повтор:", "Лестница в модель не входит", "Схема «")
_Z_ONLY = "Это свидетельство по высоте, не по месту в плане."
_BODIES_ONLY = "Этажи без тел модель не хранит: сверьте с исходными масками."
_NOTES = {
    "empty_interval": "Границы совпадают: зазора по высоте нет.",
    "no_levels_in_frame": f"В этой системе координат отметок нет. {_BODIES_ONLY}",
    "no_intermediate_levels": f"Между границами отметок в модели нет. {_BODIES_ONLY}",
    "slab_marks_only": "Между границами есть только собственные отметки плит, отметок этажей нет. "
    f"{_Z_ONLY} {_BODIES_ONLY}",
    "levels_confirmed": f"Между границами есть отметки этажей с плитами и вертикалями. {_Z_ONLY}",
    "levels_incomplete": "Отметки этажей между границами есть, но у каждой часть тел или высот "
    f"не подтверждена. {_Z_ONLY}",
    "levels_mixed": "Между границами есть и полные этажи, и этажи без части тел или высот. "
    f"{_Z_ONLY}",
}


class Slabs(TypedDict):
    count: int
    foundations: int
    repeated: int  # Часть площади посчитана на более раннем листе.
    tops_mm: list[int]
    thickness_mm: list[int]


class Verticals(TypedDict):
    count: int
    partial: int  # Часть сечения на другом листе или без высоты.
    height_mm: list[int] | None  # Наименьшая и наибольшая.
    notes: list[str]


class Level(TypedDict):
    view: str
    top_mm: int
    status: Status
    title: str | None
    floor: int | None
    floor_top_mm: int  # У slab_mark — отметка вида, к которому относится плита.
    sheet_accepted: bool
    slabs: Slabs
    verticals: Verticals | None  # null у slab_mark: вертикали стоят на отметке вида.
    height_gaps: list[dict[str, str | int | float | None]]
    issues: list[str]
    view_levels: (
        int  # Этажей вида в модели. Больше одного — `view_notes` общие для них.
    )
    view_notes: list[str]


class Explanation(TypedDict):
    frame: str
    bottom_mm: int
    top_mm: int
    code: str
    note: str
    levels: list[Level]
    boundary_levels: list[Level]


def _slabs(items: list[CadSheetSlabRead]) -> Slabs:
    return {
        "count": len(items),
        "foundations": sum(s.kind == "foundation" for s in items),
        "repeated": sum(bool(s.repeated_m2) for s in items),
        "tops_mm": sorted({s.top_mm for s in items}),
        "thickness_mm": sorted({s.thickness_mm for s in items}),
    }


def _verticals(items: list[CadSheetVerticalRead]) -> Verticals:
    heights = [v.height_mm for v in items]
    return {
        "count": len(items),
        "partial": sum(v.counted_share is not None for v in items),
        "height_mm": [min(heights), max(heights)] if heights else None,
        "notes": sorted({v.height_note for v in items if v.height_note}),
    }


def _issues(
    floor: CadSheetFloorRead, verticals: Verticals, notes: list[str]
) -> list[str]:
    found = {
        "no_slabs": not floor.slabs,
        "no_verticals": not verticals["count"],
        "height_gap": bool(floor.vertical_gaps or verticals["notes"]),
        "view_excluded": any(not n.startswith(_NOT_A_LOSS) for n in notes),
    }
    return [code for code, hit in found.items() if hit]


class LevelIndex:
    """Отметки одного тома по системам координат. Контуры не читаются, модель не меняется."""

    def __init__(self, model: CadSheetBuildingRead) -> None:
        views = {v.view: v for v in model.views}
        if len(views) != len(model.views):
            raise ValueError("Повтор ключа вида в группе")
        per_view = Counter(f.view for f in model.floors)
        rows: dict[str, list[Level]] = defaultdict(list)
        for floor in model.floors:
            view = views.get(floor.view)
            if view is None or view.frame != floor.frame:
                raise ValueError(
                    f"Вид {floor.view}: этаж не согласован со списком видов"
                )
            if floor.verticals is not None and floor.verticals not in model.verticals_m:
                raise ValueError(
                    f"Вид {floor.view}: нет набора вертикалей {floor.verticals}"
                )
            verticals = _verticals(
                model.verticals_m[floor.verticals] if floor.verticals else []
            )
            notes = model.excluded.get(floor.view, [])
            issues = _issues(floor, verticals, notes)
            level: Level = {
                "view": floor.view,
                "top_mm": floor.top_mm,
                "status": "incomplete" if issues else "confirmed",
                "title": view.title,
                "floor": floor.floor,
                "floor_top_mm": floor.top_mm,
                "sheet_accepted": view.sheet_accepted,
                "slabs": _slabs(floor.slabs),
                "verticals": verticals,
                "height_gaps": [gap.model_dump() for gap in floor.vertical_gaps],
                "issues": issues,
                "view_levels": per_view[floor.view],
                "view_notes": notes,
            }
            rows[floor.frame].append(level)
            for top in {s.top_mm for s in floor.slabs} - {floor.top_mm}:
                own: Level = {
                    **level,
                    "top_mm": top,
                    "status": "slab_mark",
                    "slabs": _slabs([s for s in floor.slabs if s.top_mm == top]),
                    "verticals": None,
                    "height_gaps": [],
                    "issues": [],
                }
                rows[floor.frame].append(own)
        for items in rows.values():
            items.sort(key=lambda r: (r["top_mm"], r["view"], r["status"]))
        self._rows = dict(rows)
        self._tops = {
            frame: [r["top_mm"] for r in items] for frame, items in rows.items()
        }

    def explain(self, frame: str, z0: int, z1: int) -> Explanation:
        """Отметки строго между `z0` и `z1`, мм; стоящие на самих границах — отдельно."""
        if frame not in ("building", "volume"):
            raise ValueError(f"Неизвестная система координат: {frame}")
        low, high = sorted((z0, z1))
        rows, tops = self._rows.get(frame, []), self._tops.get(frame, [])
        inside = rows[bisect_right(tops, low) : bisect_left(tops, high)]
        edges = [
            row
            for z in sorted({low, high})
            for row in rows[bisect_left(tops, z) : bisect_right(tops, z)]
        ]
        states = {row["status"] for row in inside} - {"slab_mark"}
        if low == high:
            code = "empty_interval"
        elif not rows:
            code = "no_levels_in_frame"
        elif not inside:
            code = "no_intermediate_levels"
        elif not states:
            code = "slab_marks_only"
        else:
            code = "levels_mixed" if len(states) > 1 else f"levels_{states.pop()}"
        return {
            "frame": frame,
            "bottom_mm": low,
            "top_mm": high,
            "code": code,
            "note": _NOTES[code],
            # Копия: правка ответа не должна портить индекс и модель.
            "levels": deepcopy(inside),
            "boundary_levels": deepcopy(edges),
        }
