"""Объяснение нижней и верхней граней КР без изменения тел. Размеры в мм."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from typing import Literal, TypedDict

from kr_ifc_audit_contacts import Prism
from shapely import STRtree, union_all
from shapely.geometry.base import BaseGeometry

Code = Literal[
    "boundary", "embedded", "clearance", "no_projection", "unknown", "contact"
]


class Explanation(TypedDict):
    code: Code
    gap_mm: int | None
    neighbors: list[int]
    coverage: float


def _empty(code: Code) -> Explanation:
    return {"code": code, "gap_mm": None, "neighbors": [], "coverage": 0.0}


class _Frame:
    def __init__(self, items: list[Prism]) -> None:
        self.items = items
        self.tree = STRtree([p.polygon for p in items])
        self.low = min(p.bottom for p in items)
        self.high = max(p.top for p in items)

    def candidates(
        self, p: Prism, bottom: bool, z: int
    ) -> Iterator[tuple[Code, int | None, list[Prism]]]:
        contacts: list[Prism] = []
        embedded: list[Prism] = []
        gaps: dict[int, list[Prism]] = defaultdict(list)
        for pos in self.tree.query(p.polygon):
            q = self.items[int(pos)]
            # Сосед должен продолжаться снаружи проверяемой грани.
            if (bottom and q.bottom >= z) or (not bottom and q.top <= z):
                continue
            dz = z - q.top if bottom else q.bottom - z
            if dz == 0:
                contacts.append(q)
            elif dz < 0:
                embedded.append(q)
            else:
                gaps[dz].append(q)

        yield "contact", None, contacts
        yield "embedded", None, embedded
        for gap in sorted(gaps):
            yield "clearance", gap, gaps[gap]


class SpatialIndex:
    """Индекс одного тома. Поиск по Prism.index внутри его системы координат."""

    def __init__(self, prisms: list[Prism]) -> None:
        self._by_index = {p.index: p for p in prisms}
        if len(self._by_index) != len(prisms):
            raise ValueError("Индексы призм должны быть уникальны")
        groups: dict[str, list[Prism]] = defaultdict(list)
        for p in prisms:
            groups[p.frame].append(p)
        self._frames = {key: _Frame(items) for key, items in groups.items()}

    def explain(self, index: int, side: str) -> Explanation:
        """coverage — доля площади грани по объединению подтверждённых соседей."""
        if side not in ("bottom", "top"):
            raise ValueError("Ожидается bottom или top")
        p = self._by_index[index]
        if not p.usable:
            return _empty("unknown")
        frame = self._frames[p.frame]
        bottom = side == "bottom"
        z = p.bottom if bottom else p.top
        if z == (frame.low if bottom else frame.high):
            return _empty("boundary")

        for code, gap, candidates in frame.candidates(p, bottom, z):
            pieces: list[BaseGeometry] = []
            neighbors: list[int] = []
            uncertain = False
            for q in sorted(candidates, key=lambda item: item.index):
                shape = q.polygon if q.usable else q.polygon.envelope
                common = p.polygon.intersection(shape)
                if common.area <= 0:
                    continue
                if not q.usable:
                    uncertain = True
                    continue
                neighbors.append(q.index)
                pieces.append(common)
            if pieces:
                covered = pieces[0] if len(pieces) == 1 else union_all(pieces)
                return {
                    "code": code,
                    "gap_mm": gap,
                    "neighbors": neighbors,
                    "coverage": min(1.0, covered.area / p.polygon.area),
                }
            # Габарит не доказывает примыкание, но может скрывать ближнее тело.
            if uncertain:
                return _empty("unknown")
        return _empty("no_projection")
