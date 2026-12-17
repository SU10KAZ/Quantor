"""Сравнить порядок проверки кандидатов на вырез в одном и том же экспорте КР."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NotRequired, TypedDict

from shapely.geometry import Polygon
from site_boundary import Part, _parts, unique_matches

if TYPE_CHECKING:
    from monolith_opening_reviews import Review

Element = TypedDict(
    "Element",
    {"id": str, "class": str, "details": dict[str, object], "polygons_pt": list[Part]},
)


class Reference(TypedDict):
    pdf: str
    openings_pt: dict[str, list[Part] | None]


class Diagnostics(TypedDict, total=False):
    region_candidates: list[dict[str, object]]
    opening_reviews: list[Review]
    opening_review_failed: bool
    view_fallback: str | None


class Page(TypedDict):
    page: int
    elements: list[Element]
    diagnostics: NotRequired[Diagnostics]
    sheet: NotRequired[dict[str, object]]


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


def _is_opening(element: Element) -> bool:
    details = element["details"]
    return element["class"] == "slab_hole" or (
        element["class"] == "review"
        and (
            details.get("origin") == "ring"
            or details.get("reason") in ("missing_opening", "narrow_gap")
        )
    )


def _candidate(element: Element) -> Candidate | None:
    if not _is_opening(element):
        return None
    details = element["details"]
    opening = element["class"] == "slab_hole"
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


class _BindingError(ValueError):
    """Нельзя однозначно определить очередь вида на этой странице."""


def _roi(value: object) -> int:
    if type(value) is not int or value < 1:
        raise _BindingError("invalid_roi")
    return value


def _owner(page: int, details: dict[str, object]) -> int:
    if "view" not in details:
        if "roi" not in details:
            raise _BindingError("missing_binding")
        return _roi(details["roi"])
    view = details["view"]
    if not isinstance(view, str) or not re.fullmatch(r"[1-9][0-9]*\.[1-9][0-9]*", view):
        raise _BindingError("invalid_view")
    source, roi = map(int, view.split("."))
    if source != page:
        raise _BindingError("foreign_page")
    if "roi" in details and _roi(details["roi"]) != roi:
        raise _BindingError("conflicting_view")
    return roi


def _ordinary_views(page: Page) -> dict[int, list[Element]]:
    """Группируем до разбора полигонов: у несвязанных листов иной формат."""
    diag: Diagnostics = page.get("diagnostics", {})
    regions = diag.get("region_candidates")
    declared = {_roi(r.get("roi")) for r in regions or []}
    if regions is not None and len(declared) != len(regions):
        raise _BindingError("duplicate_region")
    result: dict[int, list[Element]] = {}
    seen: set[str] = set()
    for element in page["elements"]:
        opening = _is_opening(element)
        if not opening and element["class"] not in ("slab", "foundation"):
            continue
        roi = _owner(page["page"], element["details"])
        if regions is not None and roi not in declared:
            raise _BindingError("undeclared_roi")
        pool = result.setdefault(roi, [])
        if opening:
            if element["id"] in seen:
                raise ValueError("duplicate_candidate")
            seen.add(element["id"])
            pool.append(element)
    return result


def _line_reviews(page: Page, roi: int) -> tuple[list[Candidate], dict[str, object]]:
    """Только локальный экспорт CLI. Номер вида — из привязки, не из эталона."""
    diag: Diagnostics = page.get("diagnostics", {})
    if diag.get("opening_review_failed"):
        return [], {"status": "BLOCKED", "reason": "opening_review_failed"}
    if "opening_reviews" not in diag:
        return [], {"status": "BLOCKED", "reason": "missing_opening_reviews"}
    regions = diag.get("region_candidates", [])
    view = f"{page['page']}.{roi}"
    if (
        page.get("sheet", {}).get("mode") != "vector_hatch"
        or roi != 1
        or len(regions) != 1
        or type(regions[0].get("roi")) is not int
        or regions[0].get("roi") != roi
        or diag.get("view_fallback")
        or any(
            type(e["details"].get("roi")) is not int
            or e["details"].get("roi") != roi
            or e["details"].get("view", view) != view
            or e["class"] == "shaft_review"
            for e in page["elements"]
        )
    ):
        return [], {"status": "BLOCKED", "reason": "unbound_opening_reviews"}
    marks = diag["opening_reviews"]
    if len(marks) > 256:
        raise ValueError("opening_budget")
    extra: list[Candidate] = []
    kinds: dict[str, str] = {}
    stairs = 0
    for mark in marks:
        kind = mark["kind"]
        if kind == "stairs":
            stairs += 1
            continue
        if kind not in ("symbol", "partial") or mark.get("stair_hold") is not None:
            raise ValueError("invalid_opening_kind")
        ring = [(float(x), float(y)) for x, y in mark["ring_pt"]]
        if (
            not 5 <= len(ring) <= 128
            or ring[0] != ring[-1]
            or not 2 <= mark["strong_sides"] <= 4
            or mark["witnesses"] < 2
        ):
            raise ValueError("invalid_opening_ring")
        (shape,) = _parts([[ring]])
        # То же представление, что в cad_monolith при выдаче shaft_review.
        identity = {
            "kind": kind,
            "ring_pt": ring,
            "strong_sides": mark["strong_sides"],
            "witnesses": mark["witnesses"],
        }
        data = json.dumps(identity, separators=(",", ":"), allow_nan=False).encode()
        key = f"opening-review-{hashlib.sha256(data).hexdigest()[:16]}"
        kinds[key] = kind
        extra.append(Candidate(key, shape, None, False, False))
    return extra, {"kinds": kinds, "excluded_stairs": stairs}


def compare(truth: Reference, masks: Export, budget: int) -> dict[str, object]:
    if (
        not re.fullmatch("[0-9a-f]{64}", truth["pdf"])
        or truth["pdf"] != masks["source"]["pdf_sha256"]
    ):
        raise ValueError("different_pdf")
    if budget < 1 or not truth["openings_pt"]:
        raise ValueError("invalid_plan")
    pages = {p["page"]: p for p in masks["pages"]}
    if any(type(n) is not int or n < 1 for n in pages):
        raise ValueError("invalid_page")
    if len(pages) != len(masks["pages"]):
        raise ValueError("duplicate_page")
    views: dict[str, object] = {}
    indexed: dict[int, dict[int, list[Element]]] = {}
    errors: dict[int, str] = {}
    for key, raw in truth["openings_pt"].items():
        if not re.fullmatch(r"[1-9][0-9]*\.[1-9][0-9]*", key):
            raise ValueError("invalid_view")
        page, roi = map(int, key.split("."))
        source = pages.get(page)
        if source is not None:
            extra, review = _line_reviews(source, roi)
            if page not in indexed and page not in errors:
                try:
                    indexed[page] = _ordinary_views(source)
                except _BindingError as exc:
                    errors[page] = str(exc)
            if page in errors:
                review.setdefault("status", "BLOCKED")
                review.setdefault("reason", errors[page])
                views[key] = {
                    "status": "BLOCKED",
                    "reason": errors[page],
                    "line_review": review,
                }
                continue
        else:
            extra, review = [], {"status": "BLOCKED", "reason": "missing_page"}
        pool = [
            item
            for e in indexed.get(page, {}).get(roi, [])
            if (item := _candidate(e)) is not None
        ]
        expanded = [*pool, *extra]
        if len({c.key for c in expanded}) != len(expanded):
            raise ValueError("duplicate_candidate")
        if raw is None:
            review.setdefault("status", "BLOCKED")
            review.setdefault("reason", "missing_truth")
            views[key] = {"status": "BLOCKED", "line_review": review}
            continue
        # При равенстве сохраняем порядок экспорта. Эталон не участвует в отборе.
        rules = sorted(pool, key=lambda c: not c.confirmed_class)[:budget]
        ranked = sorted(pool, key=lambda c: (not c.labelled, not c.confirmed_class))[
            :budget
        ]
        expected = _parts(raw)
        if "reason" not in review:
            review.update(
                status="MEASURED",
                pool=_measure(expected, expanded, False),
                rules=_measure(
                    expected,
                    sorted(expanded, key=lambda c: not c.confirmed_class)[:budget],
                    False,
                ),
            )
        views[key] = {
            "status": "MEASURED",
            "binding": (
                "missing_page"
                if source is None
                else "bound"
                if roi in indexed[page]
                else "unverified_view"
            ),
            "expected": len(expected),
            "pool": _measure(expected, pool, False),
            "rules": _measure(expected, rules, False),
            "edges": _measure(expected, rules, True),
            "ranked": _measure(expected, ranked, True),
            "line_review": review,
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
