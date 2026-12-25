"""Балки и участки толщины движка в выдаче вида: дополняют маски и не участвуют в привязке."""

import json

import pymupdf
import pytest
from cad_monolith import view_parts
from cad_monolith.elements import El
from cad_monolith.params import load_params
from monolith_line_views import _added
from monolith_view_masks import process
from outline_control import fixture
from shapely import box


def _process() -> tuple[list[dict], dict]:
    raw, view, _ = fixture(100, "vector", 400)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        row, _, _ = process(
            doc, doc[0], load_params(None), [view], [], "horizontal", empty_sheet=False
        )
    return row["elements"], row


def test_parts_are_written_beside_the_same_masks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plain, _ = _process()
    parts = view_parts.Parts(
        [El("bm1", "beam", box(60, 60, 90, 70), {"b_mm": 300, "h_mm": None})],
        log={"beams": {"count": 1}},
    )
    monkeypatch.setattr(view_parts, "extract", lambda *_: parts)
    elements, row = _process()
    beams = [e for e in elements if e["class"] == "beam"]
    assert [e for e in elements if e["class"] != "beam"] == plain
    assert [(e["id"], e["details"]) for e in beams] == [
        ("1-bm1", {"b_mm": 300, "h_mm": None, "roi": 1})
    ]
    assert '"beams": {"count": 1}' in json.dumps(row)


@pytest.mark.parametrize(
    ("kind", "details", "added"),
    [
        ("beam", {"b_mm": 300}, True),
        ("zone", {"mm": 600, "plate_mm": 300}, True),
        ("unresolved_zone", {"mm": 600, "plate_mm": None}, True),
        ("zone", {"mm": 600}, False),
        ("slab", {}, False),
    ],
)
def test_only_engine_parts_stay_out_of_the_binding(
    kind: str, details: dict, added: bool
) -> None:
    assert _added({"class": kind, "details": details}) is added
