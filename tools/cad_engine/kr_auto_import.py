"""Пробный импорт КР. Один вариант листа на сборку. Не публикует и не меняет исходник."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import kr_grid_windows
import kr_layout_retry
import kr_plan_gutters
import kr_sheet_windows
import kr_side_windows
import pymupdf
from kr_empty_plan import assess_empty
from kr_retry_guard import assess


def index(doc):
    records = {p["page"]: p for p in doc["pages"]}
    if sorted(records) != sorted(doc["source"]["pages"]) or len(records) != len(
        doc["pages"]
    ):
        raise ValueError("Повтор или пропуск листа")
    return records


def compatible(a, b):
    if (
        any(a[k] != b[k] for k in ("generator_version", "params"))
        or a["source"]["pdf_sha256"] != b["source"]["pdf_sha256"]
    ):
        raise ValueError("Разные входные документы или версии")


def inspect_retry(first, trial):
    compatible(first, trial)
    old, new = index(first), index(trial)
    if old.keys() != new.keys():
        raise ValueError("Изменился набор листов")
    return {
        n: assess(old[n], p)
        for n, p in new.items()
        if old[n]["elements"] != p["elements"] or old[n]["status"] != p["status"]
    }


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def build(pdf, base, generators, out, neighbours=(), foundation_pass=False):

    out.mkdir(exist_ok=False, parents=True)
    source = json.loads(base.read_bytes())
    with pdf.open("rb") as f:
        if (
            hashlib.file_digest(f, "sha256").hexdigest()
            != source["source"]["pdf_sha256"]
        ):
            raise ValueError("Другой PDF")

    def run(name, script, *args):
        path = out / (name + ".json")
        with (out / (name + ".log")).open("wb") as log:
            subprocess.run(
                [
                    sys.executable,
                    *map(str, script),
                    "--pdf",
                    str(pdf),
                    "--out",
                    str(path),
                    *map(str, args),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        doc = json.loads(path.read_bytes())
        compatible(source, doc)
        return doc

    mono = ["-I", generators / "cad_monolith/run_monolith.py"]
    records = index(source)
    chosen = {}
    strategy = {}
    with pymupdf.open(pdf) as doc:
        extra = [
            p.number + 1
            for p in doc
            if not foundation_pass
            and p.number + 1 not in records
            and 2 <= len(kr_plan_gutters.headings(p)) <= 9
        ]
        if extra:
            supplement = index(run("more", mono, "--pages", *extra))
            if sorted(supplement) != extra:
                raise ValueError("Не все дополнительные листы обработаны")
            records.update(supplement)
            source["source"]["pages"] = sorted(records)
            source["pages"] = [records[n] for n in sorted(records)]
        for algo in (
            (kr_side_windows,)
            if foundation_pass
            else (
                kr_layout_retry,
                kr_side_windows,
                kr_grid_windows,
                kr_plan_gutters,
                kr_sheet_windows,
            )
        ):
            boxes = {}
            for n, p in records.items():
                if n in chosen or (
                    p["status"] == "ok"
                    and any(e["class"] in ("slab", "foundation") for e in p["elements"])
                ):
                    continue
                windows = algo.detect(doc[n - 1])
                if windows:
                    boxes[n] = windows
            if not boxes:
                continue
            label = algo.__name__
            cfg = save(
                out / (label + ".json"),
                {"schema": "cad_monolith.plan_regions.v1", "pages": boxes},
            )
            axes = run(
                label + "-axes",
                mono,
                "--pages",
                *sorted(boxes),
                "--axes-only",
                "--partial-views",
                "--plan-regions",
                cfg,
            )
            for p in axes["pages"]:
                n = p["page"]
                if n not in boxes:
                    raise ValueError("Неожиданный лист")
                if any(
                    v["axes"] for v in p["diagnostics"].get("region_candidates", [])
                ):
                    chosen[n] = p
                    strategy[n] = label
    common = [
        "--generators",
        generators,
        "--params",
        generators / "cad_monolith/params/v1.json",
        "--masks",
        save(out / "expanded.json", source),
        "--exclusions",
        save(out / "exclude.json", {n: [] for n in chosen}),
        "--accept-supported-edges",
    ]
    script = [Path(__file__).with_name("monolith_view_masks.py")]
    first = run("initial", script, *common)
    trial = first
    if chosen:
        axes = {
            **source,
            "source": {**source["source"], "pages": sorted(chosen)},
            "pages": [chosen[n] for n in sorted(chosen)],
        }
        extra_args = ["--axes", save(out / "supported.json", axes)]
        trial = run("proposal", script, *common, *extra_args)
    # Второй проход с другими рамками только при повреждении исходного контура.
    # Используем тот же свежий PDF и те же параметры. Пробу не подмешиваем к первому варианту.
    retry = {}
    with pymupdf.open(pdf) as drawing:
        for n, decision in inspect_retry(first, trial).items():
            if (
                decision["code"] != "bad_geometry"
                or decision["evidence"].get("side") != "before"
            ):
                continue
            if boxes := kr_plan_gutters.detect(drawing[n - 1]):
                retry[n] = boxes
    repeat = None
    if retry:
        cfg = save(
            out / "alternate-regions.json",
            {"schema": "cad_monolith.plan_regions.v1", "pages": retry},
        )
        axes = run(
            "alternate-axes",
            mono,
            "--pages",
            *sorted(retry),
            "--axes-only",
            "--partial-views",
            "--plan-regions",
            cfg,
        )
        if all(
            any(v["axes"] for v in p["diagnostics"].get("region_candidates", []))
            for p in axes["pages"]
        ):
            repeat = run(
                "alternate", script, *common, "--axes", out / "alternate-axes.json"
            )
    finish(first, trial, pdf, generators, out, neighbours, extra, strategy, repeat)


def select(first, trial, decisions):
    """Отказ на одном листе не удаляет успешные виды соседей."""
    from copy import deepcopy

    original = index(first)
    result = deepcopy(trial)
    blocked = {n for n, decision in decisions.items() if not decision["ok"]}
    result["pages"] = [
        deepcopy(original[p["page"]]) if p["page"] in blocked else p
        for p in result["pages"]
    ]
    return result, blocked


def recheck(first, trial, repeat):
    decisions = inspect_retry(first, trial)
    if repeat is None:
        return decisions
    compatible(first, repeat)
    old, new, alternatives = index(first), index(trial), index(repeat)
    if alternatives.keys() != old.keys():
        raise ValueError("Разные наборы листов")
    for n, decision in decisions.items():
        if (
            decision["code"] == "bad_geometry"
            and decision["evidence"].get("side") == "before"
        ):
            evidence = assess_empty(old[n], new[n], repeat=alternatives[n])
            if evidence["ok"]:
                decisions[n] = evidence
            else:
                decision["evidence"]["repeat_refused"] = evidence["code"]
    return decisions


def retain_levelled_views(chosen, decisions):
    """Новый вид без высот не может стать опорой и сместить существующие тела."""
    for p in chosen["pages"]:
        d = decisions.get(p["page"], {})
        if d.get("code") != "empty_plan_recovered":
            continue
        views = p["diagnostics"]["plan_views"]["views"]
        skipped = [v for v in views if not v.get("tops_mm")]
        d["evidence"]["unlevelled_views"] = skipped
        views[:] = [v for v in views if v.get("tops_mm")]


def finish(
    first, trial, pdf, generators, out, neighbours, extra, strategy, repeat=None
):
    from functools import partial

    from kr_mask_binding import annotate
    from monolith_view_masks import _lines_of, _strokes_of

    sys.path.insert(0, str(generators / "cad_monolith"))
    try:
        from cad_monolith.params import load_params
        from monolith_edge_neighbours import confirm, read_neighbours
        from monolith_plan_heights import add_plan_views
    finally:
        sys.path.pop(0)
    params = load_params(generators / "cad_monolith/params/v1.json")
    with pdf.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if (
        digest != first["source"]["pdf_sha256"]
        or first["params"]["sha256"] != params.sha256
    ):
        raise ValueError("Разные источники")
    seen = {digest}
    for path in neighbours:
        doc = json.loads(path.read_bytes())
        identity = doc["source"]["pdf_sha256"]
        if (
            identity in seen
            or doc["params"] != first["params"]
            or doc["generator_version"] != first["generator_version"]
        ):
            raise ValueError("Повтор или несовместимый соседний том")
        index(doc)
        seen.add(identity)
    compatible(first, trial)
    support = []
    with pymupdf.open(pdf) as drawing:

        def levels(data):
            add_plan_views(
                drawing, data["pages"], _lines_of, partial(_strokes_of, params)
            )

        if neighbours and trial is not first:
            support = confirm(
                drawing,
                params,
                index(trial),
                read_neighbours(neighbours),
                accepted=True,
                pdf_sha256=digest,
            )
            if any(row["accepted"] for row in support):
                levels(trial)
        decisions = recheck(first, trial, repeat)
        chosen, blocked = select(first, trial, decisions)
        if blocked:
            levels(chosen)
    result, proof = annotate(trial)
    retain_levelled_views(chosen, decisions)
    safe, binding = annotate(chosen)
    save(
        out / "evidence.json",
        {
            "accepted": False,
            "additional": extra,
            "methods": strategy,
            "guard": decisions,
            "blocked": sorted(blocked),
            "binding": binding,
            "candidate_binding": proof,
            "support": support,
        },
    )
    save(out / "candidate.json", result)
    save(out / "masks.json", safe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("pdf", "base", "generators", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument(
        "--neighbour-masks", dest="neighbours", action="append", type=Path, default=[]
    )
    parser.add_argument(
        "--foundation-pass",
        action="store_true",
        help="Дополнительный проход по фундаментам для сверки соседнего тома",
    )
    build(**vars(parser.parse_args()))
