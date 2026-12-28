"""Проверка варианта до плиты. Изменения применяются только к отдельной копии."""

from dataclasses import replace

from kr_height_recovery import HeightIndex
from kr_pair_check import clashes
from kr_support_trial import trial
from shapely import set_precision


def preview(rows, solids, prisms, profiles, targets):
    """Проверить все правки совместно до изменения локальных списков экспортёра."""
    if not isinstance(targets, dict) or not targets:
        raise ValueError("empty_targets")
    shapes = {
        r["gid"]: set_precision(p, 0) for r, p in zip(rows, profiles, strict=True)
    }
    index = {r["gid"]: i for i, r in enumerate(rows)}
    if (
        len(index) != len(rows)
        or len(solids) != len(rows)
        or not targets.keys() <= index.keys()
    ):
        raise ValueError("bad_selection")
    heights = HeightIndex(prisms)
    proposals = {}
    for gid, end in sorted(targets.items()):
        i = index[gid]
        if (
            i >= len(prisms)
            or prisms[i].slab
            or prisms[i].index != i
            or rows[i]["z1"] == end
        ):
            raise ValueError("invalid_target")
        row = rows[i]
        result = trial(rows, shapes, gid, end)
        if not result["ok"]:
            raise ValueError(result["code"])
        expected = heights.predict_existing(i)
        if (
            expected["height_mm"] != end - row["z0"]
            or expected["reason"] != "full_coverage"
        ):
            raise ValueError("unsupported_level")
        proposals[gid] = {**result, "from_mm": row["z1"], "to_mm": end}
    pairs = clashes(
        (r["gid"], shapes[r["gid"]], r["z0"], targets.get(r["gid"], r["z1"]))
        for r in rows
    )
    if any(a in targets or b in targets for a, b in pairs):
        raise ValueError("joint_clash")
    for gid, proof in proposals.items():
        i = index[gid]
        end = proof["to_mm"]
        s = solids[i]
        solids[i] = replace(
            s,
            z_top=end,
            props={
                **s.props,
                "Верх, мм": str(end),
                "Исходный верх, мм": str(proof["from_mm"]),
                "Статус": "Пробная высота до плиты. Не для ВОР.",
                "Приёмка": False,
            },
        )
        prisms[i] = replace(prisms[i], top=end)
        rows[i].update(
            z1=end,
            volume=shapes[gid].area * (end - rows[i]["z0"]) / 1e9,
            trial=True,
            ambiguous=True,
        )
    return proposals
