"""Дополнительные проверки реестра. Доказательства не меняют геометрию."""

from kr_section_chain import chain
from kr_section_pages import SectionBook


def sections(
    rows: list[dict], book: SectionBook, source_sha256: str, plans: set[int]
) -> list[dict]:
    """Проверяем фактические границы тел, включая участки с перепадом."""
    if book.source_sha256 != source_sha256:
        raise ValueError("Разрезы из другой ревизии")
    levels = {r[k] for r in rows for k in ("z0", "z1")}
    pages = book.candidates(levels, plans)
    result = []
    for r in rows:
        if r["kind"] not in ("foundation_slab", "floor_slab"):
            continue
        low, high = r["z0"], r["z1"]
        checks = [
            dict(page=s.page, **chain(s.labels, low, high))
            for s in pages
            if low in s.labels and high in s.labels
        ]
        matches = [e["page"] for e in checks if e["ok"]]
        ambiguous = any(e["code"].startswith("ambiguous") for e in checks)
        if ambiguous or len(matches) > 1:
            code = "ambiguous"
        elif matches:
            code = "candidate"
        elif checks:
            code = "unsupported"
        else:
            code = "pair_absent" if pages else "no_section"
        result.append(
            {
                "gid": r["gid"],
                "tag": r["tag"],
                "z0": low,
                "z1": high,
                "code": code,
                "checks": checks,
                "accepted": False,
            }
        )
    return result


def storey_chains(
    rows: list[dict], book: SectionBook, source_sha256: str, plans: set[int]
) -> list[dict]:
    """Шаг между соседними верхами плит. Не доказывает толщину или опирание."""
    if book.source_sha256 != source_sha256:
        raise ValueError("Разрезы из другой ревизии")
    from itertools import pairwise

    levels = sorted(
        {r["z1"] for r in rows if r["kind"] in ("floor_slab", "foundation_slab")}
    )
    pages = book.candidates(set(levels), plans)
    result = []
    for lo, hi in pairwise(levels):
        checks = [
            dict(page=s.page, **chain(s.labels, lo, hi))
            for s in pages
            if lo in s.labels and hi in s.labels
        ]
        matches = [e for e in checks if e["ok"]]
        unique = len(matches) == 1 and not any(
            e["code"].startswith("ambiguous") for e in checks
        )
        result.append(
            {
                "low": lo,
                "high": hi,
                "candidate": unique,
                "checks": checks,
                "accepted": False,
            }
        )
    return result


def local_grid(view):
    """Собственные марки без замены похожих букв. Только декартова сетка после снятия наклона."""
    from app.services.cad_sheet_axes import Seat

    position = Seat(view.upright, (0, 0))
    grid = {"x": {}, "y": {}}
    for line in view.marks.values():
        nx, ny = position.line(line).n
        if abs(nx) < 1e-8 and abs(abs(ny) - 1) < 1e-8:
            side, coord = "y", line.d / ny
        elif abs(ny) < 1e-8 and abs(abs(nx) - 1) < 1e-8:
            side, coord = "x", line.d / nx
        else:
            return None
        if line.source in grid[side]:
            return None
        grid[side][line.source] = coord
    return grid


def proposals(source, targets: dict, *, confirmed_scale: bool):
    """Сравниваем со всеми опорами из одной выборки, фиксируем конкурирующие варианты."""
    from kr_grid_fit import fit

    if confirmed_scale is not True:
        return {
            "code": "unconfirmed_scale",
            "matches": [],
            "checks": {},
            "accepted": False,
        }
    checks = {k: fit(source, v) for k, v in sorted(targets.items())}
    matches = [name for name, r in checks.items() if r["ok"]]
    code = "no_fit"
    if matches:
        code = "ambiguous_group" if len(matches) > 1 else "candidate"
        if any(c["code"] == "invalid_grid" for c in checks.values()):
            code = "incomplete_search"
    return {"code": code, "matches": matches, "checks": checks, "accepted": False}
