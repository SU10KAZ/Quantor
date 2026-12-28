"""Замечания по стыкам, собранные в узлы для навигации. Только группировка, не приёмка.

Замечания попадают в один узел, если у них есть общее тело: своё (`gid`) или соседнее
(`neighbors`), в том числе через цепочку других замечаний. Группы не смешиваются, даже
если GlobalId совпал. Общий вид или код замечания узел не образует.

`hub` — тело, которое встречается в наибольшем числе разных замечаний узла. Это место,
с которого удобно начать просмотр, а не причина ошибки.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence

_TEXT_FIELDS = ("id", "group", "gid", "code", "view")


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"bad_{field}")
    return value


def _checked(items: object) -> list[tuple[dict[str, str], set[str]]]:
    """Поля замечания и множество его тел: своё и соседние, без повторов."""
    if isinstance(items, (str, bytes)) or not isinstance(items, Sequence):
        raise ValueError("bad_items")  # noqa: TRY004 — единая ошибка входных данных
    rows, seen = [], set()
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("bad_item")  # noqa: TRY004 — единая ошибка входных данных
        row = {field: _text(item.get(field), field) for field in _TEXT_FIELDS}
        neighbors = item.get("neighbors")
        if not isinstance(neighbors, (list, tuple)):
            raise ValueError("bad_neighbors")  # noqa: TRY004 — единая ошибка входных данных
        if row["id"] in seen:
            raise ValueError("duplicate_id")
        seen.add(row["id"])
        rows.append(
            (row, {row["gid"], *(_text(gid, "neighbors") for gid in neighbors)})
        )
    return rows


def _find(parent: list[int], index: int) -> int:
    while parent[index] != index:
        parent[index] = parent[parent[index]]
        index = parent[index]
    return index


def _join(parent: list[int], size: list[int], a: int, b: int) -> None:
    a, b = _find(parent, a), _find(parent, b)
    if a == b:
        return
    if size[a] < size[b]:
        a, b = b, a
    parent[b] = a
    size[a] += size[b]


def components(items: Sequence[Mapping[str, object]]) -> list[dict]:
    """Узлы замечаний. Порядок и состав не зависят от порядка входа; вход не меняется."""
    rows = _checked(items)
    parent, size = list(range(len(rows))), [1] * len(rows)
    first: dict[tuple[str, str], int] = {}
    for index, (row, bodies) in enumerate(rows):
        for gid in bodies:
            _join(parent, size, first.setdefault((row["group"], gid), index), index)

    members: dict[int, list[int]] = defaultdict(list)
    for index in range(len(rows)):
        members[_find(parent, index)].append(index)

    result = []
    for indexes in members.values():
        found = [rows[index] for index in indexes]
        usage = Counter(gid for _, bodies in found for gid in bodies)
        codes = Counter(row["code"] for row, _ in found)
        result.append(
            {
                "group": found[0][0]["group"],
                "ids": sorted(row["id"] for row, _ in found),
                "gids": sorted(usage),
                "views": sorted({row["view"] for row, _ in found}),
                "hub": min(usage, key=lambda gid: (-usage[gid], gid)),
                "counts": dict(sorted(codes.items())),
                "accepted": False,
            }
        )
    return sorted(result, key=lambda node: (node["group"], node["ids"][0]))
