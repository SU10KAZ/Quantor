"""Подмены сцены при неизменном чертеже. Запуск интерпретатором CAD."""

from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from monolith_site import Frame, parts
from shapely.affinity import translate
from shapely.geometry import box
from site_audit import _crosscheck, _plan
from site_audit_text import schedule
from site_elevation import Profile, Storey
from site_ortho import Basis, Render, back, difference
from site_register import Register, _model_bounds


def _level(top: int) -> Storey:
    return Storey(
        top_mm=top,
        thickness_mm=220,
        vertical_top_mm=None,
        label="К1 · этаж 3",
        slab_view="1.1",
        vertical_view="1.2",
    )


def test_basis_rotation_does_not_follow_pdf_rotation() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=400, height=300)
        raw = box(20, 40, 80, 120)
        frame = Frame((300, 400), (-370, 2010), 35, [0, 0, 1, 1], 90)
        basis: Basis = {
            "size_pt": frame.size_pt,
            "offset_mm": frame.offset_mm,
            "mm_per_pt": 35,
            "rotation": 90,
        }
        model = frame.project(raw, raw=True)
        assert back(model, basis, page).hausdorff_distance(raw) < 1e-8
        assert (
            box(*_model_bounds(page, basis, raw.bounds)).hausdorff_distance(model)
            < 1e-8
        )
        page.set_rotation(90)
        assert (
            box(*_model_bounds(page, basis, (180, 20, 260, 80))).hausdorff_distance(
                model
            )
            < 1e-8
        )
        assert back(model, basis, page).hausdorff_distance(box(180, 20, 260, 80)) < 1e-8
        basis["rotation"] = 0
        try:
            back(model, basis, page)
        except ValueError as exc:
            assert str(exc) == "invalid_projection_basis"
        else:
            raise AssertionError("incorrect_orientation")


def test_displaced_plate_and_filled_hole_are_not_fitted_back() -> None:
    raw = box(10, 10, 100, 100)
    original = raw - box(30, 30, 45, 50)
    assert not difference(translate(original, 0.6), original, 35)
    changed = difference(translate(raw, 2), original, 35)
    assert sorted(d.kind for d in changed) == [
        "model_only",
        "model_only",
        "source_only",
    ]
    assert any(30 < d.bounds[0] < 31 for d in changed)


def test_pdf_ink_independent_from_model() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=200, height=180)
        page.draw_rect((25, 30, 85, 100), color=None, fill=(0.8, 0.8, 0.8))
        render = Render.read(page, (20, 10, 170, 140))
        paper = box(20, 10, 170, 140)
        tone = int(render.gray[70, 50])
        assert not render.fills(box(25, 30, 85, 100), paper, 25, True, tone)[1]
        _, findings = render.fills(box(40, 30, 100, 100), paper, 25, True, tone)
        assert {f.kind for f in findings} == {"pdf_only", "projection_only"}
        assert next(f for f in findings if f.kind == "pdf_only").bounds[2] <= 40
        assert not render.fills(box(40, 30, 100, 100), paper, 25, True, None)[1]


def test_section_compares_floor_before_elevation_and_ignores_unknown_depth() -> None:
    profile = Profile(10, 50, 180, 0.014, {6000: 96, 9000: 54}, [54, 96], {3: 6000})
    row = _level(9000)
    assert profile.check(row)[0].kind == "section_top"
    row["top_mm"] = 6000
    assert profile.check(row)[0].kind == "section_bottom"
    row["thickness_mm"] = None
    assert not profile.check(row)


def test_text_and_repeated_sections_have_distinct_scopes() -> None:
    with TemporaryDirectory() as folder, pymupdf.open() as pdf:
        pdf.new_page(width=200, height=140)
        book = Register(pdf, "pdf", "mask", Path(folder) / "views")
        book.view("pairs:1.2", 1, "pairs", [3000, 6000])
        book.view("pairs:1.1", 1, "pairs", [3000, 6000])
        rows = [_level(3000), _level(6000)]
        rows[1]["label"] = "Этаж 4"
        scene = {
            "levels": rows,
            "views": {"1.2": {"verticals_m": parts(box(0, 0, 0.4, 0.8))}},
        }
        passport = {
            "plans": {"1": {"schedule": {"floors": [3, 4]}}},
            "checks": {
                "1": [
                    {
                        "page": 1,
                        "floor": 3,
                        "status": "match",
                        "top_mm": -3000,
                        "region_id": "id",
                    },
                    {
                        "page": 1,
                        "floor": 4,
                        "status": "context",
                        "top_mm": 8000,
                        "region_id": "ctx",
                    },
                ]
            },
        }
        request = {
            "views": {"1.2": {"page": 1}},
            "columns": {
                "1": [
                    {
                        "region": "id",
                        "quote": "400×800",
                        "size": [400, 800],
                        "count": 2,
                        "kind": "column",
                    }
                ]
            },
        }
        schedule(book, request, scene, passport)
        assert book.checks["matching_sizes"] == book.checks["unique_sections"] == 1
        for row in rows:
            _crosscheck(book, passport, "pairs:1.1", row)
        (issue,) = book.issues.values()
        assert issue["code"] == "ocr_conflict" and issue["levels_mm"] == [3000]
        assert issue["measurement"] and issue["measurement"]["delta"] == 6000


def test_lost_wall_checked_even_when_remaining_plate_aligns() -> None:
    with TemporaryDirectory() as folder, pymupdf.open() as pdf:
        pdf.new_page(width=200, height=140)
        book = Register(pdf, "pdf", "mask", Path(folder) / "views")
        _plan(
            book,
            "1:1.1",
            "1",
            1,
            {
                "rotation": 0,
                "size_pt": (200, 140),
                "offset_mm": (0, 0),
                "mm_per_pt": 25,
            },
            [0, 3000],
            {"slabs_m": parts(box(1, -3, 3, -1)), "verticals_m": []},
            source={
                "page": 1,
                "scale": None,
                "elements": [
                    {
                        "class": "slab",
                        "details": {"view": "1.1"},
                        "polygons_pt": parts(box(40, 40, 120, 120)),
                    },
                    {
                        "class": "vertical",
                        "details": {"view": "1.1"},
                        "polygons_pt": parts(box(60, 60, 80, 90)),
                    },
                    {
                        "class": "vertical",
                        "details": {"view": "1.2"},
                        "polygons_pt": parts(box(130, 60, 160, 90)),
                    },
                ],
            },
        )
        (issue,) = [i for i in book.issues.values() if i["priority"] == "conflict"]
        assert issue["code"] == "source_only" and issue["target"] == "vertical"
        assert issue["levels_mm"] == [0, 3000]
