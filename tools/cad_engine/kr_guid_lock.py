"""Сохранение GlobalId при новом порядке чтения и нумерации рамок одного PDF.

Тело узнаётся по группе осей, листу, типу, отметкам и отпечатку профиля. Номер рамки, tag
и новый gid в сравнении не участвуют. Приёмка на найденные тела не переносится.
"""

import re
from collections.abc import Mapping
from typing import TypedDict

type _Key = tuple[str, str, str, float, float, str]
type _Bodies = dict[_Key, list[tuple[str, float]]]


class Lock(TypedDict):
    ok: bool
    code: str
    mapping: dict[str, str]
    unmatched_before: list[str]
    unmatched_after: list[str]
    accepted: bool


_HEX64 = re.compile(r"[0-9a-fA-F]{64}")
_LIMIT = 1e12
# Тот же допуск, что у признака quantity в kr_revision_diff.
_VOLUME_M3 = 1e-9


def _text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("bad_row")
    return value


def _number(row: Mapping[str, object], key: str) -> float:
    value = row.get(key)
    # Сравнение отсекает также nan и inf; bool — не число.
    if (type(value) is int or type(value) is float) and -_LIMIT < value < _LIMIT:
        return value
    raise ValueError("bad_row")


def _read(rows: object) -> _Bodies:
    if not isinstance(rows, list):
        raise TypeError("bad_row")
    bodies: _Bodies = {}
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise TypeError("bad_row")
        gid, shape = _text(row, "gid"), _text(row, "shape_sha256")
        sheet = _text(row, "view").partition(".")[0]
        z0, z1, volume = (_number(row, key) for key in ("z0", "z1", "volume"))
        if not sheet or not _HEX64.fullmatch(shape) or z1 <= z0 or volume <= 0:
            raise ValueError("bad_row")
        if gid in seen:
            raise ValueError("duplicate_gid")
        seen.add(gid)
        key = (_text(row, "scope"), sheet, _text(row, "kind"), z0, z1, shape.lower())
        bodies.setdefault(key, []).append((gid, volume))
    return bodies


def _gids(bodies: _Bodies, paired: set[_Key]) -> list[str]:
    return sorted(
        gid for key, items in bodies.items() if key not in paired for gid, _ in items
    )


def match(before: list[dict], after: list[dict]) -> Lock:
    """Новый gid -> прежний gid. Замены применять одновременно, не по одной.

    ok: matched — пара есть у каждого тела; partial — есть тела без пары, они остаются
    со своим gid. Отказ: bad_row, duplicate_gid, ambiguous (одинаковые тела в одном
    списке), volume_conflict (один профиль и отметки, разный объём), collision (тело без
    пары занимает gid, который возвращается другому телу).

    При отказе mapping пуст, а списки называют тела без однозначной согласованной пары.
    У bad_row и duplicate_gid списки пусты.
    """
    result: Lock = {
        "ok": False,
        "code": "",
        "mapping": {},
        "unmatched_before": [],
        "unmatched_after": [],
        "accepted": False,
    }
    try:
        old, new = _read(before), _read(after)
    except (ValueError, TypeError) as error:
        result["code"] = str(error)
        return result

    single = {k for k in old.keys() & new.keys() if len(old[k]) == len(new[k]) == 1}
    paired = {k for k in single if abs(old[k][0][1] - new[k][0][1]) <= _VOLUME_M3}
    mapping = dict(sorted((new[k][0][0], old[k][0][0]) for k in paired))
    lost, added = _gids(old, paired), _gids(new, paired)
    result["unmatched_before"], result["unmatched_after"] = lost, added

    if any(len(items) > 1 for side in (old, new) for items in side.values()):
        result["code"] = "ambiguous"
    elif paired != single:
        result["code"] = "volume_conflict"
    elif not set(mapping.values()).isdisjoint(added):
        result["code"] = "collision"
    else:
        result["ok"] = True
        result["code"] = "partial" if lost or added else "matched"
        result["mapping"] = mapping
    return result
