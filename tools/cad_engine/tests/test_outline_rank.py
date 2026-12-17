import hashlib
import json

import pymupdf
import pytest
from cad_monolith.params import load_params
from cad_monolith.version import GENERATOR_VERSION
from monolith_site import parts
from monolith_view_masks import process
from outline_control import fixture
from outline_rank import Diagnostics, Export, Reference, compare
from shapely.geometry import box


def test_line_reviews_are_separate_from_holes_and_stairs() -> None:
    pdf = "b" * 64
    diag: Diagnostics = {"region_candidates": [{"roi": 1}], "opening_reviews": []}
    for x, kind in enumerate(("symbol", "partial", "stairs")):
        diag["opening_reviews"].append(
            {
                "kind": kind,
                "ring_pt": [
                    list(p) for p in box(x * 2, 0, x * 2 + 1, 1).exterior.coords
                ],
                "strong_sides": 0 if kind == "stairs" else 3,
                "witnesses": 2,
            }
        )
    masks: Export = {
        "generator_version": "test",
        "source": {"pdf_sha256": pdf},
        "pages": [
            {
                "page": 7,
                "sheet": {"mode": "vector_hatch"},
                "diagnostics": diag,
                "elements": [
                    {
                        "id": "hole",
                        "class": "slab_hole",
                        "details": {"roi": 1},
                        "polygons_pt": parts(box(10, 0, 11, 1)),
                    }
                ],
            }
        ],
    }
    ref: Reference = {
        "pdf": pdf,
        "openings_pt": {
            "7.1": parts(box(0, 0, 1, 1)) + parts(box(4, 0, 5, 1)),
            "7.2": [],
            "8.1": [],
        },
    }
    views = json.loads(json.dumps(compare(ref, masks, 2)))["views"]
    row = views["7.1"]
    assert row["pool"]["ids"] == ["hole"] and row["pool"]["missed"] == 2
    trial = row["line_review"]
    assert trial["excluded_stairs"] == 1
    assert list(trial["kinds"].values()) == ["symbol", "partial"]
    assert trial["pool"]["selected"] == 3 and trial["pool"]["matched"] == 1
    assert trial["pool"]["missed"] == 1 and trial["pool"]["extra"] == 2
    assert trial["rules"]["ids"] == trial["pool"]["ids"][:2]
    assert views["7.2"]["line_review"]["reason"] == "unbound_opening_reviews"
    assert views["8.1"]["line_review"]["reason"] == "missing_page"

    def report() -> dict[str, object]:
        rows = json.loads(json.dumps(compare(ref, masks, 2)))["views"]
        result: dict[str, object] = rows["7.1"]["line_review"]
        return result

    ref["openings_pt"]["7.1"] = None
    assert report() == {
        "status": "BLOCKED",
        "reason": "missing_truth",
        "kinds": trial["kinds"],
        "excluded_stairs": 1,
    }
    ref["openings_pt"]["7.1"] = []
    assert report()["status"] == "MEASURED"
    diag["opening_reviews"].append(diag["opening_reviews"][0])
    with pytest.raises(ValueError, match="duplicate_candidate"):
        report()
    diag["opening_reviews"].clear()
    assert report()["status"] == "MEASURED"
    del diag["opening_reviews"]
    assert report()["reason"] == "missing_opening_reviews"
    diag["opening_review_failed"] = True
    assert report()["reason"] == "opening_review_failed"


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ({"view": "1.2", "roi": 1}, "conflicting_view"),
        ({"view": "2.1"}, "foreign_page"),
        ({"view": "1.01"}, "invalid_view"),
        ({"roi": True}, "invalid_roi"),
        ({"roi": None, "view": "1.2"}, "invalid_roi"),
        ({"roi": 3}, "undeclared_roi"),
        ({}, "missing_binding"),
    ],
)
def test_ordinary_queue_checks_both_keys_on_its_page(
    bad: dict[str, object], reason: str
) -> None:
    pdf = "d" * 64
    shape = parts(box(0, 0, 1, 1))
    ref: Reference = {
        "pdf": pdf,
        "openings_pt": {"1.1": [], "1.2": shape, "2.1": shape, "3.1": shape},
    }
    masks: Export = {
        "generator_version": "test",
        "source": {"pdf_sha256": pdf},
        "pages": [
            {
                "page": n,
                "diagnostics": {"region_candidates": [{"roi": 1}, {"roi": 2}]},
                "elements": [
                    {
                        "id": "hole",
                        "class": "slab_hole",
                        "details": {"view": f"{n}.{3 - n}"},
                        "polygons_pt": shape,
                    }
                ],
            }
            for n in (1, 2)
        ],
    }
    elements = masks["pages"][0]["elements"]
    elements.append(
        {"id": "s", "class": "slab", "details": {"roi": 1}, "polygons_pt": shape}
    )
    rows = json.loads(json.dumps(compare(ref, masks, 1)))["views"]
    assert rows["1.1"]["binding"] == "bound" and rows["1.1"]["pool"]["ids"] == []
    assert rows["1.2"]["rules"]["matched"] == rows["2.1"]["rules"]["matched"] == 1
    assert (
        rows["3.1"]["binding"] == "missing_page" and rows["3.1"]["pool"]["missed"] == 1
    )
    elements[0]["details"] = bad
    rows = json.loads(json.dumps(compare(ref, masks, 1)))["views"]
    for key in ("1.1", "1.2"):
        assert rows[key]["status"] == "BLOCKED" and rows[key]["reason"] == reason
        assert "pool" not in rows[key]
    assert rows["2.1"]["pool"]["ids"] == ["hole"]


def test_same_candidate_budget_on_vector_plan() -> None:
    pdf, view, truth = fixture(100, "vector", 450)
    k = 2540 / 72
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        page = doc[0]
        # Подписанная рамка без вычитания и слегка сдвинутый штрих вокруг выреза.
        xy = [n / k + 0.1 for n in truth.interiors[0].bounds]
        page.draw_rect(xy)
        frame = box(320, 320, 380, 380)
        page.draw_rect(frame.bounds)
        page.insert_text((330, 350), "shaft")
        raw = doc.tobytes(no_new_id=True)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        result, _, _ = process(
            doc, doc[0], load_params(None), [view], [], "horizontal", empty_sheet=False
        )
    digest = hashlib.sha256(raw).hexdigest()
    masks: Export = {
        "generator_version": GENERATOR_VERSION,
        "source": {"pdf_sha256": digest},
        "pages": [{"page": 1, "elements": json.loads(json.dumps(result["elements"]))}],
    }
    ref: Reference = {
        "pdf": digest,
        "openings_pt": {"1.1": parts(frame), "2.1": parts(frame), "3.1": None},
    }
    rows = json.loads(json.dumps(compare(ref, masks, 1)))["views"]
    row = rows["1.1"]
    assert row["pool"]["matched"] == 1 and row["pool"]["selected"] == 2
    assert row["rules"]["matched"] == row["edges"]["matched"] == 0
    assert row["ranked"]["matched"] == row["ranked"]["selected"] == 1
    assert rows["2.1"]["pool"]["missed"] == 1
    assert rows["3.1"]["status"] == "BLOCKED"
    # Обратная разметка: подпись может ввести в заблуждение.
    left, top, right, bottom = xy
    ref["openings_pt"]["1.1"] = parts(box(left, top, right, bottom))
    row = json.loads(json.dumps(compare(ref, masks, 1)))["views"]["1.1"]
    assert row["ranked"]["matched"] == 0
    assert row["rules"]["ids"] == row["edges"]["ids"]
    (before,) = row["rules"]["iou"].values()
    (after,) = row["edges"]["iou"].values()
    assert before < after and after == pytest.approx(1, abs=1e-5)
    ref["pdf"] = "0" * 64
    with pytest.raises(ValueError, match="different_pdf"):
        compare(ref, masks, 1)
