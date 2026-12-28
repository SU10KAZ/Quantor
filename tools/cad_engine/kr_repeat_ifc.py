"""Строгий повтор экспорта одного документа в местных осях КР. Только черновики."""

import argparse
import json
import re
import tempfile
from pathlib import Path

import ifcopenshell
from ifcopenshell.util.placement import get_local_placement
from kr_frame_order import restore_order
from kr_guid_lock import match
from kr_review_files import digest, read_group


def _replace(value, ids):
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [_replace(x, ids) for x in value]
    if isinstance(value, dict):
        result = {ids.get(k, k): _replace(v, ids) for k, v in value.items()}
        if len(result) != len(value):
            raise ValueError("key_collision")
        return result
    return value


def _dump(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False).encode()


def _roots(path):
    model = ifcopenshell.open(str(path))
    roots = [r.GlobalId for r in model.by_type("IfcRoot")]
    if len(set(roots)) != len(roots):
        raise ValueError("duplicate_root")
    (project,) = model.by_type("IfcProject")
    locations = {
        e.GlobalId: (e.is_a(), get_local_placement(e.ObjectPlacement).tolist())
        for e in model.by_type("IfcElement")
    }
    return project.GlobalId, locations


def _bind(path, raw, masks, frames, previous):
    meta, rows, _ = read_group(path)
    model = json.loads(raw.read_bytes())
    if (
        meta["accepted"] is not False
        or meta["engineer_accepted"] is not False
        or model["accepted"] is not False
        or meta["revision_id"] != model["revision_id"]
        or meta["source_sha256"] != frames["pdf"]
        or model["source_sha256"] != frames["pdf"]
        or meta["masks_sha256"] != masks
        or model["masks_sha256"] != masks
    ):
        raise ValueError("different_source")
    project, places = _roots(path)

    def scope(k):
        return k if previous else frames["views"][k]["previous"]

    views = {scope(v) for v in meta["source_views"]}
    if (
        not views
        or not rows
        or any(r["view"] not in meta["source_views"] for r in rows)
    ):
        raise ValueError("unbound_view")
    key = (project, model["document_id"], scope(model["reference"]), sorted(views))
    return key, meta, [dict(r, scope=scope(r["view"])) for r in rows], places


def _rewrite(after, old, new, path):
    key, base, left, a = old
    other, report, right, b = new
    if key != other:
        raise ValueError("different_group")
    lock = match(left, right)
    if not lock["ok"] or lock["code"] != "matched":
        raise ValueError(lock["code"])
    ids = lock["mapping"]
    if any(a[v] != b[k] for k, v in ids.items()):
        raise ValueError("placement_changed")
    # Только первый атрибут сущности STEP, за один проход даже при обмене двух ID.
    # Повторное чтение ниже проверяет полный набор тел и уникальность всех IfcRoot.
    used = set()

    def change(m):
        gid = m[2].decode("ascii")
        if gid not in ids:
            return m[0]
        if gid in used:
            raise ValueError("duplicate_root")
        used.add(gid)
        return m[1] + ids[gid].encode("ascii")

    data = re.sub(
        rb"(?m)^(#\d+=IFC[A-Z0-9]+\(')([0-3][a-zA-Z0-9_$]{21})(?=')",
        change,
        after.read_bytes(),
    )
    if used != ids.keys():
        raise ValueError("unsupported_step")
    ledger = _dump(_replace(json.loads(after.with_suffix(".json").read_bytes()), ids))
    result = _replace(report, ids)
    result.update(
        ifc_sha256=digest(data),
        ledger_sha256=digest(ledger),
        repeat={
            "previous_ifc": base["ifc_sha256"],
            "previous_revision": base["revision_id"],
            "matched": len(ids),
            "reassigned": sum(k != v for k, v in ids.items()),
            "accepted": False,
        },
    )
    path.write_bytes(data)
    path.with_suffix(".json").write_bytes(ledger)
    path.with_suffix(".review.json").write_bytes(_dump(result))
    _, rows, _ = read_group(path)
    if {r["gid"]: r["shape_sha256"] for r in rows} != {
        r["gid"]: r["shape_sha256"] for r in left
    } or _roots(path) != (key[0], a):
        raise ValueError("roundtrip_failed")
    return ids


def publish(previous: Path, current: Path, target: Path):
    """В каждом входном каталоге одного тома нужны masks.json, raw/*.json и out/*.ifc с реестрами."""
    if target.exists():
        raise FileExistsError(target)
    old, new = ((p / "masks.json").read_bytes() for p in (previous, current))
    canonical, frames = restore_order(old, new)
    if json.loads(canonical) != json.loads(new):
        raise ValueError("order_before_assembly")
    if any(not v["fit"]["ok"] for v in frames["views"].values()):
        raise ValueError("weak_grid")

    def groups(root):
        return {p.name: p for p in (root / "out").glob("*.ifc")}

    left, right = groups(previous), groups(current)
    if not left or left.keys() != right.keys():
        raise ValueError("group_set_changed")
    all_ids = {}
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp) / "out"
        folder.mkdir()
        for name in sorted(left):
            a, b = left[name], right[name]
            before = _bind(
                a,
                previous / "raw" / a.with_suffix(".json").name,
                digest(old),
                frames,
                True,
            )
            after = _bind(
                b,
                current / "raw" / b.with_suffix(".json").name,
                digest(new),
                frames,
                False,
            )
            ids = _rewrite(b, before, after, folder / name)
            if set(all_ids) & ids.keys() or set(all_ids.values()) & set(ids.values()):
                raise ValueError("cross_group_id")
            all_ids.update(ids)
        folder.rename(target)
    return {
        "elements": len(all_ids),
        "groups": len(left),
        "reassigned": sum(k != v for k, v in all_ids.items()),
        "accepted": False,
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("order", "publish"))
    for name in ("previous", "current", "target"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.action == "order":
        data, info = restore_order(
            args.previous.read_bytes(), args.current.read_bytes()
        )
        with args.target.open("xb") as f:
            f.write(data)
        print(json.dumps(info, ensure_ascii=False))
    else:
        print(json.dumps(publish(args.previous, args.current, args.target)))
