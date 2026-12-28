"""Сверка всех групп одного PDF после повторной сборки. Инженерную приёмку не выдаёт."""

import argparse
import hashlib
import json
from pathlib import Path

from kr_import_delta import audit
from kr_review_files import read_group


def groups(paths, source, masks=None):
    rows = []
    pairs = {}
    for path in paths:
        report, bodies, _ = read_group(path)
        if report["source_sha256"] != source or (
            masks and report["masks_sha256"] != masks
        ):
            raise ValueError("Несовместимый источник модели")
        rows.extend(bodies)
        for pair in report["clashes"]:
            pairs[tuple(sorted(pair["pair"]))] = pair["m3"]
    return rows, pairs


def verify_heights(rows, doc, checked):
    expected = {}
    for page in doc["pages"]:
        for v in (page["diagnostics"].get("plan_views") or {}).get("views", []):
            for name, plate in v.get("plates", {}).items():
                z = plate.get("top_mm")
                mm = plate.get("mm")
                if type(z) is int and type(mm) is int and mm > 0:
                    expected[f"{page['page']}.{v['roi']}", name] = (z - mm, z)
    by_id = {row["gid"]: row for row in rows}
    for ref in checked:
        row = by_id[ref["gid"]]
        if expected.get((row["view"], ref["element"])) != (row["z0"], row["z1"]):
            raise ValueError("Отметки плиты расходятся с исходным видом")


def recovered(rows, decisions):
    """Однозначное соответствие измеренных фрагментов источникам и отметкам."""
    checked = []
    for page, rule in decisions.items():
        if rule.get("code") != "empty_plan_recovered":
            continue
        proof = rule["evidence"]
        parts = proof["proven_slabs"]
        seen = set()
        if not parts or not proof.get("repeat_checked"):
            raise ValueError("Нет независимой проверки рамки")
        for r in rows:
            if r["view"].split(".")[0] != str(page):
                continue
            tag = r["tag"].split(":")
            if len(tag) < 3 or tag[0] != r["view"]:
                raise ValueError("Нет ссылки на исходный вид")
            element = tag[1]
            if element not in parts or r["kind"] != "floor_slab":
                raise ValueError("Неизмеренное тело из повторного разбора")
            checked.append(
                {
                    "gid": r["gid"],
                    "element": element,
                    "edge_review": element in proof["edge_review"],
                }
            )
            seen.add(element)
        if seen != set(parts):
            raise ValueError("Потеря измеренного фрагмента")
    return checked


def check(before, after, folder):
    raw = (folder / "masks.json").read_bytes()
    doc = json.loads(raw)
    source = doc["source"]["pdf_sha256"]
    old, before_pairs = groups(before, source)
    new, after_pairs = groups(after, source, hashlib.sha256(raw).hexdigest())
    if not old:
        raise ValueError("Нет исходных тел для сверки")
    delta = audit(old, new)
    decisions = json.loads((folder / "evidence.json").read_bytes())["guard"]
    if delta["ok"]:
        added = set(delta["added"])
        delta["recovered"] = recovered([r for r in new if r["gid"] in added], decisions)
        verify_heights(new, doc, delta["recovered"])
    delta["new_clashes"] = [
        {"pair": pair, "m3": value}
        for pair, value in after_pairs.items()
        if value > before_pairs.get(pair, 0) + 1e-9
    ]
    return delta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("before", "after"):
        parser.add_argument("--" + key, type=Path, nargs="+", required=True)
    parser.add_argument("--folder", type=Path, required=True)
    args = parser.parse_args()
    result = check(**vars(args))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    raise SystemExit(0 if result["ok"] else 1)
