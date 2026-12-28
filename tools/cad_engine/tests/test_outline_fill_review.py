"""Синтетические PDF, без проектных данных и подмены функций движка."""

import hashlib
import json
from pathlib import Path

import outline_fill_review as review
import pymupdf as pdf
import pytest
from cad_monolith import geometry_source, params
from cad_monolith.axes import Axes
from cad_monolith.line_plans import Plan
from cad_monolith.plan_masks import MaskProfile
from shapely import Polygon, box

WIN = (0.0, 0.0, 160.0, 180.0)
NET = (20.0, 20.0, 140.0, 160.0)
PLAN = Plan(Axes({}, {}, [], []), WIN, NET, WIN)
GRAY = (0.879, 0.879, 0.879)


def _draw(page: pdf.Page) -> None:
    shape = page.new_shape()
    shape.draw_rect(NET)
    shape.draw_rect((40, 40, 70, 70))
    shape.draw_rect((80, 80, 85, 85))
    shape.finish(color=None, fill=GRAY, even_odd=True)
    shape.commit()
    page.draw_rect((30, 30, 36, 36), fill=GRAY, color=None)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("contact", ["none", "vertical", "review"])
def test_visible_cut_is_not_an_opening(rotation: int, contact: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        page.set_rotation(rotation)
        obstacle = box(35, 40, 40, 50)
        result = review._review(
            page,
            PLAN,
            obstacle if contact == "vertical" else Polygon(),
            obstacle if contact == "review" else Polygon(),
            35,
            MaskProfile(),
            verified_result=True,
        )
        assert result["old"] == result["new"] == 1
        cuts = result["cuts"]
        assert isinstance(cuts, list) and len(cuts) == 2
        small, large = sorted(cuts, key=lambda c: not c["small"])
        assert not small["review_candidate"]
        assert large["review_candidate"] == (contact == "none")
        assert large["vertical_contact"] == (contact == "vertical")
        assert large["review_contact"] == (contact == "review")


@pytest.mark.parametrize("ink", [0.0, 1.0])
def test_occlusion(ink: float) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        page.draw_rect((25, 100, 120, 150), fill=(ink,) * 3, color=None)
        with pytest.raises(ValueError, match="visibility_mismatch"):
            review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())


def test_invisible_cut_blocked_independently() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        page.draw_rect((40, 40, 70, 70), fill=(0, 0, 0), color=None)
        result = review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())
        cuts = result["cuts"]
        assert isinstance(cuts, list) and not any(c["review_candidate"] for c in cuts)


@pytest.mark.parametrize("rule", [b"W", b"W*"])
def test_touching_clip_local_only(rule: bytes) -> None:
    original = geometry_source._compound
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        page.draw_rect(NET, color=None, fill=GRAY)
        doc.update_stream(
            page.get_contents()[0],
            (
                b"q 20 20 m 140 20 l 140 160 l 20 160 l 20 80 l "
                b"45 90 l 45 70 l 20 80 l 20 20 l "
                + rule
                + b" n .879 g 0 0 160 180 re f Q\n.879 g 50 50 10 10 re f"
            ),
        )
        if rule == b"W":
            with pytest.raises(ValueError, match="unsupported_clip"):
                review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())
        else:
            result = review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())
            # Чёт-нечет движок читает и сам: его плита обязана совпасть с местным разбором.
            assert result["before"] == []
            assert result["old"] == 1 and result["new"] == 1
            cuts = result["cuts"]
            assert isinstance(cuts, list) and cuts[0]["boundary_contact"]
            assert not cuts[0]["review_candidate"]
        assert geometry_source._compound is original
        assert geometry_source.probe(page, WIN).unsupported == (rule == b"W")


@pytest.mark.parametrize(
    "reason", ["baseline_loss", "transparent_fill", "ambiguous_fill"]
)
def test_refuse_changed_or_cut_material(reason: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        if reason == "transparent_fill":
            page.draw_rect((25, 30, 45, 50), fill=GRAY, fill_opacity=0.5, color=None)
        elif reason == "baseline_loss":
            page.draw_rect((15, 20, 20, 160), fill=(0.84,) * 3, color=None)
        else:
            page.draw_rect((0, 20, 20, 160), fill=GRAY, color=None)
        with pytest.raises(ValueError, match=reason):
            review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())


def test_manifest_and_scale_binding(tmp_path: Path) -> None:
    source, result, manifest = (
        tmp_path / name for name in ("s.pdf", "r.json", "m.json")
    )
    with pdf.open() as doc:
        _draw(doc.new_page(width=160, height=180))
        doc.save(source)
    p = params.load_params(Path(params.__file__).parents[1] / "params/v1.json")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    row = {
        "page": 1,
        "status": "ok",
        "sheet": {"kind": "combined"},
        "diagnostics": {"line_warning": "unstable_perimeter"},
        "scale": {"file_sha256": "wrong"},
    }
    result.write_text(
        json.dumps(
            {
                "pages": [row],
                "params": {"sha256": p.sha256},
                "source": {"pdf_sha256": digest, "pages": [1]},
            }
        )
    )
    (tmp_path / "scales").mkdir()
    (tmp_path / "scales/p0001_scale.json").write_text("{}")
    manifest.write_text(json.dumps({"sha": "wrong"}))
    with pytest.raises(ValueError, match="pdf_sha256"):
        review.review_document(source, result, p, manifest=manifest)
    for exclude, reason in [
        ({"1": [NET]}, "exclusions_or_regions"),
        ({}, "scale_sha256"),
    ]:
        manifest.write_text(
            json.dumps(
                {"sha": digest, "exclude": exclude, "regions": {}, "pages": None}
            )
        )
        assert review.review_document(source, result, p, manifest=manifest) == [
            {"page": 1, "accepted": False, "review_only": True, "refusal": reason}
        ]


@pytest.mark.parametrize("missing", ["X", "Y"])
def test_both_directions_required(missing: str) -> None:
    fit: review._Fit = {
        "confirmed": True,
        "k_x": 35,
        "k_y": 35,
        "mm_per_pdf_point_fitted": 35,
        "alternatives": {"X": [35], "Y": [35]},
        "observations": [
            {"direction": d, "view": "1", "source": "dimension_chains", "inlier": True}
            for d in ("X", "Y")
            if d != missing
        ],
    }
    with pytest.raises(ValueError, match="missing_controls"):
        review._fit(fit, 35, 1, "dimension_chains")
    fit["alternatives"]["X"].append(36)
    with pytest.raises(ValueError, match="ambiguous_scale"):
        review._fit(fit, 35, 1, "dimension_chains")


def test_unverified_vertical_set_holds_all_cuts() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        result = review._review(
            page, PLAN, box(25, 30, 30, 35), Polygon(), 35, MaskProfile()
        )
        assert not result["verified_result"]
        cuts = result["cuts"]
        assert isinstance(cuts, list) and any(c["visible"] for c in cuts)
        assert not any(c["review_candidate"] for c in cuts)


def test_removed_vertical_breaks_result_binding(tmp_path: Path) -> None:
    elements = [{"class": "vertical", "id": name} for name in ("left", "right")]
    row = {"elements": elements}
    digest = hashlib.sha256(json.dumps(row).encode()).hexdigest()
    elements.pop()
    result = tmp_path / "result.json"
    result.write_bytes(json.dumps(row).encode())
    with pytest.raises(ValueError, match="result_sha256"):
        review.review_document(
            tmp_path / "source.pdf",
            result,
            params.load_params(params.DEFAULT_PARAMS_PATH),
            manifest=tmp_path / "input.json",
            expected_result_sha256=digest,
        )


@pytest.mark.parametrize("kind", ["gray", "black", "red", "arc"])
def test_island_or_curved_ink_invalidates_cut(kind: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        if kind == "gray":
            page.draw_rect((50, 50, 52, 52), fill=GRAY, color=None)
        elif kind == "arc":
            page.draw_circle((55, 55), 11, width=0.1)
        else:
            page.draw_circle((55, 55), 11, color=None, fill=(int(kind == "red"), 0, 0))
        result = review._review(
            page, PLAN, Polygon(), Polygon(), 35, MaskProfile(), verified_result=True
        )
        cuts = result["cuts"]
        assert isinstance(cuts, list)
        gap = next(c for c in cuts if not c["small"])
        assert gap["fragment_contact" if kind == "gray" else "primitive_conflict"]
        assert not gap["visible"] and not gap["review_candidate"]


@pytest.mark.parametrize("kind", ["slit", "gray", "black", "red"])
def test_subpixel_strip(kind: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        shape = page.new_shape()
        shape.draw_rect(NET)
        shape.draw_rect((30, 55, 130, 55.2) if kind == "slit" else (25, 40, 135, 70))
        shape.finish(fill=GRAY, color=None, even_odd=True)
        shape.commit()
        page.draw_rect((30, 30, 36, 36), fill=GRAY, color=None)
        if kind != "slit":
            page.draw_rect(
                (30, 55, 130, 55.2),
                fill=GRAY if kind == "gray" else (int(kind == "red"), 0, 0),
                color=None,
            )
        result = review._review(
            page, PLAN, Polygon(), Polygon(), 35, MaskProfile(), verified_result=True
        )
        cuts = result["cuts"]
        assert isinstance(cuts, list) and len(cuts) == 1
        assert not cuts[0]["visible"] and not cuts[0]["review_candidate"]


@pytest.mark.parametrize(
    ("count", "reason"),
    [(400, "xor_budget"), (1100, "contour_budget"), (4200, "primitive_budget")],
)
def test_budget_before_probe(count: int, reason: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        doc.update_stream(
            page.get_contents()[0], b".879 g " + b"20 20 1 1 re " * count + b"f*"
        )
        with pytest.raises(ValueError, match=reason):
            review._review(page, PLAN, Polygon(), Polygon(), 35, MaskProfile())


def test_both_renders_budgeted_before_first_pass() -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=1600, height=1550)
        with pytest.raises(ValueError, match="raster_budget"):
            review._budget(page, (0, 0, 1600, 1550))


def test_forged_params_hash(tmp_path: Path) -> None:
    original = params.load_params(params.DEFAULT_PARAMS_PATH)
    forged = params.Params({}, original.sha256, original.version)
    source, result, manifest = (
        tmp_path / name for name in ("s.pdf", "r.json", "m.json")
    )
    source.write_bytes(b"pdf")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.write_text(json.dumps({"sha": digest}))
    result.write_text(
        json.dumps(
            {"source": {"pdf_sha256": digest}, "params": {"sha256": forged.sha256}}
        )
    )
    with pytest.raises(ValueError, match="params_sha256"):
        review.review_document(source, result, forged, manifest=manifest)


@pytest.mark.parametrize("offset", [0.0, 0.125, 0.375, 0.625])
def test_subpixel_arc_at_cut_edge_is_not_ignored(offset: float) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=180)
        _draw(page)
        page.draw_circle((40.2 + offset, 56.0), 0.08, width=0.02, color=(1, 0, 0))
        result = review._review(
            page, PLAN, Polygon(), Polygon(), 35, MaskProfile(), verified_result=True
        )
        cuts = result["cuts"]
        assert isinstance(cuts, list)
        large = next(c for c in cuts if not c["small"])
        assert large["primitive_conflict"] and not large["visible"]
        assert not large["review_candidate"]


@pytest.mark.parametrize(
    "reason",
    [
        "opening_unconfirmed",
        "pit_or_opening",
        "underlay_edge",
        "slab_unconfirmed",
        "slab_edge_gap",
        "key_plan",
        "unhatched_strip",
    ],
)
def test_engine_review_reasons_block_the_cut_but_do_not_refuse(reason: str) -> None:
    def element(cls: str, x: float) -> dict[str, object]:
        ring = [[x, 10], [x + 5, 10], [x + 5, 15], [x, 15]]
        return {"class": cls, "polygons_pt": [[ring]], "details": {"reason": reason}}

    row = {"elements": [element("vertical", 10), element("review", 30)]}
    vertical, uncertain = review._verticals(row, box(0, 0, 100, 100))
    assert vertical.bounds == (10, 10, 15, 15) and uncertain.bounds == (30, 10, 35, 15)
