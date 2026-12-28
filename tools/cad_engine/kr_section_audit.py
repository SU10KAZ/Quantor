"""Сверка групп одной ревизии без записи в базу. Результат — журнал по GlobalId."""

import argparse
import json
import re
from pathlib import Path

import pymupdf
from kr_review_files import digest, read_group
from kr_section_proof import arrows
from kr_section_stacks import stacks
from kr_section_trace import project, split_sheet, view_axes
from kr_section_vectors import leaders, vectors
from kr_section_windows import cut_for, local_geometry, measure, window


def text_lines(page):
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            s = " ".join("".join(i["text"] for i in line["spans"]).split())
            if s:
                yield [
                    s,
                    *[
                        round(x, 3)
                        for x in pymupdf.Rect(line["bbox"]) * page.rotation_matrix
                    ],
                ]


def plan_data(page):
    bars = []
    for path in page.get_drawings():
        if path["type"] != "f":
            continue
        r = path["rect"] * page.rotation_matrix
        if 11 < max(r.width, r.height) < 40 and 0.6 < min(r.width, r.height) < 4:
            bars.append([round(x, 3) for x in r])
    return {
        "bars": bars,
        "rot": list(page.rotation_matrix),
        "pts": [
            l
            for l in text_lines(page)
            if re.fullmatch(r"[А-ЯA-Z0-9]{1,3}(?:\s*\(\d+\))?", l[0])
        ],
    }


def audit(pdf: Path, masks: Path, files: list[Path], targets: dict[str, int]):
    data = pdf.read_bytes()
    raw = masks.read_bytes()
    source = digest(data)
    mask_hash = digest(raw)
    pages = {p["page"]: p for p in json.loads(raw)["pages"]}
    results = {}
    seen = set()
    revision = None
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        plans = {}
        sections = {}
        for page in doc:
            n = page.number + 1
            if n in pages:
                continue
            lines = list(text_lines(page))
            if not split_sheet(lines, []):
                continue
            circles, edges = vectors(page)
            sheet = split_sheet(lines, circles)
            if not sheet or not sheet["rows"]:
                continue
            tips = (
                arrows(sheet["labels"], leaders(page))
                if any(re.fullmatch("[А-ЯA-Z]", s) for s in sheet["names"])
                else []
            )
            frames = {}
            for i in range(len(sheet["rows"])):
                match = window(sheet, i, page.rect.width, page.rect.height)
                if match:
                    name, frame = match
                    frames[i] = (name, local_geometry(frame, tips, edges))
            sections[n] = (sheet, frames)
        for file in files:
            meta, rows, _ = read_group(file)
            if meta["source_sha256"] != source or meta["masks_sha256"] != mask_hash:
                raise ValueError("Исходник не совпадает с IFC")
            if revision and revision != meta["revision_id"]:
                raise ValueError("Смешаны ревизии")
            revision = meta["revision_id"]
            grids = {}
            cache = {}
            for v in meta["source_views"]:
                n = int(v.split(".")[0])
                axes = view_axes(pages[n], v)
                grids[v] = []
                if not axes:
                    continue
                for no, (sheet, frames) in sections.items():
                    hits = project(sheet, axes)
                    if not hits:
                        continue
                    if n not in plans:
                        plans[n] = plan_data(doc[n - 1])
                    cuts = []
                    for hit in hits:
                        if hit["row"] not in frames:
                            continue
                        name, geometry = frames[hit["row"]]
                        if line := cut_for(plans[n], axes, hit, name):
                            cuts.append((hit, name, line, geometry))
                    grids[v].append((no, hits, cuts, axes[0]))
            for r in rows:
                if r["kind"] not in (
                    "vertical",
                    "monolith_column",
                    "monolith_wall",
                    "monolith_pylon",
                    "floor_slab",
                    "foundation_slab",
                ):
                    continue
                gid = r["gid"]
                view = r["view"]
                n = int(view.split(".")[0])
                if gid in seen:
                    raise ValueError("Повтор GlobalId")
                seen.add(gid)
                z0 = r["z0"]
                checks = {"original": r["z1"]}
                if gid in targets:
                    if type(targets[gid]) != int or targets[gid] <= z0:
                        raise ValueError("Недопустимый верх")
                    checks["trial"] = targets[gid]
                items = []
                for no, hits, cuts, scale in grids[view]:
                    sh, _ = sections[no]
                    item = {"page": no, "axes": hits, "columns": {}, "proof": {}}
                    items.append(item)
                    for key, z in checks.items():
                        k = no, z0, z
                        if k not in cache:
                            cache[k] = stacks(sh["labels"], z0, z)
                        item["columns"][key] = cache[k]["code"]
                    if not cuts:
                        continue
                    ids = r["tag"].split(":")
                    if len(ids) != 3 or ids[0] != view or ids[2] != "1":
                        continue
                    polys = [
                        j.get("polygons_pt")
                        for j in pages[n]["elements"]
                        if j["id"] == ids[1]
                    ]
                    if len(polys) != 1 or not polys[0]:
                        continue
                    item["cuts"] = []
                    plate = r["kind"] in ("floor_slab", "foundation_slab")
                    for h, name, cut, (tips, edges) in cuts:
                        entry = {
                            "name": name,
                            "line": cut,
                            "row": h["row"],
                            "proof": {},
                        }
                        item["cuts"].append(entry)
                        for key, z in checks.items():
                            try:
                                evidence = measure(
                                    polys[0],
                                    plans[n],
                                    cut,
                                    h,
                                    scale,
                                    z0,
                                    z,
                                    tips,
                                    edges,
                                    plate,
                                )
                            except ValueError:
                                entry["issue"] = "invalid_profile"
                                continue
                            if evidence:
                                entry["proof"][key] = evidence
                    if len(item["cuts"]) == 1:
                        entry = item["cuts"][0]
                        item.update(name=entry["name"], line=entry["line"])
                        item["proof"] = {
                            k: v[0] for k, v in entry["proof"].items() if len(v) == 1
                        }
                results[gid] = dict(
                    group=meta["group"],
                    kind=r["kind"],
                    tag=r["tag"],
                    bottom=z0,
                    **checks,
                    pages=items,
                    accepted=False,
                )
    if set(targets) - seen:
        raise ValueError("Неизвестный GlobalId")
    return {
        "schema": "quantor.section.audit.v2",
        "source_sha256": source,
        "masks_sha256": mask_hash,
        "revision": revision,
        "items": results,
        "accepted": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("masks", type=Path)
    parser.add_argument("ifc", nargs="+", type=Path)
    parser.add_argument("--targets", type=Path)
    args = parser.parse_args()
    targets = json.loads(args.targets.read_bytes()) if args.targets else {}
    print(
        json.dumps(audit(args.pdf, args.masks, args.ifc, targets), ensure_ascii=False)
    )


if __name__ == "__main__":
    main()
