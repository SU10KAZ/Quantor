"""Локальная пересборка проб site.audit.v1. Входы только для чтения."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import pymupdf
from monolith_site import geometry
from site_audit import _details, _scene, _sections
from site_contacts_check import Page, check
from site_elevation import Storey
from site_layers import zones
from site_pair_publication import publication
from site_register import Register
from site_trials import _index
from site_witness import (
    backdrops,
    depth_evidence,
    intermediate,
    schedule_evidence,
    verify_floor,
)

_PATHS = {
    "report": "base/report.json",
    "scenes": "base/scenes.json",
    "frames": "base/frames.json",
    "passport": "base/passport.json",
    "recovery": "base/recovery.json",
    "details": "base/details.json",
    "pairs": "base/pairs.json",
    "pair_scenes": "trial/pairs/scenes.json",
    "pair_review": "trial/pairs/review.json",
    "layers": "trial/layers.json",
    "fragments": "trial/fragments.json",
}


def _encode(data: object) -> bytes:
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def _hash(data: object) -> str:
    return hashlib.sha256(_encode(data)).hexdigest()


def _load(book: dict, base: Path, trial: Path, raw: Path) -> dict:
    paths = {"base": base, "trial": trial}
    files = {}
    if book["accepted"] is not False or book["inputs"]["masks"] != book["masks"]:
        raise ValueError("not_a_draft")
    for key, digest in book["inputs"].items():
        if key == "masks":
            path = raw
        else:
            root, rel = _PATHS[key].split("/", 1)
            path = paths[root] / rel
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError(f"stale_input:{key}")
        files[key] = json.loads(blob)
    if (
        files["report"]["pdf"] != book["pdf"]
        or files["report"]["masks"] != book["masks"]
        or files["report"]["accepted"] is not False
        or any(
            s["accepted"] is not False or s["masks_sha256"] != book["masks"]
            for name in ("scenes", "pair_scenes")
            for s in files.get(name, {}).values()
        )
    ):
        raise ValueError("different_revision")
    return files


def _intermediate_marks(passport: dict, grid: str) -> set[int]:
    marks: set[int] = set()
    for plan in passport["plans"].values():
        if grid not in plan["grids"]:
            continue
        marks.update(plan["separate_roofs"].values())
        if set(plan["special"]) & {"technical", "mezzanine"}:
            marks.update(plan["marks_mm"])
    return marks


def _insert(data: dict, page: pymupdf.Page, item: dict) -> dict:
    grid, floor, ref = item["grid"], item["floor"], item["view"]
    n = str(page.number + 1)
    passport = data["passport"]
    plan, info = passport["plans"][n], passport["grids"][grid]
    scene = data["scenes"][grid]
    z, depth = item["top_mm"], item["thickness_mm"]
    if (
        ref.split(".")[0] != n
        or ref in scene["views"]
        or plan["grids"] != [grid]
        or plan["floors"] != [floor]
        or info["plans"].get(str(floor)) != [int(n)]
        or item["geometry"]["residual_mm"] > 25
        or scene["reference"] != item["reference"]
        or floor not in info["missing"]
        or len(item["neighbor_errors_mm"]) < 2
        or max(item["neighbor_errors_mm"].values()) > 25
        or not item["neighbor_errors_mm"].keys() <= scene["views"].keys()
    ):
        raise ValueError("ambiguous_grid")
    labels = verify_floor(page, plan, item)
    rows = scene["levels"]
    pos = next((i for i, r in enumerate(rows) if r["top_mm"] > z), len(rows))
    if pos == len(rows) or info["built"].get(str(floor + 1)) != rows[pos]["slab_view"]:
        raise ValueError("missing_next_level")
    if pos and (
        rows[pos - 1]["vertical_top_mm"] is not None
        or rows[pos - 1]["top_mm"] >= z - depth
        or (
            str(floor - 1) in info["built"]
            and info["built"][str(floor - 1)] != rows[pos - 1]["slab_view"]
        )
    ):
        raise ValueError("occupied_interval")
    added = {
        "grid": grid,
        "slab_view": ref,
        "vertical_view": ref,
        "zone": "tower",
        "separate": False,
        "vertical_zone": None,
        "top_mm": z,
        "thickness_mm": depth,
        "vertical_top_mm": None,
        "label": f"К{grid} · этаж {floor}",
        "note": "Проба по общим осям, плану, записке и разрезу. Высота условная.",
    }
    rows.insert(pos, added)
    obstacles = _intermediate_marks(passport, grid)
    starts = [pos]
    if pos and info["built"].get(str(floor - 1)) == rows[pos - 1]["slab_view"]:
        starts.insert(0, pos - 1)
    for i in starts:
        lo, hi = rows[i : i + 2]
        if (
            lo["vertical_top_mm"] is not None
            or not lo["vertical_view"]
            or not lo["thickness_mm"]
            or not hi["thickness_mm"]
            or lo["top_mm"] >= hi["top_mm"] - hi["thickness_mm"]
            or any(lo["top_mm"] < mark < hi["top_mm"] for mark in obstacles)
        ):
            raise ValueError("blocked_interval")
        lo["vertical_top_mm"] = hi["top_mm"] - hi["thickness_mm"]
    data["frames"]["views"][ref] = item["frame"]
    scene["views"][ref] = item["geometry"]
    passport["checks"][n] = item["facts"]
    plan["excluded"] = None
    info["missing"].remove(floor)
    for key, value in (("built", ref), ("tops_mm", z), ("thickness_mm", depth)):
        info[key][str(floor)] = value
    return {
        "rule": "floor",
        "view": f"{grid}:{ref}",
        "grid": grid,
        "labels": labels,
        "facts": item["facts"],
        "errors_mm": item["neighbor_errors_mm"],
        "starts": [rows[i]["top_mm"] for i in starts],
        "top_mm": z,
        "scope": [r["slab_view"] for r in rows[starts[0] : pos + 2]],
        "detail": f"{added['label']} · верх {z} мм, плита {depth} мм. Общие оси, штамп, местная марка, записка и разрез.",
    }


def _retry(data: dict, page: pymupdf.Page, source: Page, issue: dict) -> dict:
    n = issue["page"]
    (plan,) = [v for v in data["details"]["zone_candidates"] if v["page"] == n]
    (zone,) = [v for v in data["layers"]["zones"] if v["page"] == n]
    index = int(issue["target"].split("/")[1])
    updated = json.loads(_encode(zones(page, source, plan, retry=frozenset({index}))))
    previous = {p["index"]: p for p in zone["patches"]}
    new = [p for p in updated["patches"] if p["index"] not in previous]
    if (
        len(new) != 1
        or updated["held"] != [h for h in zone["held"] if h["element"] != index]
        or any(updated[k] != v for k, v in zone.items() if k not in ("patches", "held"))
        or [p for p in updated["patches"] if p["index"] in previous] != zone["patches"]
    ):
        raise ValueError("changed_neighbors")
    patch = new[0]
    shape = geometry(patch["parts_m"])
    if shape.difference(geometry(zone["slab_m"])).area > 1e-8:
        raise ValueError("outside_slab")
    zone.update(updated)
    return {
        "rule": "roundoff",
        "view": issue["view"],
        "grid": issue["grid"],
        "scope": [str(n)],
        "element": index,
        "patch": patch["index"],
        "top_mm": patch["top_mm"],
        "holes": len(patch["parts_m"][0]) - 1,
        "detail": f"Восстановлена оболочка после переноса. Верх {patch['top_mm']} мм, толщина {patch['thickness_mm']} мм. Все вырезы сохранены.",
    }


def _suspend(data: dict, pdf: pymupdf.Document, issue: dict) -> dict:
    rows = data["pair_scenes"]["pairs"]["levels"]
    wall = issue["target"].split(" / ")[1]
    (row,) = [
        r
        for r in rows
        if r["vertical_view"] == wall and r["top_mm"] in issue["levels_mm"]
    ]
    proof = intermediate(pdf, data["passport"], row)
    old = row["vertical_top_mm"]
    row["vertical_top_mm"] = None
    row["note"] = "Промежуточное покрытие. Показаны только следы вертикалей."
    data["pair_review"]["held"].append(
        {
            "after_floor": int(row["label"].split()[-1]),
            "reason": "intermediate_level",
            "pages": [proof["page"]],
            "other_marks_mm": [proof["top_mm"]],
        }
    )
    return {
        "rule": "suspend",
        "view": f"pairs:{wall}",
        "grid": "pairs",
        "scope": [wall, issue["view"].split(":")[1]],
        "proof": proof,
        "starts": [row["top_mm"]],
        "old_end_mm": old,
        "top_mm": row["top_mm"],
        "detail": f"Снята условная связь до {old} мм. PDF {proof['page']}: покрытие {proof['top_mm']} мм; разрез PDF {proof['section']['target']}. Опирание не установлено.",
    }


def _untouched(data: dict, change: dict) -> str:
    """Вне разрешённого изменения хешируются и соседи, и все прочие сетки."""
    keep: dict[str, object] = {}
    for name in ("scenes", "pair_scenes"):
        for grid, scene in data.get(name, {}).items():
            active = grid == change["grid"]
            rows = []
            for row in scene["levels"]:
                if active and row["top_mm"] in change.get("starts", []):
                    if change["rule"] == "floor" and row["top_mm"] == change["top_mm"]:
                        continue
                    row = {**row, "vertical_top_mm": None}
                    if change["rule"] == "suspend":
                        row.pop("note")
                rows.append(row)
            views = {
                k: v
                for k, v in scene["views"].items()
                if not (change["rule"] == "floor" and f"{grid}:{k}" == change["view"])
            }
            keep[f"{name}/{grid}"] = {**scene, "levels": rows, "views": views}
    if "layers" in data:
        keep["fragments"] = data["layers"]["fragments"]
        zones_kept = []
        for zone in data["layers"]["zones"]:
            if change["rule"] == "roundoff" and str(zone["page"]) in change["scope"]:
                zone = {
                    **zone,
                    "patches": [
                        p for p in zone["patches"] if p["index"] != change["patch"]
                    ],
                    "held": [
                        h for h in zone["held"] if h["element"] != change["element"]
                    ],
                }
            zones_kept.append(zone)
        keep["zones"] = zones_kept
    return _hash(keep)


def _local(
    book: dict, pdf: pymupdf.Document, data: dict, pages: dict, change: dict
) -> dict:
    local = Register(pdf, book["pdf"], book["masks"], None)
    grid = change["grid"]
    if change["rule"] == "roundoff":
        n = int(change["scope"][0])
        _details(
            local,
            {"grids": {}, "zone_candidates": data["details"]["zone_candidates"]},
            {"zones": [z for z in data["layers"]["zones"] if z["page"] == n]},
            pages,
            defaultdict(list),
        )
    else:
        paired = grid == "pairs"
        scene = data["pair_scenes" if paired else "scenes"][grid]
        frames = data["pairs" if paired else "frames"]["views"]
        review = data.get("pair_review") if paired else None
        scope = set(change["scope"])
        _scene(local, grid, scene, frames, pages, data["passport"], review, scope=scope)
        rows = list(scene["levels"])
        if review:
            for ref, roofs in review["roofs"].items():
                for roof in roofs:
                    rows.append(
                        Storey(
                            slab_view=ref,
                            vertical_view=None,
                            label="Покрытие",
                            top_mm=roof["top_mm"],
                            thickness_mm=roof["thickness_mm"],
                            vertical_top_mm=None,
                        )
                    )
        sections = {
            v["page"]
            for k, v in book["views"].items()
            if k.startswith(f"section/{grid}:")
        }
        _sections(
            local, data["passport"], {grid: rows}, review or {}, section_pages=sections
        )
    return json.loads(_encode(local.result()))


def _merge(book: dict, before: dict, after: dict, change: dict, issue: dict) -> None:
    old = {i["id"]: i for i in book["issues"]}
    original = {i["id"]: i for i in before["issues"]}
    current = {i["id"]: i for i in after["issues"]}
    if change["rule"] == "floor":
        original[issue["id"]] = issue
        z = change["top_mm"]
        if not any(
            str(z) in p["anchors"]
            for k, v in after["views"].items()
            if k.startswith("section/")
            for p in v["data"]["profiles"]
        ):
            raise ValueError("section_unconfirmed")
    if any(old.get(k) != v for k, v in original.items()) or any(
        book["layers"][k] != v or book["views"][k] != before["views"][k]
        for k, v in before["layers"].items()
    ):
        raise ValueError("stale_local_audit")
    removed = sorted(original.keys() - current.keys())
    added = sorted(current.keys() - original.keys())
    if issue["id"] not in removed or any(
        current[k]["priority"] == "conflict"
        or current[k]["code"]
        in {"section_bottom", "no_section", "weak_edge", "level_role", "detached"}
        for k in added
    ):
        raise ValueError("failed_recheck")
    if any(current[k] != original[k] for k in current.keys() & original.keys()):
        raise ValueError("changed_existing_finding")
    if any(
        original[k]["code"]
        not in {
            "floor": {"missing_plan", "no_height"},
            "roundoff": {"unassigned"},
            "suspend": {"detached", "edge"},
        }[change["rule"]]
        for k in removed
    ):
        raise ValueError("unrelated_removal")
    change.update(
        removed=removed,
        added=added,
        rechecked=after["checks"],
        before_layers={
            k: book["layers"][k]
            for k in before["views"]
            if before["layers"][k] != after["layers"].get(k)
        },
    )
    if change["rule"] == "floor":
        book["sources"][str(issue["page"])].extend(change["facts"])
        del book["views"][issue["view"]], book["layers"][issue["view"]]
    for key in ("views", "layers"):
        book[key].update(after[key])
    for k in sorted(before["checks"].keys() | after["checks"].keys()):
        book["checks"][k] = (
            book["checks"].get(k, 0)
            - before["checks"].get(k, 0)
            + after["checks"].get(k, 0)
        )
    book["issues"] = sorted(
        [v for k, v in old.items() if k not in original] + list(current.values()),
        key=lambda i: (i["page"], i["id"]),
    )


def _attempt(
    book: dict, pdf: pymupdf.Document, data: dict, pages: dict, issue: dict, rule: str
) -> dict:
    start = time.perf_counter()
    n = issue["page"]
    changed = {
        "floor": ("scenes", "frames", "passport"),
        "suspend": ("pair_scenes", "pair_review"),
        "roundoff": ("layers",),
    }[rule]
    trial = {**data, **{k: deepcopy(data[k]) for k in changed}}
    if rule == "floor":
        change = _insert(trial, pdf[n - 1], data["recovery"][str(n)])
    elif rule == "roundoff":
        change = _retry(trial, pdf[n - 1], pages[n], issue)
    else:
        change = _suspend(trial, pdf, issue)
    proof = _untouched(data, change)
    if proof != _untouched(trial, change):
        raise ValueError("changed_neighbors")
    before = _local(book, pdf, data, pages, change)
    after = _local(book, pdf, trial, pages, change)
    _merge(book, before, after, change, issue)
    data.update(trial)
    change.update(
        unchanged_sha256=proof,
        files=changed,
        elapsed_ms=round((time.perf_counter() - start) * 1000, 2),
    )
    return change


def repair(book: dict, pdf: pymupdf.Document, data: dict, out: Path) -> dict:
    pages = {
        p["page"]: p for p in data["masks"].get("document", data["masks"])["pages"]
    }
    initial = {i["id"]: i for i in book["issues"]}
    if (
        len(initial) != len(book["issues"])
        or Counter(i["code"] for i in initial.values()) != book["counts"]
    ):
        raise ValueError("incomplete_register")
    decisions: dict[str, dict] = {}
    changes: list[dict] = []
    white: dict[int, list] = defaultdict(list)
    schedules: dict[int, dict] = {}
    for uid, issue in initial.items():
        if uid in decisions:
            continue
        code, n = issue["code"], issue["page"]
        if code == "projection_only" and issue["target"] == "slab":
            white[n].append(issue)
            continue
        if code == "no_thickness" and issue["grid"] == "pairs":
            proof = depth_evidence(pdf[n - 1], data, issue)
            if proof["other_fills"]:
                sizes = sorted(
                    {x for values in proof["chains_mm"].values() for x in values}
                )
                decisions[uid] = {
                    "status": "rejected",
                    "evidence": proof,
                    "detail": "Парная марка относится к другой заливке. Перенос толщины отклонён."
                    + (f" Цепочки разреза: {sizes} мм." if sizes else ""),
                }
            continue
        if code == "schedule_count":
            if n not in schedules:
                schedules[n] = schedule_evidence(
                    pdf[n - 1], data["pairs"], book, issue["view"]
                )
            evidence = schedules[n][issue["target"]]
            decisions[uid] = {
                "status": "held",
                "evidence": evidence,
                "detail": f"В рамке собранных видов марок: {len(evidence['inside'])}, вне рамки (включая таблицу): {len(evidence['other_positions'])}. Нет однозначной привязки к отдельным сечениям.",
            }
            continue
        if code == "missing_plan" and str(n) in data.get("recovery", {}):
            rule = "floor"
        elif code == "unassigned" and issue["detail"] == "invalid_zone_projection":
            rule = "roundoff"
        elif (
            code == "detached"
            and issue["grid"] == "pairs"
            and issue["target"].startswith("above / ")
        ):
            rule = "suspend"
        else:
            continue
        try:
            change = _attempt(book, pdf, data, pages, issue, rule)
        except ValueError as exc:
            decisions[uid] = {"status": "rejected", "detail": str(exc)}
            continue
        for key in change["removed"]:
            decisions[key] = {
                "status": "withdrawn" if rule == "suspend" else "corrected",
                "change": len(changes),
                "original": initial[key],
            }
        changes.append(change)
    explained = set()
    for n, items in white.items():
        for uid, witness in backdrops(pdf[n - 1], items).items():
            decisions[uid] = {
                "status": "explained",
                "original": initial[uid],
                "detail": "Подложка марки поверх заливки PDF: "
                + ", ".join(witness["labels"]),
                "evidence": witness,
            }
            explained.add(uid)
    book["issues"] = [i for i in book["issues"] if i["id"] not in explained]
    book["counts"] = dict(Counter(i["code"] for i in book["issues"]))
    remaining = {i["id"] for i in book["issues"]}
    for uid, issue in initial.items():
        if uid not in decisions:
            decisions[uid] = {"status": "held", "detail": _reason(issue)}
    for key in sorted({k for change in changes for k in change["files"]}):
        path = out / _PATHS[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_encode(data[key]))
        book["inputs"][key] = _hash(data[key])
    for name, rel in (
        ("scenes", "trial/contacts.json"),
        ("pair_scenes", "trial/pairs/contacts.json"),
    ):
        if any(name in change["files"] for change in changes):
            contacts = {g: check(s) for g, s in data[name].items()}
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            (out / rel).write_bytes(
                _encode({"grids": contacts} if name == "scenes" else contacts)
            )
    return {
        "changes": changes,
        "decisions": decisions,
        "before": len(initial),
        "after": len(remaining),
        "added": sorted(remaining - initial.keys()),
        "retained": len(remaining & initial.keys()),
        "counts": dict(Counter(d["status"] for d in decisions.values())),
    }


def _reason(item: dict) -> str:
    return {
        "edge": "Выход за край или в вырез не доказывает ошибку опирания.",
        "vertical_match": "Совпадение следов не разрешает заполнить вырез.",
        "unresolved": "Назначение выреза не доказано. Контур сохранён.",
        "island": "Принадлежность заливки основной плите не доказана.",
        "pdf_only": "Цвет не доказывает принадлежность заливки плите.",
        "projection_only": "Нет полного подтверждения белой подложки марки.",
        "no_thickness": "Нет единой местной толщины. Сохранена поверхность.",
        "partial_depth": "Нет локальной марки участка. Толщина не назначена.",
        "missing_plan": "Нет однозначной привязки одного плана к сетке и этажу.",
        "no_height": "Верх вертикалей не подтверждён.",
    }.get(item["code"], "Нет однозначного основания для изменения: " + item["detail"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("benchmark", "trials", "audit"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--cases", type=Path, nargs="+", required=True)
    parser.add_argument("--pdfs", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    start = time.perf_counter()
    pdfs = _index(args.pdfs)
    masks = _index([p / "masks.json" for p in args.cases])
    raw = (args.audit / "register.json").read_bytes()
    register = json.loads(raw)
    index = json.loads((args.trials / "index.json").read_bytes())
    if (
        register["version"] != "site.audit.v1"
        or register["accepted"] is not False
        or not register["cases"]
        or index["accepted"] is not False
        or index["cases"].keys() != register["cases"].keys()
        or any(
            index["cases"][name][k] != case[k]
            for name, case in register["cases"].items()
            for k in ("pdf", "masks")
        )
    ):
        raise ValueError("invalid_register")
    args.out.mkdir()
    results = {}
    for name, book in register["cases"].items():
        if not re.fullmatch(r"[1-9]\d*", name):
            raise ValueError("invalid_case")
        out = args.out / name
        out.mkdir()
        data = _load(
            book, args.benchmark / name, args.trials / name, masks[book["masks"]]
        )
        with pymupdf.open(pdfs[book["pdf"]]) as pdf:
            result = repair(book, pdf, data, out)
        if "pairs" in data.get("pair_scenes", {}):
            payload = _encode(publication(data, book["inputs"]))
            (out / "publication.json").write_bytes(payload)
            result["publication_sha256"] = hashlib.sha256(payload).hexdigest()
        for n in book["pages"]:
            if not n.isdecimal():
                raise ValueError("invalid_page")
            shutil.copyfile(args.audit / name / f"{n}.png", out / f"{n}.png")
        if book.get("original"):
            shutil.copyfile(pdfs[book["pdf"]], out / "source.pdf")
        results[name] = result
        print(name, result["counts"], len(result["added"]), flush=True)
    elapsed = round(1000 * (time.perf_counter() - start), 2)
    report = {
        "version": "site.repair.v1",
        "accepted": False,
        "register_sha256": hashlib.sha256(raw).hexdigest(),
        "elapsed_ms": elapsed,
        "cases": results,
    }
    (args.out / "repairs.json").write_bytes(_encode(report))
    register.update(version="site.audit.rechecked.v1", elapsed_ms=elapsed)
    (args.out / "register.json").write_bytes(_encode(register))
    for name, book in register["cases"].items():
        book["repair"] = results[name]
    template = Path(__file__).with_name("site_audit.html").read_text(encoding="utf-8")
    (args.out / "audit.html").write_text(
        template.replace(
            "__REGISTER__", _encode(register).decode().replace("<", "\\u003c")
        ),
        encoding="utf-8",
    )
    print(elapsed)


if __name__ == "__main__":
    main()
