"""Последний барьер повторного импорта КР: прежние тела целы, новые — не повтор и не подмена.

Вход — строки kr_review_files.read_group до и после, в одних осях. Общий объём не
сравнивается: прибавка не оплачивает потерю. Контакты и соответствие чертежу проверяются
отдельно, поэтому accepted всегда False.
"""

from collections import defaultdict
from collections.abc import Iterable
from typing import Final, TypedDict

from kr_revision_diff import Body, compare

# "vertical" и неизвестные виды не входят: тип нового тела не определён.
FAMILIES: Final = {
    "floor_slab": "slab",
    "foundation_slab": "slab",
    "slab_thickening": "slab",
    "capital": "slab",
    "beam": "beam",
    "monolith_wall": "wall",
    "monolith_column": "column",
    "monolith_pylon": "column",
}
# Допуск, с которым read_group сверяет объём строки с профилем IFC.
_READ_M3: Final = 1e-7


class Delta(TypedDict):
    ok: bool
    code: str
    kept: list[str]
    added: list[str]
    lost: list[str]
    changed: list[str]
    accepted: bool


def _result(
    code: str,
    *,
    ok: bool = False,
    kept: Iterable[str] = (),
    added: Iterable[str] = (),
    lost: Iterable[str] = (),
    changed: Iterable[str] = (),
) -> Delta:
    return {
        "ok": ok,
        "code": code,
        "kept": list(kept),
        "added": list(added),
        "lost": list(lost),
        "changed": list(changed),
        "accepted": False,
    }


def _place(body: Body) -> tuple[str, float, float]:
    return body["shape_sha256"], body["z0"], body["z1"]


def _overlap(a: Body, b: Body) -> bool:
    return min(a["z1"], b["z1"]) > max(a["z0"], b["z0"])


def _same_area(a: Body, b: Body) -> bool:
    """У одного профиля объёмы относятся как высоты."""
    ratio = (b["z1"] - b["z0"]) / (a["z1"] - a["z0"])
    return abs(a["volume"] * ratio - b["volume"]) <= _READ_M3 * (ratio + 1)


def _added_code(new: dict[str, Body], added: list[str]) -> str | None:
    """Причина отказа новым телам. Повторы, бывшие до импорта, сюда не относятся."""
    shapes: defaultdict[str, list[Body]] = defaultdict(list)
    sources: defaultdict[tuple[str, str], list[Body]] = defaultdict(list)
    for body in new.values():
        shapes[body["shape_sha256"]].append(body)
        sources[body["view"], body["tag"]].append(body)

    for gid in added:
        body = new[gid]
        if body["kind"] not in FAMILIES:
            return "unknown_kind"
        if body["volume"] <= _READ_M3:
            return "degenerate_body"
        twins = [b for b in shapes[body["shape_sha256"]] if b["gid"] != gid]
        if not all(_same_area(body, b) for b in twins):
            return "shape_volume_mismatch"
        # Вид не важен: балка на месте стены с тем же профилем — тоже повтор.
        if any(_overlap(body, b) for b in twins):
            return "duplicate_body"
        # Одна маска на разных этажах законна, на одной высоте — нет.
        same_mask = sources[body["view"], body["tag"]]
        if any(b["gid"] != gid and _overlap(body, b) for b in same_mask):
            return "duplicate_source"
    return None


def audit(before: list[dict], after: list[dict]) -> Delta:
    """Сравнение по gid. Негодные строки — отказ с кодом и пустыми списками.

    ok=True: added (есть новые тела) или unchanged (набор прежний).
    """
    if not isinstance(before, list) or not isinstance(after, list):
        return _result("bad_rows")
    try:
        rows = compare(before, after)["rows"]
    except (TypeError, ValueError) as error:
        return _result(str(error).partition(" ")[0] or "bad_rows")

    old = {r["gid"]: r["before"] for r in rows if r["before"] is not None}
    new = {r["gid"]: r["after"] for r in rows if r["after"] is not None}
    kept = [r["gid"] for r in rows if r["code"] == "unchanged"]
    added = [gid for gid in new if gid not in old]
    lost = [gid for gid in old if gid not in new]
    changed = [r["gid"] for r in rows if r["changes"]]

    def done(code: str, *, ok: bool = False) -> Delta:
        return _result(code, ok=ok, kept=kept, added=added, lost=lost, changed=changed)

    if lost:
        # То же тело под новым gid: связь с прежней маской потеряна.
        places = {_place(new[gid]) for gid in added}
        moved = all(_place(old[gid]) in places for gid in lost)
        return done("identity_changed" if moved else "lost")
    if changed:
        return done("changed")
    if not new:
        return done("no_bodies")
    if code := _added_code(new, added):
        return done(code)
    return done("added" if added else "unchanged", ok=True)
