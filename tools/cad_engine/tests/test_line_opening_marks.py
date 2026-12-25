"""Неподтверждённый знак проёма и отметка верха плиты на линейном плане."""

import pymupdf
import pytest
from cad_monolith import line_plans
from cad_monolith.params import Params
from cad_monolith.plan_evidence import Line
from monolith_line_views import Frame, Grid, bind

_TITLE = "План несущих конструкций 3 этажа на отм. +9,000"
_SHEET = [0.0, 0.0, 200.0, 200.0]


@pytest.mark.parametrize(
    ("extra", "kept"),
    [
        (None, True),
        (("review", {"reason": "opening_unconfirmed"}), True),
        (("review", {"reason": "opening_unconfirmed", "outside": True}), False),
        (("review", {"reason": "pit_or_opening"}), False),
        (("review", {}), False),
        (("zone", {}), False),
    ],
)
def test_unconfirmed_opening_keeps_the_slab_level(
    monkeypatch: pytest.MonkeyPatch,
    extra: tuple[str, dict[str, object]] | None,
    kept: bool,
) -> None:
    monkeypatch.setattr(line_plans, "is_line_plan", lambda _page: True)
    axes: Grid = {
        "x_pt": {"1/1": 20.0, "1/2": 180.0},
        "y_pt": {"1/А": 20.0, "1/Б": 180.0},
        "rotation_deg": 0.0,
    }
    slab = [[10, 10], [190, 10], [190, 150], [10, 150], [10, 10]]
    mark = [[90, 40], [100, 40], [100, 50], [90, 50], [90, 40]]
    elements = [{"id": "s", "class": "slab", "polygons_pt": [[slab]], "details": {}}]
    if extra:
        kind, details = extra
        elements.append(
            {
                "id": "extra",
                "class": kind,
                "polygons_pt": [[mark]],
                "details": dict(details),
            }
        )
    row = {
        "status": "ok",
        "sheet": {"kind": "combined", "mode": "vector_hatch", "title": _TITLE},
        "axes": axes,
        "scale": {
            "status": "confirmed",
            "engine_status": "dimension_checks_passed",
            "source": "axis_grid",
            "mm_per_pt": 35.0,
        },
        "elements": elements,
        "diagnostics": {
            "rotation": 0,
            "page_size_pt": [200.0, 200.0],
            "window_pt": _SHEET,
        },
    }
    lines = [
        Line(_TITLE, (10, 180, 190, 190)),
        Line("+9,000", (58, 68, 82, 78)),
        Line("t=200", (60, 80, 80, 90)),
    ]
    proof: Frame = {"page": 1, "clip": _SHEET, "window": _SHEET, "axes": axes}
    with pymupdf.open() as document:
        page = document.new_page(width=200, height=200)
        bind(page, row, Params({}, "", ""), lines, proof)
    evidence = row["diagnostics"]["plan_evidence"]
    assert evidence["thickness_mm"] == [200]
    assert evidence["tops_mm"] == ({"3": 9000} if kept else {})
    assert evidence["conflict"] is not kept
