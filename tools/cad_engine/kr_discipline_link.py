"""Предложение привязать план АР к одному этажу одной группы КР.

Группу определяет только сетка осей, отметка лишь выбирает этаж внутри неё:
совпавшая высота не снимает спор групп. Отметки сравниваются точно, без допуска.
linked означает полный набор доказательств, решение остаётся за инженером.
"""

from kr_grid_fit import fit
from kr_model_checks import proposals

# Посадка есть, но противоречива: такую группу нельзя считать исключённой.
_UNRESOLVED = {"ambiguous_rotation", "order_conflict"}


def _named(value) -> bool:
    return type(value) is str and bool(value.strip())


def _usable(grid) -> bool:
    """Сетка садится сама на себя: формат верен, по три разные марки на сторону."""
    return fit(grid, grid)["ok"]


def _open(check: dict) -> bool:
    """Группа не подошла, но и не опровергнута."""
    if check["code"] == "insufficient_common":
        return min(check["common"]) > 0
    return check["code"] in _UNRESOLVED


def _input_code(source: dict, targets: list[dict]) -> str | None:
    if not _named(source.get("project")):
        return "no_project"
    if not targets:
        return "no_targets"
    if any(t.get("project") != source["project"] for t in targets):
        return "other_project"
    names = [t.get("group") for t in targets]
    if not all(map(_named, names)):
        return "invalid_group"
    return "duplicate_group" if len(set(names)) < len(names) else None


def _level_code(source: dict, levels) -> str:
    level = source.get("level_mm")
    if level is None:
        return "no_level"
    if type(level) is not int:
        return "invalid_level"
    if source.get("confirmed_level") is not True:
        return "unconfirmed_level"
    if not isinstance(levels, list) or not levels:
        return "no_group_levels"
    if any(type(v) is not int for v in levels):
        return "invalid_group_levels"
    return "candidate" if level in levels else "level_absent"


def link(source: dict, targets: list[dict]) -> dict:
    """targets — все группы КР проекта: полноту самого списка проверить нельзя."""
    level = source.get("level_mm")
    confirmed = source.get("confirmed_level") is True and type(level) is int
    result = {
        "code": _input_code(source, targets),
        "group": None,
        "level_mm": level if confirmed else None,
        "evidence": None,
        "linked": False,
        "accepted": False,
    }
    if result["code"]:
        return result

    grid = source.get("grid")
    rows = {t["group"]: t for t in targets}
    grids = {name: t.get("grid") for name, t in rows.items()}
    scale = source.get("confirmed_scale") is True
    evidence = proposals(grid, grids, confirmed_scale=scale)
    result["evidence"] = evidence
    if not scale:
        result["code"] = evidence["code"]
    elif not _usable(grid):
        result["code"] = "incomplete_source_grid"
    elif not all(map(_usable, grids.values())) or any(
        map(_open, evidence["checks"].values())
    ):
        result["code"] = "incomplete_search"
    elif evidence["code"] != "candidate":
        result["code"] = evidence["code"]
    else:
        result["group"] = evidence["matches"][0]
        levels = rows[result["group"]].get("levels_mm")
        result["code"] = _level_code(source, levels)
        result["linked"] = result["code"] == "candidate"
    return result
