"""Контроль совмещения двух корпусов по фундаменту, включая повёрнутый лист."""

import uuid

import pytest

from app.contracts.cad_monolith import MonolithPagesFile
from app.services.cad_mask_site import SiteLayout, assemble


def _page(n: int, rotation: int, start: int) -> dict[str, object]:
    # Второй корпус сдвинут на 60 pt относительно первого на общем плане.
    grids = {}
    marks = []
    for grid in ["1", "2"] if n == 1 else ["2"]:
        x = start + (60 if n == 1 and grid == "2" else 0)
        xs = {f"{i}/{grid}": x + 5 * i for i in range(3)}
        ys = {f"{letter}/{grid}": 10 + 5 * i for i, letter in enumerate("ABC")}
        marks.extend([*xs, *ys])
        grids[grid] = {
            "x_pt": {k: 100 - v if rotation else v for k, v in xs.items()},
            "y_pt": ys,
            "rotation_deg": rotation,
        }
    corners = [(start, 10), (start + 10, 10), (start + 10, 20), (start, 20), (start, 10)]
    return {
        "page": n,
        "status": "ok",
        "sheet": {},
        "diagnostics": {
            "page_size_pt": [100, 100],
            "rotation": rotation,
            "view_scales": {
                f"1.{g}": {"source": "axis_grid", "confirmed": True, "mm_per_pt": 100}
                for g in grids
            },
            "region_candidates": [
                {
                    "roi": 1,
                    "bounds_norm": [0, 0, 1, 1],
                    "axes": None,
                    "building_axes": grids,
                    "line_confirmed_marks": marks,
                }
            ],
        },
        "elements": [
            {
                "id": "p",
                "class": "foundation" if n == 1 else "slab",
                "polygons_pt": [[[(y, 100 - x) if rotation else (x, y) for x, y in corners]]],
                "details": {"roi": 1},
            }
        ],
    }


def test_reference_grid_is_not_a_local_origin() -> None:
    doc = MonolithPagesFile.model_validate(
        {"generator_version": "test", "pages": [_page(1, 0, 5), _page(2, 90, 15)]}
    )
    layout = SiteLayout.model_validate(
        {
            "version": "mask_site.v1",
            "reference": "1.1",
            "pdf": "a" * 64,
            "masks": "b" * 64,
            "levels": [
                {
                    "label": str(n),
                    "zone": "underground" if n == 1 else "tower",
                    "grid": None if n == 1 else "2",
                    "slab_view": f"{n}.1",
                    "top_mm": z,
                    "thickness_mm": None,
                    "vertical_view": None,
                    "vertical_top_mm": None,
                    "note": "",
                }
                for n, z in [(1, -3000), (2, 4500), (2, 8000)]
            ],
        }
    )
    rid, jid = uuid.uuid4(), uuid.uuid4()
    result = assemble(layout, doc, rid, jid)
    assert not result.accepted and len(result.levels) == 3 and len(result.views) == 2
    assert result.views["2.1"].slabs_m[0][0][0] == (6.5, -1)
    scale = doc.pages[1].diagnostics.view_scales["1.2"]
    scale.source = "dimension_chains"
    with pytest.raises(ValueError, match="Масштаб сетки"):
        assemble(layout, doc, rid, jid)
    scale.engine_status = "dimension_checks_passed"
    assert assemble(layout, doc, rid, jid).views == result.views
    region = doc.pages[1].diagnostics.region_candidates[0]
    region.building_axes["2"].x_pt["1/2"] += 1
    with pytest.raises(ValueError, match="Не согласованы"):
        assemble(layout, doc, rid, jid)
    region.marker_warnings.append("1/2: два центра")
    with pytest.raises(ValueError, match="Недостаточно"):
        assemble(layout, doc, rid, jid)
