"""Сравнение двух реестров kr_ifc_review одного корпуса.

Тела сопоставляются только по gid. Похожее тело с другим gid — удаление и добавление.
Приёмка прежней ревизии не переносится, в том числе на неизменные тела.
"""

import re
from collections.abc import Iterable, Mapping
from math import fsum
from typing import TypedDict


class Body(TypedDict):
    gid: str
    tag: str
    view: str
    kind: str
    z0: float
    z1: float
    volume: float
    shape_sha256: str


class Row(TypedDict):
    gid: str
    code: str
    delta_m3: float
    changes: list[str]
    dz0_mm: float | None
    dz1_mm: float | None
    height_delta_mm: float | None
    before: Body | None
    after: Body | None


class Diff(TypedDict):
    summary: dict[str, int]
    changes: dict[str, int]
    before_m3: float
    after_m3: float
    delta_m3: float
    engineer_accepted: bool
    rows: list[Row]


# Порядок задаёт основной код строки. Все признаки остаются в changes.
_CHANGES = ("kind", "shape", "height", "moved_z", "source", "quantity")
_CODES = ("unchanged", *_CHANGES, "added", "removed")
_HEX64 = re.compile(r"[0-9a-fA-F]{64}")
_LIMIT = 1e12
# Шум последнего знака при пересчёте площади: 1 мм³. В delta_m3 разность не округляется.
_VOLUME_M3 = 1e-9


def _text(row: Mapping[str, object], key: str, where: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"bad_value {where} {key}")
    return value


def _number(row: Mapping[str, object], key: str, where: str) -> float:
    value = row.get(key)
    # Сравнение отсекает также nan и inf; bool — не число.
    if (type(value) is int or type(value) is float) and -_LIMIT < value < _LIMIT:
        return value
    raise ValueError(f"bad_value {where} {key}")


def _read(records: Iterable[object], side: str) -> dict[str, Body]:
    result: dict[str, Body] = {}
    for i, row in enumerate(records):
        where = f"{side}[{i}]"
        if not isinstance(row, Mapping):
            raise TypeError(f"bad_record {where}")
        body: Body = {
            "gid": _text(row, "gid", where),
            "tag": _text(row, "tag", where),
            "view": _text(row, "view", where),
            "kind": _text(row, "kind", where),
            "z0": _number(row, "z0", where),
            "z1": _number(row, "z1", where),
            "volume": _number(row, "volume", where),
            "shape_sha256": _text(row, "shape_sha256", where).lower(),
        }
        if not _HEX64.fullmatch(body["shape_sha256"]):
            raise ValueError(f"bad_value {where} shape_sha256")
        if body["z1"] <= body["z0"]:
            raise ValueError(f"bad_height {where}")
        if body["volume"] <= 0:
            raise ValueError(f"bad_value {where} volume")
        if body["gid"] in result:
            raise ValueError(f"duplicate_gid {where} {body['gid']}")
        result[body["gid"]] = body
    return result


def _shift(a: float, b: float) -> float:
    return round(b - a, 6) or 0


def _pair(a: Body, b: Body) -> Row:
    lo, hi = _shift(a["z0"], b["z0"]), _shift(a["z1"], b["z1"])
    height = _shift(lo, hi)
    delta = b["volume"] - a["volume"]
    found = {
        "kind": a["kind"] != b["kind"],
        "shape": a["shape_sha256"] != b["shape_sha256"],
        "height": height != 0,
        # Обе грани ушли в одну сторону. Сдвиг одной грани — только высота.
        "moved_z": lo * hi > 0,
        "source": (a["view"], a["tag"]) != (b["view"], b["tag"]),
        "quantity": abs(delta) > _VOLUME_M3,
    }
    changes = [name for name in _CHANGES if found[name]]
    return {
        "gid": a["gid"],
        "code": changes[0] if changes else "unchanged",
        "delta_m3": delta,
        "changes": changes,
        "dz0_mm": lo,
        "dz1_mm": hi,
        "height_delta_mm": height,
        "before": a,
        "after": b,
    }


def _single(body: Body, *, added: bool) -> Row:
    return {
        "gid": body["gid"],
        "code": "added" if added else "removed",
        "delta_m3": body["volume"] if added else -body["volume"],
        "changes": [],
        "dz0_mm": None,
        "dz1_mm": None,
        "height_delta_mm": None,
        "before": None if added else body,
        "after": body if added else None,
    }


def compare(
    before: Iterable[Mapping[str, object]], after: Iterable[Mapping[str, object]]
) -> Diff:
    """Различия по gid. Дубли и негодные значения — ValueError, без частичного итога.

    summary считает строки по основному коду, changes — тела по каждому признаку.
    """
    old, new = _read(before, "before"), _read(after, "after")
    rows: list[Row] = []
    for gid in sorted(old.keys() | new.keys()):
        if gid not in new:
            rows.append(_single(old[gid], added=False))
        elif gid not in old:
            rows.append(_single(new[gid], added=True))
        else:
            rows.append(_pair(old[gid], new[gid]))

    before_m3 = fsum(b["volume"] for b in old.values())
    after_m3 = fsum(b["volume"] for b in new.values())
    delta = fsum(r["delta_m3"] for r in rows)
    if abs(after_m3 - before_m3 - delta) > 1e-9 * max(1.0, before_m3, after_m3):
        raise ValueError("unbalanced_volume")
    return {
        "summary": {c: sum(r["code"] == c for r in rows) for c in _CODES},
        "changes": {c: sum(c in r["changes"] for r in rows) for c in _CHANGES},
        "before_m3": before_m3,
        "after_m3": after_m3,
        "delta_m3": delta,
        "engineer_accepted": False,
        "rows": rows,
    }
