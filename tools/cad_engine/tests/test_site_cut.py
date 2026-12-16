"""Синтетические проверки ортопроекции и сечений в CAD-worker."""

from uuid import NAMESPACE_URL, uuid5

import numpy as np
import pymupdf
from monolith_site import parts
from shapely.geometry import box
from site_contacts_check import View
from site_cut import Cut, audit_cut
from site_elevation import Profile, Storey
from site_ortho import Render, compare, reverse_edges
from site_register import Register
from site_repair import _local


def test_dark_paper_and_unobserved_are_not_hits() -> None:
    for level in (100, 220):
        image = np.full((150, 150), level, dtype=np.uint8)
        render = Render(image, pymupdf.IRect(0, 0, 150, 150), 1)
        assert render.edge(box(10, 10, 110, 110)) == (0, 200)
        assert render.edge(box(-120, -120, -20, -20)) == (0, 0)
        metrics, changes = compare(
            render, [box(10, 10, 110, 110)], box(0, 0, 60, 150), 25, True, None
        )
        assert metrics["samples"] == metrics["unchecked"] == 100
        assert "unchecked_edge" in {d.kind for d in changes}


def test_crossing_lines_do_not_cover_holes() -> None:
    image = np.full((150, 150), 255, dtype=np.uint8)
    image[10:110, 10:110] = 100
    render = Render(image, pymupdf.IRect(0, 0, 150, 150), 1)
    scope = box(0, 0, 150, 150)
    shape = box(10, 10, 110, 110) - box(40, 40, 60, 60)
    metrics, changes = compare(render, [shape], scope, 25, True, None)
    assert metrics["edge_hits"] == 200
    assert metrics["hole_area_mm2"] == 250000
    assert metrics["hole_edges"] == {
        "edge_hits": 0,
        "samples": 40,
        "unchecked": 0,
        "mean_distance_pt": None,
    }
    assert [d.kind for d in changes] == ["weak_hole"]
    assert not reverse_edges(render, [shape], scope)
    image[40:60, 40:60] = 255
    assert reverse_edges(render, [box(10, 10, 110, 110)], scope)
    image[:] = 255
    image[:, ::4] = 0
    hits, checked = render.edge(box(10, 20, 110, 22))
    assert hits <= 2 and checked == 102


def test_directed_section_keeps_hole_and_reverses_asymmetric_plan() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=200)
        profile = Profile(10, 50, 150, 0.01, {0: 150, 3000: 120, 6000: 90}, [], {})
        raw: dict = {
            "line_m": [[0, 1], [10, 1]],
            "view_direction": [0, 1],
            "x_pt": [20, 120],
        }
        slab = parts(box(1, 0, 8, 2) - box(3, 0.5, 4, 1.5))
        cut = Cut.read(raw, page, profile)
        assert cut
        assert sorted(s.bounds for s in cut.slice(slab, 2700, 3000)) == [
            (30, 120, 50, 123),
            (60, 120, 100, 123),
        ]
        reverse = Cut.read({**raw, "view_direction": [0, -1]}, page, profile)
        assert reverse
        assert sorted(s.bounds for s in reverse.slice(slab, 2700, 3000)) == [
            (40, 120, 80, 123),
            (90, 120, 110, 123),
        ]
        assert Cut.read({**raw, "view_direction": [1, 1]}, page, profile) is None
        assert Cut.read({**raw, "x_pt": [20, 80]}, page, profile) is None
        book = Register(pdf, "pdf", "masks", None)
        views: dict[str, View] = {"1.1": {"slabs_m": slab, "verticals_m": []}}
        rows = [
            Storey(
                top_mm=3000,
                thickness_mm=300,
                vertical_top_mm=None,
                slab_view="1.1",
                vertical_view=None,
                label="",
            )
        ]
        audit_cut(book, "1", 1, {}, [profile], rows, views)
        assert not book.views
        for s in cut.slice(slab, 2700, 3000):
            page.draw_rect(s.bounds, color=None, fill=(0, 0, 0))
        audit_cut(book, "1", 1, raw, [profile], rows, views)
        assert book.views["cut/1:1"]["data"]["section_mode"] == "xy_z"
        assert len(book.layers["cut/1:1"]) == 2
        assert not book.issues
        other = Register(pdf, "pdf", "masks", None)
        audit_cut(
            other, "1", 1, {**raw, "view_direction": [0, -1]}, [profile], rows, views
        )
        assert "weak_edge" in {i["code"] for i in other.issues.values()}


def test_repair_replays_section_and_falls_back_to_z_without_direction() -> None:
    with pymupdf.open() as pdf:
        pdf.new_page(width=300, height=240)
        page = pdf.new_page(width=300, height=240)
        for z in (0, 3, 6):
            y = 180 - 10 * z
            page.insert_text((15, y - 8), f"+{z}.000", fontsize=6)
            page.draw_rect((40, y, 210, y + 3), color=None, fill=(0, 0, 0))
        raw: dict = {
            "line_m": [[0, 1], [10, 1]],
            "view_direction": [0, 1],
            "x_pt": [60, 160],
            "grid": "1",
        }
        scene = {
            "accepted": False,
            "masks_sha256": "mask",
            "revision_id": str(uuid5(NAMESPACE_URL, "pdf")),
            "levels": [
                Storey(
                    top_mm=z,
                    thickness_mm=300,
                    vertical_top_mm=None,
                    slab_view="1.1",
                    vertical_view=None,
                    label="",
                )
                for z in (0, 3000, 6000)
            ],
            "views": {"1.1": {"slabs_m": parts(box(1, 0, 8, 2)), "verticals_m": []}},
        }
        data = {
            "scenes": {"1": scene},
            "frames": {"views": {}},
            "passport": {"sections": [{"target": 2, "cut": raw}], "plans": {"1": {}}},
        }
        book = {"pdf": "pdf", "masks": "mask", "views": {"section/1:2": {"page": 2}}}
        change = {"grid": "1", "scope": [], "rule": "suspend"}
        before = _local(book, pdf, data, {}, change)
        assert before["accepted"] is False
        assert before["views"]["cut/1:2"]["data"]["section_mode"] == "xy_z"
        del raw["view_direction"]
        replay = _local(book, pdf, data, {}, change)
        assert set(replay["views"]) == {"section/1:2"}
        assert replay["views"]["section/1:2"]["data"]["section_mode"] == "z_only"
