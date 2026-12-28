"""Одна резервная попытка выделения сетки при локальном импорте КР без разметки."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def plan(base, sha):
    if base["source"]["pdf_sha256"] != sha:
        raise ValueError("Маски другой ревизии")
    pages = {
        p["page"]: [[0.0, 0.0, 1.0, 1.0]]
        for p in base["pages"]
        if p["status"] in {"no_plan", "scale_unconfirmed"}
        and not p["diagnostics"].get("region_candidates")
    }
    return {"schema": "cad_monolith.plan_regions.v1", "pages": pages}


def recovered(original, retry):
    for key in ("generator_version", "params", "source"):
        if original[key] != retry[key]:
            raise ValueError("Смешаны запуски CAD")

    def index(doc):
        by_page = {r["page"]: r for r in doc["pages"]}
        if len(by_page) != len(doc["pages"]):
            raise ValueError("Повтор листа")
        return by_page

    a, b = index(original), index(retry)
    if a.keys() != b.keys():
        raise ValueError("Разный набор листов")
    if any(
        b[n]["elements"] != p["elements"] or b[n]["status"] != "ok"
        for n, p in a.items()
        if p["status"] == "ok"
    ):
        raise ValueError("Изменились ранее прочитанные маски")
    return sorted(
        n
        for n, p in b.items()
        if p["status"] == "ok" and p["elements"] and a[n]["status"] != "ok"
    )


def trial(pdf, base, first, generators, out, columns=False):
    """Только новый каталог, без записи в исходные артефакты и без слияния тел."""
    raw = json.loads(base.read_bytes())
    original = json.loads(first.read_bytes())
    cfg = plan(raw, hashlib.sha256(pdf.read_bytes()).hexdigest())
    if raw["source"] != original["source"]:
        raise ValueError("Разные входные PDF")
    pages = cfg["pages"]
    if columns:
        import pymupdf
        from kr_plan_columns import detect

        with pymupdf.open(pdf) as doc:
            pages = {n: c for n in pages if (c := detect(doc[n - 1]))}
        cfg["pages"] = pages
    if not pages:
        return []
    out.mkdir(mode=0o700, parents=True, exist_ok=False)

    def write(name, obj):
        path = out / name
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return path

    def run(*cmd):
        subprocess.run(
            [sys.executable, *map(str, cmd)],
            check=True,
            timeout=1800,
            stdout=sys.stderr,
        )

    axes = out / "axes.json"
    root = generators / "cad_monolith"
    run(
        "-I",
        root / "run_monolith.py",
        "--pdf",
        pdf,
        "--out",
        axes,
        "--pages",
        *pages,
        "--axes-only",
        "--partial-views",
        "--plan-regions",
        write("regions.json", cfg),
    )
    data = json.loads(axes.read_bytes())
    data["pages"] = [
        p
        for p in data["pages"]
        if any(v["axes"] for v in p["diagnostics"].get("region_candidates", []))
    ]
    if not data["pages"]:
        return []
    new = out / "masks.json"
    run(
        Path(__file__).with_name("monolith_view_masks.py"),
        "--pdf",
        pdf,
        "--generators",
        generators,
        "--params",
        root / "params/v1.json",
        "--axes",
        write("supported.json", data),
        "--masks",
        base,
        "--exclusions",
        write("exclude.json", {r["page"]: [] for r in data["pages"]}),
        "--out",
        new,
    )
    return recovered(original, json.loads(new.read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("pdf", "base", "first", "generators", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--columns", action="store_true")
    print(
        json.dumps({"recovered": trial(**vars(parser.parse_args())), "accepted": False})
    )
