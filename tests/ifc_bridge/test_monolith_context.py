"""Синтетические маски монолита, привязка отметок и локальная выгрузка IFC."""

import json
from hashlib import sha256
from math import inf, nan
from pathlib import Path

import pytest

from tools.ifc_bridge import (
    MonolithPagesContextProvider,
    MonolithPilotReport,
    run_monolith_pilot,
)
from tools.ifc_core import GridAxis, ScaleEvidence, SheetContext, stable_global_id

_Data = dict[str, object]
_SCHEMA = "cad_monolith.pages.v1"
_PLATE: _Data = {"confirmed": True, "mm": 250, "top_mm": 3000, "labels_mm": [250, 250]}
_CLEAR: _Data = {"confirmed": False, "mm": 200, "top_mm": 3000}
# 4 × 1 + 2 × 2 = 8 м². Верхняя перекладина длиннее нижней.
_L = [[10, 20], [410, 20], [410, 120], [210, 120], [210, 320], [10, 320], [10, 20]]
_SLAB: _Data = {"id": "test-slab", "class": "slab", "polygons_pt": [[_L]]}


def _rect(x: int, y: int, side: int) -> list[list[int]]:
    return [[x, y], [x + side, y], [x + side, y + side], [x, y + side], [x, y]]


# (3 × 3 − 1) + (2 × 2 − 1) = 11 м², оба отверстия сквозные.
_FOUNDATION: _Data = {
    "id": "test-base",
    "class": "foundation",
    "polygons_pt": [
        [_rect(450, 20, 300), _rect(550, 120, 100)],
        [_rect(800, 20, 200), _rect(850, 70, 100)],
    ],
}


def _view(plate: _Data = _PLATE) -> _Data:
    return {
        "view": "v1",
        "title": "Синтетический план",
        "floors": [2],
        "tops_mm": [3000],
        "plates": {"test-slab": plate},
    }


def _page(
    *,
    views: list[_Data] | None = None,
    elements: list[_Data] | None = None,
    size: object = (1100, 500),
    **plan_options: object,
) -> _Data:
    return {
        "page": 1,
        "status": "ok",
        "scale": {"status": "confirmed", "mm_per_pt": 10, "source": "dimensions"},
        "axes": {"x_mm": {"1": 0}, "y_mm": {"A": 1000}},
        "elements": [_SLAB] if elements is None else elements,
        "diagnostics": {
            "page_size_pt": size,
            "plan_views": {
                "views": [_view()] if views is None else views,
                **plan_options,
            },
        },
    }


def _two_slabs(*, mixed: bool) -> _Data:
    if mixed:
        base = {**_PLATE, "confirmed": False}
        views = [{**_view(), "plates": {"test-slab": _PLATE, "test-base": base}}]
    else:
        base = {**_PLATE, "top_mm": 0}
        views = [_view(), {"key": "v2", "tops_mm": [0], "plates": {"test-base": base}}]
    return _page(views=views, elements=[_SLAB, _FOUNDATION, {"class": "beam"}])


def _payload(*pages: _Data) -> _Data:
    return {
        "schema": _SCHEMA,
        "source": {"pdf_sha256": "ab" * 32},
        "pages": list(pages),
    }


def _write(tmp_path: Path, payload: _Data) -> Path:
    path = tmp_path / "synthetic-project.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _context(page: _Data) -> SheetContext:
    provider = MonolithPagesContextProvider.from_dict(_payload(page))
    (sheet,) = provider.load_contexts("rev")
    return sheet


def _assert_blocked(
    tmp_path: Path, page: _Data, *, allow_unconfirmed_clear: bool = True
) -> MonolithPilotReport:
    out = tmp_path / "out"
    report = run_monolith_pilot(
        _write(tmp_path, _payload(page)),
        out,
        allow_unconfirmed_clear=allow_unconfirmed_clear,
    )
    assert not report.complete and report.resolved_count == 0
    assert report.auto_parsed_plates == report.confirmed_plates == 0
    assert report.slabs_total == 1
    assert report.true_review_items == report.review_queue_count
    assert report.review_queue_count == sum(report.review_statuses.values()) > 0
    assert report.verification_ok is report.moscow_content_verified is None
    assert report.disallowed_entities == () and report.schema_issues_count == 0
    assert report.total_volume_m3 == 0.0
    assert not list(out.glob("*.ifc"))
    assert "Вопросы инженеру" in (out / "mono-1_report.html").read_text(
        encoding="utf-8"
    )
    return report


def test_context_profiles_axes_and_y_direction() -> None:
    sheet = _context(_two_slabs(mixed=False))
    assert (sheet.document_sha256, sheet.revision_id) == ("ab" * 32, "rev")
    assert (sheet.page, sheet.width_pt, sheet.height_pt) == (1, 1100, 500)
    assert sheet.issues == ()
    first, second = sheet.views
    assert (first.view_key, second.view_key) == ("v1", "v2")
    assert first.title == "Синтетический план"
    assert first.storey == "L2" and second.storey == "Z0"
    assert first.axes == (GridAxis("1", "x", 0), GridAxis("A", "y", 1000))
    assert first.scale == ScaleEvidence(10, "dimensions", True)
    (slab,) = first.slabs
    assert slab.confirmed and slab.issue_reason is None
    assert (slab.kind, slab.top_mm, slab.thickness_mm) == ("floor_slab", 3000, 250)
    assert slab.outer_mm == (
        (100, 4800),
        (4100, 4800),
        (4100, 3800),
        (2100, 3800),
        (2100, 1800),
        (100, 1800),
    )
    (base,) = second.slabs
    assert base.kind == "foundation_slab" and base.top_mm == 0 and base.confirmed
    assert base.holes_mm[0][0] == (5500, 3800)
    ((outer, (hole,)),) = base.extra_profiles_mm
    assert outer[0] == (8000, 4800) and hole[0] == (8500, 4300)


def test_hash_fallback_and_marks_across_pages(tmp_path: Path) -> None:
    other = {
        **_page(),
        "page": 2,
        "scale": {"confirmed": True, "mm_per_pt": 10},
        "axes": {"x_mm": {"1": 50, "2": inf}},
    }
    payload = {**_payload(_page(), other), "source": {"pdf_sha256": "x" * 64}}
    path = _write(tmp_path, payload)
    provider = MonolithPagesContextProvider.from_path(path)
    first, second = provider.load_contexts("A")
    assert (
        first.document_sha256
        == second.document_sha256
        == sha256(path.read_bytes()).hexdigest()
    )
    assert first.views[0].slabs[0].mark != second.views[0].slabs[0].mark
    assert second.views[0].axes == (GridAxis("1", "x", 50),)
    assert second.views[0].scale and second.views[0].scale.confirmed
    assert provider.load_contexts("B")[0].revision_id == "B"
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    other_provider = MonolithPagesContextProvider.from_dict(payload)
    assert (
        other_provider.load_contexts("A")[0].document_sha256
        == sha256(canonical.encode()).hexdigest()
    )


def test_wrong_schema_and_page_rejected() -> None:
    with pytest.raises(ValueError, match="schema"):
        MonolithPagesContextProvider.from_dict({"schema": "cad_monolith.pages.v2"})
    for number in (True, 0, -1, 1.0, "1"):
        with pytest.raises(ValueError, match="page"):
            _context({**_page(), "page": number})


def test_distinct_ids_keep_unique_marks_after_case_normalization() -> None:
    page = _page(
        views=[_view(), {"key": "v2", "plates": {"TEST-SLAB": _PLATE}}],
        elements=[_SLAB, {**_FOUNDATION, "id": "TEST-SLAB"}],
    )
    first, second = _context(page).views
    assert first.slabs[0].mark.upper() != second.slabs[0].mark.upper()


def test_ifc_preserves_profiles_and_y_direction(tmp_path: Path) -> None:
    path = _write(tmp_path, _payload(_two_slabs(mixed=False)))
    report = run_monolith_pilot(path, tmp_path)
    assert report.resolved_count == 2 and not report.review_queue_count
    assert report.disallowed_entities == ()
    ifc = (tmp_path / "mono-1.ifc").read_text(encoding="ascii")
    assert ifc.count("=IFCSLAB(") == 2 and ".BASESLAB." in ifc
    assert ifc.count("=IFCEXTRUDEDAREASOLID(") == 3
    assert ifc.count("=IFCARBITRARYPROFILEDEFWITHVOIDS(") == 2
    assert "(4100.0,4800.0)" in ifc and "(4100.0,200.0)" not in ifc
    html = (tmp_path / "mono-1_report.html").read_text(encoding="utf-8")
    assert "Профиль IFC Москвы" in html
    assert "2.000000 м³" in html and "2.750000 м³" in html


@pytest.mark.parametrize("mixed", [False, True])
def test_verified_monolith_pilot(tmp_path: Path, mixed: bool) -> None:
    pytest.importorskip("ifcopenshell")
    path = _write(tmp_path, _payload(_two_slabs(mixed=mixed)))
    out = tmp_path / "out"
    report = run_monolith_pilot(path, out, alias="pilot-2")
    assert report.pages_total == 1 and report.views_total == (1 if mixed else 2)
    assert report.slabs_total == report.resolved_count == 2
    assert report.confirmed_plates == (1 if mixed else 2)
    assert report.auto_parsed_plates == int(mixed)
    assert report.true_review_items == report.review_queue_count == 0
    assert report.review_statuses == {}
    assert report.complete
    assert report.verification_ok is True and report.moscow_content_verified is True
    assert report.disallowed_entities == () and report.schema_issues_count == 0
    assert report.total_volume_m3 == pytest.approx(4.75, abs=1e-9)
    assert "Профиль IFC Москвы" in (out / "pilot-2_report.html").read_text(
        encoding="utf-8"
    )


def test_strict_mode_exports_only_confirmed_and_summary_is_anonymous(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, _payload(_two_slabs(mixed=True)))
    report = run_monolith_pilot(
        path, tmp_path, write_html_report=False, allow_unconfirmed_clear=False
    )
    assert report.resolved_count == 1 and report.review_statuses == {"missing": 1}
    assert report.confirmed_plates == 1 and report.auto_parsed_plates == 0
    assert report.true_review_items == 1
    assert not report.complete
    assert not (tmp_path / "mono-1_report.html").exists()
    ifc = (tmp_path / "mono-1.ifc").read_text(encoding="ascii")
    assert "ReferenceView_V1.2" in ifc and ifc.count("=IFCSLAB(") == 1
    assert "test-slab" in ifc and "test-base" not in ifc
    summary = json.loads(report.to_json())
    assert summary["alias"] == "mono-1" and summary["resolved_count"] == 1
    assert {k: v for k, v in summary.items() if isinstance(v, (str, list, dict))} == {
        "alias": "mono-1",
        "review_statuses": {"missing": 1},
        "disallowed_entities": [],
    }


def test_clear_unconfirmed_plate_enters_model_with_provenance(tmp_path: Path) -> None:
    page = _page(views=[_view(_CLEAR)])
    (slab,) = _context(page).views[0].slabs
    assert slab.confirmed and slab.issue_reason is None
    assert (slab.thickness_mm, slab.top_mm) == (200, 3000)
    assert slab.evidence_ids[0].startswith("auto_parsed:")

    report = run_monolith_pilot(_write(tmp_path, _payload(page)), tmp_path)
    assert report.resolved_count == report.auto_parsed_plates == 1
    assert report.confirmed_plates == report.true_review_items == 0
    assert report.review_queue_count == 0 and not report.review_statuses
    assert (tmp_path / "mono-1.ifc").read_text(encoding="ascii").count("=IFCSLAB(") == 1
    summary = json.loads(report.to_json())
    assert summary["auto_parsed_plates"] == 1
    assert summary["confirmed_plates"] == summary["true_review_items"] == 0
    html = (tmp_path / "mono-1_report.html").read_text(encoding="utf-8")
    assert "Принято автоматически</dt><dd>1" in html
    assert "Подтверждено человеком</dt><dd>0" in html
    assert "Вопросов инженеру</dt><dd>0" in html
    assert slab.evidence_ids[0] in html


@pytest.mark.parametrize(
    "levels",
    [{"top_mm": 0}, {"level_mm": 0}, {"tops_mm": [0, 0]}],
)
def test_inherits_only_level_from_view(tmp_path: Path, levels: _Data) -> None:
    view = {**_view({**_CLEAR, "top_mm": None}), "tops_mm": [], **levels}
    page = _page(views=[view])
    (slab,) = _context(page).views[0].slabs
    assert slab.top_mm == 0 and slab.thickness_mm == 200
    report = run_monolith_pilot(_write(tmp_path, _payload(page)), tmp_path)
    assert report.resolved_count == report.auto_parsed_plates == 1
    assert report.true_review_items == 0


def test_missing_confirmation_and_sheet_level() -> None:
    view = {**_view({"mm": 1500}), "tops_mm": []}
    page = {**_page(views=[view]), "level_mm": -100}
    (slab,) = _context(page).views[0].slabs
    assert slab.confirmed and (slab.thickness_mm, slab.top_mm) == (1500, -100)
    assert slab.evidence_ids[0].startswith("auto_parsed:")


def test_explicit_view_thickness_matches_plate_labels() -> None:
    plate = {**_CLEAR, "mm": None, "labels_mm": [200, 200]}
    view = {**_view(plate), "mm": 200}
    (slab,) = _context(_page(views=[view])).views[0].slabs
    assert slab.confirmed and slab.thickness_mm == 200


@pytest.mark.parametrize(
    ("plate", "view", "reason"),
    [
        ({"labels_mm": [200, 250]}, {}, "conflicting_labels"),
        ({"candidate_mm": 250}, {}, "conflicting_labels"),
        ({}, {"mm": 250}, "conflicting_labels"),
        ({"mm": None}, {"mm": 200, "labels_mm": [200, 250]}, "conflicting_labels"),
        ({"tops_seen": [3000, 4000]}, {}, "conflicting_elevations"),
        ({}, {"level_mm": 4000}, "conflicting_elevations"),
        ({"top_mm": None}, {"tops_mm": [0, 3000]}, "conflicting_elevations"),
        ({"top_mm": None}, {"top_mm": 0, "level_mm": 3000}, "conflicting_elevations"),
        ({"top_mm": None}, {}, "missing_elevation_or_thickness"),
        ({"mm": None}, {}, "missing_elevation_or_thickness"),
        ({"mm": 0}, {}, "invalid_thickness"),
        ({"mm": -1}, {}, "invalid_thickness"),
        ({"mm": 1501}, {}, "invalid_thickness"),
        ({"rejected": True}, {}, "source_refusal"),
        ({"conflict": True}, {}, "source_refusal"),
        ({}, {"tops_disputed": True}, "source_refusal"),
    ],
)
def test_real_issue_blocks_auto_parsing(
    tmp_path: Path, plate: _Data, view: _Data, reason: str
) -> None:
    data = {**_view({**_CLEAR, **plate}), "tops_mm": [], **view}
    page = _page(views=[data])
    (slab,) = _context(page).views[0].slabs
    assert not slab.confirmed and slab.issue_reason == reason
    assert _assert_blocked(tmp_path, page).true_review_items == 1


def test_unconfirmed_scale_overrides_status(tmp_path: Path) -> None:
    scale = {"confirmed": False, "status": "confirmed", "mm_per_pt": 10}
    page = {**_page(), "scale": scale}
    sheet = _context(page)
    assert [issue.code for issue in sheet.issues] == ["unconfirmed_scale"]
    assert sheet.views[0].scale and not sheet.views[0].scale.confirmed
    _assert_blocked(tmp_path, page)


@pytest.mark.parametrize("factor", [None, -1, 0, inf, nan, True, "10"])
def test_invalid_scale_skips_geometry(tmp_path: Path, factor: object) -> None:
    page = {**_page(), "scale": {"confirmed": True, "mm_per_pt": factor}}
    sheet = _context(page)
    assert [issue.code for issue in sheet.issues] == ["unconfirmed_scale"]
    assert sheet.views[0].scale is None and not sheet.views[0].slabs
    _assert_blocked(tmp_path, page)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"zones": [1]}, "unresolved_zones"),
        ({"unresolved": [2]}, "unresolved_zones"),
        ({"labels_mm": [250, 300]}, "conflicting_labels"),
        ({"labels_mm": [300]}, "conflicting_labels"),
        ({"top_mm": True}, "missing_elevation_or_thickness"),
        ({"mm": True}, "missing_elevation_or_thickness"),
        ({"mm": 0}, "invalid_thickness"),
        ({"confirmed": 1}, "invalid_confirmation"),
        ({"reason": "test-reason"}, "plate_reason:test-reason"),
    ],
)
def test_untrusted_plate(tmp_path: Path, changes: _Data, reason: str) -> None:
    page = _page(views=[_view({**_PLATE, **changes})])
    (slab,) = _context(page).views[0].slabs
    assert not slab.confirmed and slab.issue_reason == reason
    assert slab.top_mm is slab.thickness_mm is None
    report = _assert_blocked(tmp_path, page)
    assert "test-reason" not in report.to_json()


@pytest.mark.parametrize("missing", ["confirmed", "mm", "top_mm"])
def test_strict_mode_requires_explicit_fields(tmp_path: Path, missing: str) -> None:
    plate = {k: v for k, v in _PLATE.items() if k != missing}
    page = _page(views=[_view(plate)])
    provider = MonolithPagesContextProvider.from_dict(
        _payload(page), allow_unconfirmed_clear=False
    )
    (slab,) = provider.load_contexts("rev")[0].views[0].slabs
    if missing == "confirmed":
        assert slab.issue_reason == "unconfirmed_plate"
    _assert_blocked(tmp_path, page, allow_unconfirmed_clear=False)


def test_unmatched_slab_has_own_fallback_view(tmp_path: Path) -> None:
    page = _page(views=[{"key": "plan", "plates": {}}])
    plan, fallback = _context(page).views
    assert plan.view_key == "plan" and not plan.slabs
    assert fallback.view_key == "p1"
    assert fallback.slabs[0].issue_reason == "no_plan_view_plate"
    _assert_blocked(tmp_path, page)


def test_ambiguous_view_cannot_supply_elevation(tmp_path: Path) -> None:
    other = {**_view({**_PLATE, "top_mm": 6000}), "view": "v2"}
    page = _page(views=[_view(), other])
    first, second, fallback = _context(page).views
    assert not first.slabs and not second.slabs
    assert fallback.slabs[0].issue_reason == "ambiguous_plan_view_plate"
    _assert_blocked(tmp_path, page)


@pytest.mark.parametrize(
    ("page", "code"),
    [
        ({**_page(), "status": "raster_only"}, "raster_only"),
        ({**_page(), "status": "FAILED"}, "page_error"),
        ({**_page(), "status": "parse_error"}, "page_error"),
        (_page(size=None), "missing_page_size"),
        (_page(size=[0, 500]), "missing_page_size"),
        (_page(size=[1100, inf]), "missing_page_size"),
        (_page(failed="test"), "plan_views_failed"),
        (_page(unscaled={"1": "test"}), "plan_views_unscaled"),
    ],
)
def test_page_issues_prevent_export(tmp_path: Path, page: _Data, code: str) -> None:
    sheet = _context(page)
    assert [issue.code for issue in sheet.issues] == [code]
    if code == "missing_page_size":
        assert (sheet.width_pt, sheet.height_pt) == (841.0, 594.0)
    _assert_blocked(tmp_path, page)


@pytest.mark.parametrize(
    "polygons",
    [
        [],
        [[_L[:-1]]],
        [[[[0, 0], [1, 1], [0, 0]]]],
        [[[[0, 0], [1, 1], [2, 2], [0, 0]]]],
        [[[[0, 0], [5, 4], [0, 3], [4, 0], [0, 0]]]],
        [[_L, [[0, 0], [1, 2], [1, nan]]]],
        [[_L, _rect(30, 40, 20)[:-1]]],
        [[_L, _rect(250, 150, 50)]],
        [[_L, _rect(30, 40, 40), _rect(40, 50, 40)]],
        [[_L, _rect(30, 40, 40), _rect(40, 50, 10)]],
        [[_L], [_rect(30, 40, 20)]],
        [[_L], [[]]],
    ],
)
def test_invalid_profile_blocks_whole_slab(tmp_path: Path, polygons: object) -> None:
    page = _page(views=[_view(_CLEAR)], elements=[{**_SLAB, "polygons_pt": polygons}])
    (view,) = _context(page).views
    assert not view.slabs and view.issues[0].code == "invalid_geometry"
    assert _assert_blocked(tmp_path, page).true_review_items == 1


def test_bad_contours_do_not_block_clear_neighbour(tmp_path: Path) -> None:
    plates = {"test-slab": _CLEAR, "broken-1": _CLEAR, "broken-2": _CLEAR}
    page = _page(
        views=[{**_view(), "plates": plates}],
        elements=[
            _SLAB,
            {**_SLAB, "id": "broken-1", "polygons_pt": []},
            {**_SLAB, "id": "broken-2", "polygons_pt": [[_L[:-1]]]},
        ],
    )
    report = run_monolith_pilot(_write(tmp_path, _payload(page)), tmp_path)
    assert report.views_total == 1 and report.slabs_total == 3
    assert report.resolved_count == report.auto_parsed_plates == 1
    assert report.true_review_items == report.review_queue_count == 2
    assert report.confirmed_plates == 0 and not report.complete
    html = (tmp_path / "mono-1_report.html").read_text(encoding="utf-8")
    assert "broken-1" in html and "broken-2" in html
    assert "Вопросов инженеру</dt><dd>2" in html


@pytest.mark.parametrize(
    "alias",
    [
        stable_global_id("synthetic"),
        "01234567-1234-1234-1234-0123456789ab",
        "a/b",
        r"a\b",
    ],
)
def test_alias_guard_before_reading_input(tmp_path: Path, alias: str) -> None:
    with pytest.raises(ValueError, match="alias"):
        run_monolith_pilot(tmp_path / "unused.json", tmp_path, alias=alias)
