"""Строгие повторы зазоров КР. Все расстояния в мм, приёмки и правки тел нет."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from itertools import pairwise
from math import isfinite
from typing import Literal, NamedTuple, TypedDict


class _Pattern(NamedTuple):
    group: str
    view: str
    views: tuple[str, ...]
    side: str
    gap: int


class _Face(NamedTuple):
    id: str
    gid: str
    pattern: _Pattern
    z: int
    height: int
    center: tuple[float, float]
    neighbors: tuple[str, ...]


class Regularity(TypedDict):
    first_mm: int
    last_mm: int
    step_mm: int
    level_count: int
    centers_per_level: int


class Run(TypedDict):
    ids: list[str]
    accepted: Literal[False]
    code: str
    group: str
    view: str
    views: list[str]
    side: str
    z_mm: int
    gap_mm: int
    neighbor_z_mm: int
    gids: list[str]
    neighbors: list[str]
    regularity: Regularity | None


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Ожидался непустой идентификатор")
    return value


def _names(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("Ожидался список идентификаторов")  # noqa: TRY004 — единая ошибка входных данных
    return tuple(sorted({_text(v) for v in value}))


def _coordinate(value: object) -> float:
    if type(value) is int or (type(value) is float and isfinite(value)):
        return value
    raise ValueError("Некорректная координата центра")


def _face(item: Mapping[str, object]) -> _Face:
    side = item.get("side")
    z0, z1, gap = item.get("z0"), item.get("z1"), item.get("gap")
    if side not in ("bottom", "top"):
        raise ValueError("Ожидается bottom или top")
    if type(z0) is not int or type(z1) is not int or z0 >= z1:
        raise ValueError("Некорректные границы тела")
    if type(gap) is not int or gap <= 0:
        raise ValueError("Ожидался положительный целый зазор")
    return _Face(
        _text(item.get("id")),
        _text(item.get("gid")),
        _Pattern(
            _text(item.get("group")),
            _text(item.get("view")),
            _names(item.get("views")),
            side,
            gap,
        ),
        z0 if side == "bottom" else z1,
        z1 - z0,
        (_coordinate(item.get("x")), _coordinate(item.get("y"))),
        _names(item.get("neighbors")),
    )


def _regularity(levels: dict[int, list[_Face]]) -> Regularity | None:
    """Проверяем весь ряд, без подбора удобного подмножества отметок."""
    if len(levels) < 3:
        return None
    marks = sorted(levels)
    step = marks[1] - marks[0]
    if any(b - a != step for a, b in pairwise(marks)):
        return None

    first = levels[marks[0]]
    layout = {f.center: f.height for f in first}
    if max(layout.values()) + first[0].pattern.gap > step:
        return None
    seen: set[str] = set()
    for faces in levels.values():
        if {f.center: f.height for f in faces} != layout:
            return None
        # Одна плита может быть общей для нескольких тел только на одной отметке.
        neighbors = {gid for f in faces for gid in f.neighbors}
        if seen & neighbors:
            return None
        seen.update(neighbors)
    return Regularity(
        first_mm=marks[0],
        last_mm=marks[-1],
        step_mm=step,
        level_count=len(marks),
        centers_per_level=len(layout),
    )


def _run(faces: list[_Face], code: str, regularity: Regularity | None = None) -> Run:
    z, pattern = faces[0].z, faces[0].pattern
    return Run(
        ids=sorted(f.id for f in faces),
        accepted=False,
        code=code,
        group=pattern.group,
        view=pattern.view,
        views=list(pattern.views),
        side=pattern.side,
        z_mm=z,
        gap_mm=pattern.gap,
        neighbor_z_mm=z - pattern.gap if pattern.side == "bottom" else z + pattern.gap,
        gids=sorted(f.gid for f in faces),
        neighbors=sorted({gid for f in faces for gid in f.neighbors}),
        regularity=regularity.copy() if regularity else None,
    )


def runs(items: Sequence[Mapping[str, object]]) -> list[Run]:
    """Разбить зазоры по точной отметке грани. Регулярность не объединяет уровни.

    Один id с разными данными — ошибка. Разные id одной грани или одного центра
    на отметке остаются поодиночке и не могут подтвердить периодичность ряда.
    """
    unique: dict[str, _Face] = {}
    for item in items:
        face = _face(item)
        if unique.setdefault(face.id, face) != face:
            raise ValueError("Противоречивые данные одного id")

    counts = Counter((f.pattern.group, f.gid, f.pattern.side) for f in unique.values())
    groups: dict[_Pattern, dict[int, list[_Face]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for face in unique.values():
        groups[face.pattern][face.z].append(face)

    result: list[Run] = []
    for pattern, levels in groups.items():
        clean: dict[int, list[_Face]] = defaultdict(list)
        complete = True
        for z, faces in levels.items():
            centers = Counter(f.center for f in faces)
            for f in faces:
                if (
                    counts[pattern.group, f.gid, pattern.side] > 1
                    or centers[f.center] > 1
                ):
                    result.append(_run([f], "ambiguous_face"))
                elif not pattern.views or not f.neighbors or f.gid in f.neighbors:
                    result.append(_run([f], "unverified_neighbors"))
                else:
                    clean[z].append(f)
                    continue
                complete = False
        regularity = _regularity(clean) if complete else None
        for faces in clean.values():
            code = "repeated_gap" if len(faces) > 1 else "single_gap"
            result.append(_run(faces, code, regularity))
    return sorted(result, key=lambda r: (r["group"], r["view"], r["z_mm"], r["ids"]))
