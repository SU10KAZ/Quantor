"""Черновые вертикали КР между соседними плитами одной привязанной группы, мм."""

from dataclasses import dataclass

from shapely import MultiPolygon, Polygon, STRtree, union_all
from shapely.geometry.base import BaseGeometry

type Profile = Polygon | MultiPolygon


@dataclass(frozen=True)
class Layer:
    gid: str
    view: str
    kind: str
    z0: int
    z1: int
    shape: Profile


@dataclass(frozen=True)
class Proposal:
    z0: int
    z1: int
    shape: Polygon
    evidence: dict[str, object]


def _contact(profile: Polygon, layers: list[Layer]) -> BaseGeometry:
    return union_all([layer.shape for layer in layers]).intersection(profile)


class UprightIndex:
    """Слои, этажи и виды передаются в границах одной группы и одной системы осей."""

    def __init__(self, layers: list[Layer], floors: dict[str, int]) -> None:
        self.layers = tuple(layers)
        self.floors = dict(floors)
        if any(
            x.z0 >= x.z1 or not x.shape.is_valid or x.shape.is_empty for x in layers
        ):
            raise ValueError("Недопустимый слой группы")
        self.tree = STRtree([x.shape for x in layers])

    def propose(
        self,
        view: str,
        z0: int,
        shape: Profile,
        *,
        reason: str,
        above: str,
        candidate_mm: int | None,
    ) -> Proposal | None:
        """Подтвердить высоту между плитами и оставить только общее сечение."""
        if (
            view not in self.floors
            or not isinstance(shape, Polygon)
            or not shape.is_valid
            or shape.is_empty
            or shape.interiors
            or not above
        ):
            return None
        near = [
            self.layers[i]
            for i in self.tree.query(shape)
            if self.layers[i].z1 >= z0
            and self.layers[i].shape.relate_pattern(shape, "2********")
        ]
        lower = [x for x in near if x.z1 == z0]
        if not lower or any(x.kind != "floor_slab" or x.view != view for x in lower):
            return None
        z1 = min((x.z0 for x in near if x.z1 > z0), default=z0)
        if z1 <= z0:
            return None
        upper = [x for x in near if x.z0 == z1]
        target = upper[0].view
        floor = self.floors[view]
        # Между первым подземным этажом и первым надземным нет этажа 0.
        expected = 1 if floor == -1 else floor + 1
        if (
            not floor
            or self.floors.get(target) != expected
            or any(x.kind != "floor_slab" or x.view != target for x in upper)
            or (candidate_mm is not None and candidate_mm != z1 - z0)
        ):
            return None
        peers: list[str] = []
        if reason == "sheet_without_masks":
            if candidate_mm is None:
                return None
        elif reason == "above_thickness_unknown" and above == target:
            peers = sorted(
                {
                    x.gid
                    for x in self.layers
                    if x.kind == "vertical"
                    and x.view == view
                    and (x.z0, x.z1) == (z0, z1)
                }
            )
            if len(peers) < 2:
                return None
        else:
            return None

        # Срезаем лишь узкий краевой остаток. Разрыв и отверстие не замазываем.
        base, roof = _contact(shape, lower), _contact(shape, upper)
        common = base.intersection(roof)
        if (
            not isinstance(common, Polygon)
            or not common.is_valid
            or common.interiors
            or common.area < 0.98 * shape.area
            or not common.buffer(5).covers(shape)
        ):
            return None
        return Proposal(
            z0,
            z1,
            common,
            {
                "reason": reason,
                "above": above,
                "candidate_mm": candidate_mm,
                "floor": floor,
                "next_floor": expected,
                "upper_view": target,
                "lower_slabs": sorted({x.gid for x in lower}),
                "upper_slabs": sorted({x.gid for x in upper}),
                "peers": peers,
                "retained": common.area / shape.area,
                "accepted": False,
            },
        )
