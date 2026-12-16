"""Сравнить порядок проверки кандидатов на вырез в одном и том же экспорте КР."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from shapely.geometry import Polygon
from site_boundary import Part, _parts, unique_matches

Element = TypedDict(
    "Element",
    {"id": str, "class": str, "details": dict[str, object], "polygons_pt": list[Part]},
)


class Reference(TypedDict):
    pdf: str
    openings_pt: dict[str, list[Part] | None]


class Page(TypedDict):
    page: int
    elements: list[Element]


class Export(TypedDict):
    source: dict[str, object]
    generator_version: str
    pages: list[Page]


@dataclass(frozen=True)
class Candidate:
    key: str
    raw: Polygon
    fitted: Polygon | None
    labelled: bool
    confirmed_class: bool


def _candidate(element: Element) -> Candidate | None:
    details = element["details"]
    opening = element["class"] == "slab_hole"
    if not opening and not (
        element["class"] == "review"
        and (
            details.get("origin") == "ring"
            or details.get("reason") in ("missing_opening", "narrow_gap")
        )
    ):
        return None
    (shape,) = _parts(element["polygons_pt"])
    proof = details.get("primitive_review")
    fitted = None
    labelled = False
    if (
        isinstance(proof, dict)
        and proof.get("schema") == "cad_monolith.primitive_review.v1"
        and proof.get("edge_match") is True
        and proof.get("ambiguous") == 0
    ):
        labelled = proof.get("suggestion") == "possible_opening"
        ring = proof.get("source_ring_pt")
        if isinstance(ring, list):
            if (
                shape.interiors
                or not 3 <= len(ring) <= 64
                or len(ring) != proof.get("edge_count")
            ):
                raise ValueError("invalid_source_ring")
            (fitted,) = _parts([[ring]])
    return Candidate(element["id"], shape, fitted, labelled, opening)


def _measure(
    truth: list[Polygon], queue: list[Candidate], fit: bool
) -> dict[str, object]:
    shapes = [c.fitted if fit and c.fitted is not None else c.raw for c in queue]
    pairs = unique_matches(truth, shapes)
    return {
        "ids": [c.key for c in queue],
        "selected": len(queue),
        "matched": len(pairs),
        "missed": len(truth) - len(pairs),
        "extra": len(queue) - len(pairs),
        "recall": len(pairs) / len(truth) if truth else None,
        "precision": len(pairs) / len(queue) if queue else None,
        "iou": {
            queue[j].key: truth[i].intersection(shapes[j]).area
            / truth[i].union(shapes[j]).area
            for i, j in pairs.items()
        },
    }


def compare(truth: Reference, masks: Export, budget: int) -> dict[str, object]:
    if (
        not re.fullmatch("[0-9a-f]{64}", truth["pdf"])
        or truth["pdf"] != masks["source"]["pdf_sha256"]
    ):
        raise ValueError("different_pdf")
    if budget < 1 or not truth["openings_pt"]:
        raise ValueError("invalid_plan")
    pages = {p["page"]: p["elements"] for p in masks["pages"]}
    if len(pages) != len(masks["pages"]):
        raise ValueError("duplicate_page")
    views: dict[str, object] = {}
    for key, raw in truth["openings_pt"].items():
        if not re.fullmatch(r"[1-9]\d*\.[1-9]\d*", key):
            raise ValueError("invalid_view")
        if raw is None:
            views[key] = {"status": "BLOCKED"}
            continue
        page, roi = map(int, key.split("."))
        pool = [
            item
            for e in pages.get(page, [])
            if e["details"].get("roi") == roi
            if (item := _candidate(e)) is not None
        ]
        if len({c.key for c in pool}) != len(pool):
            raise ValueError("duplicate_candidate")
        # При равенстве сохраняем порядок экспорта. Эталон не участвует в отборе.
        rules = sorted(pool, key=lambda c: not c.confirmed_class)[:budget]
        ranked = sorted(pool, key=lambda c: (not c.labelled, not c.confirmed_class))[
            :budget
        ]
        expected = _parts(raw)
        views[key] = {
            "status": "MEASURED",
            "expected": len(expected),
            "pool": _measure(expected, pool, False),
            "rules": _measure(expected, rules, False),
            "edges": _measure(expected, rules, True),
            "ranked": _measure(expected, ranked, True),
        }
    return {
        "schema": "opening_ranking.v1",
        "pdf": truth["pdf"],
        "generator": masks["generator_version"],
        "budget_per_view": budget,
        "views": views,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path)
    parser.add_argument("masks", type=Path)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    truth, masks = args.truth.read_bytes(), args.masks.read_bytes()
    result = compare(json.loads(truth), json.loads(masks), args.budget)
    result["truth_sha256"] = hashlib.sha256(truth).hexdigest()
    result["masks_sha256"] = hashlib.sha256(masks).hexdigest()
    text = json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)
    with args.out.open("x", encoding="utf-8") as stream:
        stream.write(text)


if __name__ == "__main__":
    main()
