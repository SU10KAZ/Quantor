"""Проба высоты одной вертикали КР в локальной группе призм, размеры в мм."""

from collections.abc import Mapping, Sequence
from math import inf, isfinite
from typing import Literal, NamedTuple, TypedDict

from shapely import MultiPolygon, Polygon, union_all
from shapely.errors import ShapelyError

type Shape = Polygon | MultiPolygon
type Row = Mapping[str, object]
_SLABS = {"floor_slab", "foundation_slab"}


class TrialResult(TypedDict):
    ok: bool
    code: str
    accepted: Literal[False]
    top: list[str]
    base: list[str]
    blockers: list[str]
    lost: list[str]
    delta_m3: float


class _Body(NamedTuple):
    kind: str
    z0: float
    z1: float
    shape: Shape


def _level(value: object) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not isfinite(value)
    ):
        raise ValueError("invalid_level")
    return value


def _group(rows: Sequence[Row], shapes: Mapping[str, Shape]) -> dict[str, _Body]:
    if not isinstance(rows, Sequence) or not isinstance(shapes, Mapping):
        raise TypeError("invalid_group")
    bodies: dict[str, _Body] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise TypeError("invalid_row")
        key, kind = row.get("gid"), row.get("kind")
        if not isinstance(key, str) or not key.strip() or key in bodies:
            raise ValueError("invalid_gid")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("invalid_kind")
        lo, hi = _level(row.get("z0")), _level(row.get("z1"))
        if lo >= hi:
            raise ValueError("invalid_height")
        shape = shapes.get(key)
        if (
            not isinstance(shape, (Polygon, MultiPolygon))
            or not shape.is_valid
            or not 0 < shape.area < inf
        ):
            raise ValueError("invalid_profile")
        bodies[key] = _Body(kind, lo, hi, shape)
    if len(bodies) != len(shapes):
        raise ValueError("unmatched_profiles")
    return bodies


def trial(
    rows: Sequence[Row], shapes: Mapping[str, Shape], gid: str, target_mm: int
) -> TrialResult:
    """Проверить новый верх без изменения реестра. Даже успешная проба требует решения.

    Опоры — только плиты. Препятствием внутри новой призмы и контактом на
    прежнем верху может быть любое тело. Дельта относится к самой вертикали,
    включая заблокированные предложения.
    """
    if not isinstance(gid, str) or type(target_mm) is not int:
        raise ValueError("invalid_request")
    try:
        bodies = _group(rows, shapes)
        wall = bodies.get(gid)
        if wall is None or wall.kind not in {
            "vertical",
            "monolith_wall",
            "monolith_column",
            "monolith_pylon",
        }:
            raise ValueError("invalid_vertical")
        if target_mm <= wall.z0:
            raise ValueError("invalid_target")
        profile = wall.shape
        delta = profile.area * (target_mm - wall.z1) / 1e9
        if not isfinite(delta):
            raise ValueError("invalid_delta")

        top: list[str] = []
        base: list[str] = []
        blockers: list[str] = []
        lost: list[str] = []
        for key, body in bodies.items():
            if key == gid or body.z1 < wall.z0:
                continue
            old_contact = target_mm < wall.z1 and body.z0 == wall.z1
            if body.z0 > target_mm and not old_contact:
                continue
            # Общая внутренняя область в плане исключает касания линией и точкой.
            if not profile.relate_pattern(body.shape, "2********"):
                continue
            if old_contact:
                lost.append(key)
            elif body.z0 < target_mm and body.z1 > wall.z0:
                blockers.append(key)
            elif body.kind in _SLABS:
                if body.z0 == target_mm:
                    top.append(key)
                if body.z1 == wall.z0:
                    base.append(key)

        def covered(ids: list[str]) -> bool:
            if not ids:
                return False
            support = union_all([bodies[k].shape for k in ids])
            return bool(support.covers(profile))

        code = "ok"
        if blockers:
            code = "blocked"
        elif lost:
            code = "lost_contact"
        elif not covered(base):
            code = "base_incomplete"
        elif not covered(top):
            code = "top_incomplete"
        return TrialResult(
            ok=code == "ok",
            code=code,
            accepted=False,
            top=sorted(top),
            base=sorted(base),
            blockers=sorted(blockers),
            lost=sorted(lost),
            delta_m3=delta,
        )
    except (ShapelyError, OverflowError) as exc:
        raise ValueError("invalid_geometry") from exc
