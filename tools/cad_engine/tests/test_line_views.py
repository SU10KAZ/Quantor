"""Локальные доказательства линейного вида и разделение слоёв без правки PDF."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from cad_monolith.dimension_ticks import Control
from cad_monolith.params import load_params
from cad_monolith.plan_evidence import Line
from monolith_axis_scale import Label
from monolith_layers import Dimension, dimension_edges, dimensions
from monolith_line_views import _levels, _title, cached_frame
from monolith_view_masks import Grid, ScaleError, _check_edges, _plan_scale, process
from outline_control import fixture
from shapely import Polygon, box
from site_ortho import Render, reverse_edges


def test_title_and_numbered_rows_are_independent_sources() -> None:
    start = "План несущих конструкций 3–5"
    tail = "этажей на отм. +8,200 … +14,700"
    title = f"{start} {tail}"
    stamp = [Line(start, (0, 0, 150, 10)), Line(tail, (2, 12, 144, 22))]
    heading = Line(title, (300, 10, 800, 22))
    assert _title([heading, *stamp], start) == title
    assert _title([heading, stamp[0]], start) is None
    stamp[1] = Line(tail.replace("700", "710"), stamp[1].bounds)
    assert _title([heading, *stamp], start) is None
    tag = Line("t=220", (50, 100, 80, 110))
    column = [
        Line(value, (49, y, 81, y + 10))
        for value, y in zip(("+8,200", "+11,300", "+14,700"), (88, 76, 64), strict=True)
    ]
    labels = [
        Line(f"{i} эт.", (23, y, 45, y + 10)) for i, y in enumerate((88, 76, 64), 3)
    ]
    rows: list[dict[str, object]] = []
    assert _levels(title, [*reversed(column), *labels], tag, rows) == {
        "3": 8200,
        "4": 11300,
        "5": 14700,
    }
    assert rows[1]["bounds_pt"] == column[1].bounds
    assert not _levels(title, [*column, *labels, labels[1]], tag, [])
    assert not _levels(title, [*column[::2], *labels], tag, [])
    labels[0], labels[1] = (
        Line("4 эт.", labels[0].bounds),
        Line("3 эт.", labels[1].bounds),
    )
    assert not _levels(title, [*column, *labels], tag, [])


def test_scale_cache_bound_to_pdf_and_cli(tmp_path: Path) -> None:
    data = {
        "pdf_sha256": "a" * 64,
        "source": "axis_grid",
        "confirmed": True,
        "tick_check": {"confirmed": True},
        "status": "dimension_checks_passed",
        "mm_per_pdf_point_fitted": 35,
        "line_frame": {"page": 7},
    }
    raw = json.dumps(data).encode()
    path = tmp_path / "p0007_scale.json"
    path.write_bytes(raw)
    row = {
        "page": 7,
        "scale": {"mm_per_pt": 35, "file_sha256": hashlib.sha256(raw).hexdigest()},
    }
    assert cached_frame(tmp_path, row, "a" * 64) == data["line_frame"]
    with pytest.raises(ValueError, match="different_scale"):
        cached_frame(tmp_path, row, "b" * 64)
    path.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="different_scale_file"):
        cached_frame(tmp_path, row, "a" * 64)


def test_stamp_cannot_confirm_or_hide_conflict() -> None:
    marks = {"1": 0.0, "2": 170.0, "3": 340.0}
    grid: Grid = {"x_pt": marks, "y_pt": marks, "rotation_deg": 0}
    words = [Label(x, -10, 6000) for x in (85, 255)] + [
        Label(-10, y, 6000) for y in (85, 255)
    ]
    with pytest.raises(ScaleError, match="service_dimension"):
        _plan_scale(grid, words, [], [], [(-20, 0, 0, 350)], "1", "A", set())
    with pytest.raises(ScaleError, match="scale_conflict"):
        _plan_scale(
            grid,
            [*words, Label(85, 20, 12000)],
            [],
            [Control(False, 20, 0, 170, 12000)],
            [(40, 10, 90, 30)],
            "1",
            "A",
            set(),
        )


def test_dimension_does_not_authorize_edge_snap() -> None:
    tick = Control(False, 32, 16, 96, 3200)
    assert not dimensions([tick, Control(False, 32, 16, 96, 3300)], 40)
    assert not dimensions([tick], 41)
    bars = dimensions([tick], 40)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=120, height=120)
        page.draw_line((16, 32), (96, 32), width=0.25)
        edges = dimension_edges(page, (0, 0, 120, 120), bars, {"1:0:0:0"})
        page.set_rotation(90)
        assert bars[0].visual(page.rotation_matrix).segment == (88, 16, 88, 96)
    proof: dict[str, object] = {
        "edges": [{"primitive": "1:0:0:0", "side": 0}],
        "suggestion": "possible_opening",
        "edge_match": True,
    }
    shape = Polygon([(16, 32), (96, 32), (96, 80), (16, 80)])
    result = _check_edges(proof, shape, edges)
    assert not result["edge_match"] and result["suggestion"] == "review"
    assert result["source_ring_pt"] is None and proof["edge_match"]
    assert (
        _check_edges(proof, shape, {"1:0:0:0": [Dimension((96, 32, 110, 32), 560)]})
        == proof
    )


@pytest.mark.parametrize("transpose", [True, False])
def test_reverse_keeps_the_crossing_stroke(transpose: bool) -> None:
    pixels = np.full((120, 120), 255, dtype=np.uint8)
    pixels[35, 16:96] = 0
    area = pymupdf.IRect(0, 0, 120, 120)
    scope = box(0, 0, 120, 120)
    bar = Dimension((35, 16, 35, 96) if transpose else (16, 35, 96, 35), 3200)
    render = Render(pixels.T if transpose else pixels, area, 1)
    for kind in ("dimension", "mixed"):
        original = reverse_edges(render, [], scope)
        tagged = reverse_edges(render, [], scope, bars=[bar])
        assert [d.bounds for d in original] == [d.bounds for d in tagged]
        assert len(tagged) == 1
        assert tagged[0].measurement and tagged[0].measurement["layer"] == kind
        # Серый штрих пересекает чёрный: оба перепада непрерывны внутри одной ячейки.
        pixels[32:40, 62] = 100
        pixels[35, 62] = 200


def test_overlapping_views_cannot_own_the_same_shapes() -> None:
    raw, view, _ = fixture(100, "vector", 400)
    with (
        pymupdf.open(stream=raw, filetype="pdf") as doc,
        pytest.raises(ValueError, match="overlapping_views"),
    ):
        process(
            doc,
            doc[0],
            load_params(None),
            [view, {**view, "roi": 2}],
            [],
            "horizontal",
            empty_sheet=False,
        )
