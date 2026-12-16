import hashlib
import json

import pymupdf
import pytest
from cad_monolith.params import load_params
from cad_monolith.version import GENERATOR_VERSION
from monolith_site import parts
from monolith_view_masks import process
from outline_control import fixture
from outline_rank import Export, Reference, compare
from shapely.geometry import box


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
    ref["openings_pt"]["1.1"] = parts(box(*xy))
    row = json.loads(json.dumps(compare(ref, masks, 1)))["views"]["1.1"]
    assert row["ranked"]["matched"] == 0
    assert row["rules"]["ids"] == row["edges"]["ids"]
    (before,) = row["rules"]["iou"].values()
    (after,) = row["edges"]["iou"].values()
    assert before < after and after == pytest.approx(1, abs=1e-5)
    ref["pdf"] = "0" * 64
    with pytest.raises(ValueError, match="different_pdf"):
        compare(ref, masks, 1)
