"""Проверка пропуска опоры по двум одинаковым маскам через плиту, мм.

Только вариант для сравнения. Частичное примыкание верхнего плана
не является основанием снимать замечание или менять рабочую модель.
"""

from collections.abc import Iterable, Mapping
from typing import NotRequired, TypedDict

from kr_edge_joint import LIMIT_MM, Shape, edge_joint
from shapely import Polygon, union_all


class _Body(TypedDict):
    gid: str
    view: str
    tag: str
    kind: str
    z0: int
    z1: int


class _Mask(TypedDict):
    key: str
    kind: str
    shape: Shape


class _Issue(_Body):
    id: str
    linked: str
    side: str
    type: str
    group: str
    revision: str
    sha: str
    masks: str


class _Patch(TypedDict):
    view: str
    tag: str
    kind: str
    shape: Shape
    z0: int
    z1: int
    basis: str
    storey: NotRequired[int]
    mate: str
    previous: str
    accepted: bool


class _Fact(TypedDict):
    reason: str
    note: str
    tags: list[str]
    accepted: bool


_Rows = Mapping[str, _Body]
_Shapes = Mapping[str, Shape]
_Views = Mapping[str, Mapping[str, _Mask]]
_Residuals = Mapping[str, float]


def _overlap(a: Shape, b: Shape) -> bool:
    return a.relate_pattern(b, "2********")


def _trial(
    r: _Issue, rows: _Rows, sh: _Shapes, maps: _Views, seat: _Residuals
) -> tuple[list[_Patch], str, str]:
    i = r["gid"]
    a = rows[i]
    p = sh[i]
    if not r["linked"]:
        return (
            [],
            "no_projection",
            f"Проверьте проекцию {a['tag']} на фундамент под отметкой {a['z0']} мм.",
        )
    b = rows[r["linked"].split(",")[0]]
    v = b["view"]
    z, h = b["z1"], a["z0"]
    if (
        not b["kind"].endswith("slab")
        or z >= h
        or a["tag"] != r["tag"]
        or a["view"] != r["view"]
        or a["z0"] != r["z0"]
        or a["z1"] != r["z1"]
    ):
        return [], "wrong_level", "Уточните отметки и вид плиты под вертикалью."
    lower = [
        e
        for e in maps.get(v, {}).values()
        if e["kind"] in {"vertical", "monolith_wall", "monolith_column"}
        and _overlap(e["shape"], p)
    ]
    base = sh[b["gid"]]
    if not lower:
        share = p.intersection(base).area / p.area
        return (
            [],
            "no_mask",
            f"На виде {v} нет маски опоры в проекции. Покрытие плитой {b['tag']} на {z} мм — {share:.1%}. Сверьте разрез.",
        )
    if len(lower) != 1:
        share = union_all([e["shape"] for e in lower]).intersection(p).area / p.area
        return (
            [],
            "multiple_masks",
            f"Сверьте переход на виде {v} по разрезу. Под сечением {len(lower)} масок, вместе закрывают {share:.1%}.",
        )
    (e,) = lower
    k = e["key"]
    s = e["shape"]
    prefix = f"{v}:{k}"
    if any(w["tag"].startswith(prefix + ":") for w in rows.values()):
        zones = [
            w["key"]
            for w in maps[v].values()
            if "zone" in w["kind"] and _overlap(w["shape"], p.difference(s))
        ]
        label = (
            " Сверьте местную отметку зоны " + ", ".join(zones) + "."
            if zones
            else " Сверьте грани на разрезе."
        )
        return (
            [],
            "existing",
            f"Опора {prefix} уже есть. Маска закрывает {p.intersection(s).area / p.area:.2%}."
            + label,
        )
    upper = maps.get(a["view"], {}).get(a["tag"].split(":")[1])
    if (
        a["kind"] != "vertical"
        or e["kind"] != "vertical"
        or not upper
        or not upper["shape"].equals(p)
    ):
        return [], "upper_mask", f"Сверьте исходную маску {a['tag']} с видом {v}."
    previous = [
        j
        for j, t in rows.items()
        if t["kind"] == "vertical" and t["z1"] == b["z0"] and _overlap(sh[j], s)
    ]
    if len(previous) != 1 or not sh[previous[0]].equals(s):
        return (
            [],
            "no_repeat",
            f"Проверьте продолжение {prefix} под плитой на отметке {b['z0']} мм.",
        )
    j = previous[0]
    prev = rows[j]
    original = maps.get(prev["view"], {}).get(prev["tag"].split(":")[1])
    if not original or not original["shape"].equals(s) or prev["view"] == v:
        return [], "different_mask", f"Сверьте маску {prev['tag']} с {prefix}."
    # Сходство с верхним планом только отбирает вариант для просмотра.
    # Геометрия нижнего плана остаётся неизменной.
    if (
        not all(
            isinstance(t, Polygon) and t.is_valid and not t.interiors and t.area > 0
            for t in (p, s)
        )
        or s.hausdorff_distance(p) > LIMIT_MM
        or s.intersection(p).area < 0.98 * max(s.area, p.area)
    ):
        return [], "offset", f"Проверьте смещение сечения от {prefix} до {a['tag']}."
    deck = [
        m
        for m, t in rows.items()
        if t["view"] == a["view"]
        and t["kind"] == "floor_slab"
        and t["z1"] == h
        and _overlap(sh[m], s)
    ]
    if (
        len(deck) != 1
        or not z < (mid := rows[deck[0]]["z0"]) < h
        or sum(
            t["view"] == v
            and t["kind"] == "vertical"
            and t["z0"] == z
            and t["z1"] == mid
            for t in rows.values()
        )
        < 2
    ):
        return (
            [],
            "ambiguous_level",
            f"Уточните низ плиты на виде {a['view']} над {prefix}.",
        )
    slab = sh[deck[0]]
    cap = s.difference(slab)
    if (
        not isinstance(cap, Polygon)
        or cap.interiors
        or cap.minimum_clearance < 0.01
        or cap.area < 0.98 * s.area
        or not slab.union(cap).covers(s)
        or not _overlap(cap, p)
    ):
        return [], "bad_cap", f"Сверьте кромку плиты над {prefix}."
    batch: list[_Patch] = []

    def add(shape: Shape, start: int, end: int, suffix: str, basis: str) -> None:
        batch.append(
            {
                "view": v,
                "tag": prefix + ":" + suffix,
                "kind": "vertical",
                "shape": shape,
                "z0": start,
                "z1": end,
                "basis": basis,
                "mate": i,
                "previous": j,
                "accepted": False,
            }
        )

        if basis == "cap":
            batch[-1]["storey"] = z

    if not base.covers(s):
        joint = edge_joint(sh[j], s, base, residual_mm=seat[prev["view"]] + seat[v])
        gap = joint["infill"]
        if gap is None or not base.union(gap).covers(s) or not s.covers(gap):
            return [], "open_base", f"Проверьте свес {prefix} у плиты {b['tag']}."
        add(gap, b["z0"], z, "edge", "cap")
    add(s, z, mid, "seat", "seat")
    add(cap, mid, h, "cap", "cap")
    for patch in batch:
        if any(
            t["z0"] < patch["z1"]
            and t["z1"] > patch["z0"]
            and _overlap(sh[m], patch["shape"])
            for m, t in rows.items()
        ):
            return [], "clash", f"Проверьте соседние тела у {prefix}."
    share = slab.union(cap).intersection(p).area / p.area
    return (
        batch,
        "trial",
        f"Вариант по совпавшим маскам {prev['tag']} и {prefix}. Контакт сверху {share:.2%}. Проверьте кромку по разрезу.",
    )


def trials(
    meta: Mapping[str, object],
    rows: _Rows,
    sh: _Shapes,
    maps: _Views,
    seat: _Residuals,
    issues: Iterable[_Issue],
) -> tuple[list[_Patch], dict[str, _Fact]]:
    """Одна группа и ревизия. Возвращает отдельный вариант и пояснения по замечаниям."""
    if meta["accepted"] is not False or meta.get("engineer_accepted"):
        raise ValueError("draft_required")
    result: list[_Patch] = []
    facts: dict[str, _Fact] = {}
    for r in issues:
        if r.get("side") != "bottom" or r["type"] not in {"clearance", "no_projection"}:
            continue
        if (
            r["group"] != meta["group"]
            or r["revision"] != meta["revision_id"]
            or r["sha"] != meta["source_sha256"]
            or r["masks"] != meta["masks_sha256"]
        ):
            raise ValueError("different_revision")
        batch, reason, note = _trial(r, rows, sh, maps, seat)
        if any(
            w["tag"] == t["tag"]
            or (
                w["z0"] < t["z1"]
                and w["z1"] > t["z0"]
                and _overlap(w["shape"], t["shape"])
            )
            for w in batch
            for t in result
        ):
            raise ValueError("conflicting_trials")
        result.extend(batch)
        facts[r["id"]] = {
            "reason": reason,
            "note": note,
            "tags": [w["tag"] for w in batch],
            "accepted": False,
        }
    return result, facts
