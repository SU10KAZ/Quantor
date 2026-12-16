"""Пакетная проверка срезов site_benchmark в CAD без конфигурации по объектам."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import site_fragments
import site_layers
import site_pair_masks
from site_contacts_check import check


def _index(paths: list[Path]) -> dict[str, Path]:
    result = {}
    for path in paths:
        with path.open("rb") as stream:
            result[hashlib.file_digest(stream, "sha256").hexdigest()] = path
    return result


def trial(
    report: Path, pdfs: dict[str, Path], masks: dict[str, Path], out: Path
) -> dict[str, object]:
    data = json.loads(report.read_bytes())
    digest, snapshot = data["pdf"], data["masks"]
    scenes = json.loads(report.with_name("scenes.json").read_bytes())
    if data["accepted"] is not False or any(
        s["accepted"] is not False or s["masks_sha256"] != snapshot
        for s in scenes.values()
    ):
        raise ValueError("different_scene")
    contacts = {grid: check(scene) for grid, scene in scenes.items()}
    pairs = report.with_name("pairs.json")
    if pairs.exists():
        request = json.loads(pairs.read_bytes())
        if (
            request["accepted"] is not False
            or request["pdf"] != digest
            or request["masks_sha256"] != snapshot
        ):
            raise ValueError("different_pairs")
    layers = report.with_name("details.json").exists() or any(
        "held" not in group for group in data["fragment_alignment"]
    )
    out.mkdir()
    (out / "contacts.json").write_text(
        json.dumps({"grids": contacts}, allow_nan=False), encoding="utf-8"
    )
    result: dict[str, object] = {
        "pdf": digest,
        "masks": snapshot,
        "levels": sum(len(scene["levels"]) for scene in scenes.values()),
        "pairs": "not_applicable",
        "layers": "not_applicable",
    }
    if pairs.exists():
        if digest in pdfs:
            site_pair_masks.run(pdfs[digest], pairs, out / "pairs")
            result["pairs"] = "processed"
        else:
            result["pairs"] = "missing_pdf"
    elif (
        not scenes
        and data.get("passport", {}).get("series_views")
        and digest in pdfs
        and snapshot in masks
    ):
        result["fragment_pages"] = site_fragments.run(
            pdfs[digest],
            report.with_name("passport.json"),
            digest,
            snapshot,
            out / "fragments.json",
        )
    if layers:
        if digest not in pdfs:
            result["layers"] = "missing_pdf"
        elif snapshot not in masks:
            result["layers"] = "missing_masks"
        else:
            site_layers.run(pdfs[digest], masks[snapshot], report, out / "layers.json")
            result["layers"] = "processed"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("--pdfs", type=Path, nargs="+", required=True)
    parser.add_argument("--cases", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    start = time.perf_counter()
    reports = sorted(args.benchmark.glob("*/report.json"))
    if not reports:
        parser.error("Нет результатов site_benchmark")
    pdfs = _index(args.pdfs)
    masks = _index([p / "masks.json" for p in args.cases])
    args.out.mkdir()
    results = {
        p.parent.name: trial(p, pdfs, masks, args.out / p.parent.name) for p in reports
    }
    elapsed = round(1000 * (time.perf_counter() - start), 2)
    (args.out / "index.json").write_text(
        json.dumps(
            {"accepted": False, "cases": results, "elapsed_ms": elapsed}, indent=2
        ),
        encoding="utf-8",
    )
    print(len(results), elapsed)


if __name__ == "__main__":
    main()
