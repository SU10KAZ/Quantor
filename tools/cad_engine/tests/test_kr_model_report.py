"""Одна геометрия, две грани разрыва и пропуск в исходных данных."""

from uuid import UUID

import pytest
from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from kr_gap_series import series
from kr_ifc_audit_contacts import Prism
from kr_model_report import report, source_views
from shapely import box


def example():
    u = UUID(int=10)
    none = {"count": 0, "volume_m3": 0, "without_volume": 0}
    views = [
        {
            "view": str(i),
            "title": None,
            "common_axes": (3, 3),
            "residual_mm": 0,
            "frame": "volume",
            "frame_note": None,
        }
        for i in [1, 2, 3]
    ]
    model = CadSheetBuildingRead(
        revision_id=u,
        job_id=u,
        document_id=u,
        filename="sample.pdf",
        source_sha256="a" * 64,
        masks_sha256="b" * 64,
        generator_version="test",
        note="",
        grid_release_id=None,
        views_total=3,
        views_seated=3,
        reference="1",
        residual_mm=0,
        views=views,
        floors=[
            {
                "view": str(i),
                "frame": "volume",
                "floor": i,
                "top_mm": z,
                "slabs": [],
                "verticals": None,
                "vertical_gaps": [],
            }
            for i, z in [(1, 0), (3, 5000)]
        ],
        shapes_m={},
        verticals_m={},
        excluded={},
        slabs_m3=0,
        verticals_m3=0,
        volume_gap_m3=0,
        omitted_zones=none,
        omitted_beams=none,
        omitted_capitals=none,
    )

    def page(i, z):
        view = {"tops_mm": [z], "source": "title"}
        if i == 1:
            view.update(
                uprights={"v1": [{"above": "3", "reason": "above_plate_missing"}]}
            )
        return {
            "page": i,
            "status": "ok",
            "sheet": {},
            "diagnostics": {"plan_views": {"views": [view]}},
        }

    doc = MonolithPagesFile(
        generator_version="test",
        pages=[page(i, z) for i, z in [(1, 0), (2, 2500), (3, 5000), (4, 3200)]],
    )
    prisms = [
        Prism(i, "volume", False, z, z + 1000, box(0, 0, 1000, 1000), True)
        for i, z in enumerate([0, 5000])
    ]
    rows = [
        {
            "gid": str(p.index),
            "view": str(1 + p.index * 2),
            "z0": p.bottom,
            "z1": p.top,
            "volume": 1.0,
            "bottom": {"neighbors": []},
            "top": {"neighbors": []},
        }
        for p in prisms
    ]
    return model, doc, rows, prisms


def test_missing_source_floor_visible_in_both_directions():
    m, d, r, p = example()
    data = report(m, d, "g", r, p)
    assert data["body_sum_m3"] == 2
    assert data["face_counts"] == {"boundary": 2, "clearance": 2}
    assert list(data["intervals"]) == ["volume:1000:5000"]
    item = data["intervals"]["volume:1000:5000"]
    assert item["code"] == "source_levels_missing_in_model"
    assert item["levels"] == [] and item["source_only"] == [
        {"view": "2", "top_mm": 2500}
    ]
    assert "4" not in data["source_views"]
    for f in data["faces"]:
        if f["code"] == "clearance":
            assert f["view_links"] == [
                {"view": "1", "above": "3", "reason": "above_plate_missing", "parts": 1}
            ]
            assert f["gap_mm"] == 4000 and f["coverage"] == 1
    assert not data["accepted"]


def test_no_guess_without_masks_and_reject_mismatch():
    m, d, r, p = example()
    assert report(m, None, "g", r, p)["source_views"] == {}
    d.pages.pop(0)
    with pytest.raises(ValueError):
        source_views(m, d)
    r[0]["volume"] = 2
    with pytest.raises(ValueError):
        report(m, None, "g", r, p)
    r[0]["gid"] = r[1]["gid"]
    with pytest.raises(ValueError):
        report(m, None, "g", r, p)


def test_series_transitive_unique_stable_and_separate():
    first = {
        "group": "g",
        "frame": "volume",
        "side": "top",
        "code": "clearance",
        "gid": "a",
        "view": "1",
        "z_mm": -3,
        "gap_mm": 7,
    }
    rows = [
        first,
        dict(first, gid="c", z_mm=1, gap_mm=3),
        dict(first, gid="b", z_mm=-1, gap_mm=5),
        first,
        dict(first, frame="building"),
        dict(first, side="bottom"),
        dict(first, group="b"),
        {"code": "boundary"},
    ]
    got = series(iter(rows))
    assert got == series(reversed(rows)) and len(got) == 4
    assert got[0]["gids"] == ["a", "b", "c"] and got[0]["count"] == 3
    for extra in [
        {"view": "2"},
        {"z_mm": False},
        {"gap_mm": 0},
        {"side": " "},
        {"group": []},
    ]:
        with pytest.raises(ValueError):
            series([first, first | extra])
