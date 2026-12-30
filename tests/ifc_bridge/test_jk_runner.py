"""Синтетическая секция, сетка осей и передача типа плиты из автономного ядра."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import ifcopenshell
import pymupdf
import pytest
from app.contracts.tender_exchange import ObjectBaseCoordinationAxis
from app.services.model_ifc import ModelBuilding, ModelSolid, ModelStorey, model_ifc
from ifcopenshell import geom
from ifcopenshell.ifcopenshell_wrapper import TriangulationElement
from ifcopenshell.util.shape import get_volume

from tools.ifc_bridge import SectionContext, to_model_building
from tools.ifc_bridge.jk_runner import extract_slabs_from_ifc, run_section_benchmark
from tools.ifc_core import (
    DeterministicResolver,
    SlabSpec,
    run_pdf,
    stable_global_id,
    write_slabs_ifc,
)
from tools.ifc_core.moscow_profile import check_moscow_ifc

_OUTER = ((0.0, 0.0), (4000.0, 0.0), (4000.0, 3000.0), (0.0, 3000.0))
_HOLE = ((500.0, 500.0), (500.0, 1500.0), (1500.0, 1500.0), (1500.0, 500.0))
_OTHER_OUTER = tuple((x + 5000, y) for x, y in _OUTER)
_OTHER_HOLE = tuple((x + 5000, y) for x, y in _HOLE)
_IDS = sorted(stable_global_id(str(i)) for i in range(2))


def _section(path: Path, *, with_grid: bool = False) -> Path:
    # В файле первой идёт плита с большим GlobalId.
    slabs = (
        ModelSolid(
            "part-a", "floor_slab", _OUTER, 2800, 3000, (_HOLE,), global_id=_IDS[1]
        ),
        ModelSolid("part-b", "foundation_slab", _OUTER, -300, 0, global_id=_IDS[0]),
    )
    return _write_section(path, slabs, with_grid=with_grid)


def _write_section(
    path: Path, slabs: tuple[ModelSolid, ...], *, with_grid: bool = False
) -> Path:
    axes: tuple[ObjectBaseCoordinationAxis, ...] = ()
    if with_grid:
        axes = (
            ObjectBaseCoordinationAxis(
                label="1",
                orient="vertical",
                point_mm=[0, 0],
                direction=[0, 1],
                views=1,
                spread_mm=0,
            ),
            ObjectBaseCoordinationAxis(
                label="A",
                orient="horizontal",
                point_mm=[0, 0],
                direction=[1, 0],
                views=1,
                spread_mm=0,
            ),
        )
    storey = ModelStorey("s", "level", 3000, slabs)
    building = ModelBuilding("b", "building", (storey,), axes)
    with path.open("wb") as out:
        model_ifc(
            (building,),
            out,
            project_id=UUID(int=1),
            project_name="SyntheticProject",
            moment=datetime(2026, 1, 1, tzinfo=UTC),
            view_definition="ReferenceView_V1.2" if with_grid else "CoordinationView",
        )
    return path


def _multi_solid_section(path: Path) -> Path:
    slab = ModelSolid(
        "multi",
        "floor_slab",
        _OUTER,
        2800,
        3000,
        (_HOLE,),
        extra_profiles=((_OTHER_OUTER, (_OTHER_HOLE,)),),
        global_id=_IDS[0],
    )
    return _write_section(path, (slab,))


def test_same_z_slab_keeps_profiles_and_inner_curves(tmp_path: Path) -> None:
    source = _multi_solid_section(tmp_path / "multi.ifc")
    (info,) = extract_slabs_from_ifc(source)
    assert info.spec.global_id == _IDS[0]
    assert info.spec.element_key == f"IfcSlab:{_IDS[0]}"
    assert info.spec.outer_mm == _OUTER
    assert info.spec.holes_mm == (_HOLE,)
    assert info.spec.extra_profiles_mm == ((_OTHER_OUTER, (_OTHER_HOLE,)),)
    assert info.ref_volume_m3 == pytest.approx(4.4)

    out = tmp_path / "out"
    report = run_section_benchmark(source, out)
    assert report.slab_count == 1
    assert report.after_moscow_ok and report.false_bodies == 0
    assert report.mode_a_complete and report.mode_b_complete
    assert report.global_id_stability_r1_r2 == 1.0
    assert report.modified_delta_detected
    assert report.volume_max_rel_err_pct == pytest.approx(0)
    # В Reference View 1.2 оба выреза остаются InnerCurves своих профилей (без CSG).
    (exported,) = extract_slabs_from_ifc(out / "a" / "rev-1.ifc")
    assert exported.spec.extra_profiles_mm == ((_OTHER_OUTER, (_OTHER_HOLE,)),)
    assert exported.spec.holes_mm == (_HOLE,)
    assert exported.ref_volume_m3 == pytest.approx(4.4)


def test_stepped_slab_splits_into_stable_parts(tmp_path: Path) -> None:
    source = _multi_solid_section(tmp_path / "stepped.ifc")
    model = ifcopenshell.open(source)
    (slab,) = model.by_type("IfcSlab")
    second = slab.Representation.Representations[0].Items[1]
    second.Position = model.create_entity(
        "IfcAxis2Placement3D",
        model.create_entity("IfcCartesianPoint", (0.0, 0.0, 50.0)),
    )
    second.Depth = 300.0
    model.write(source)
    parts = extract_slabs_from_ifc(source)
    assert len(parts) == 2
    for idx, part in enumerate(parts):
        key = f"IfcSlab:{_IDS[0]}#part-{idx}"
        assert part.spec.element_key == key
        assert part.spec.global_id == stable_global_id(key)
        assert part.spec.extra_profiles_mm == ()
    assert [(p.spec.bottom_mm, p.spec.top_mm) for p in parts] == [
        (2800, 3000),
        (2850, 3150),
    ]
    assert [p.ref_volume_m3 for p in parts] == pytest.approx([2.2, 3.3])
    make_settings: Callable[[], geom.settings] = geom.settings
    shape = geom.create_shape(make_settings(), slab)
    assert isinstance(shape, TriangulationElement)
    assert sum(p.ref_volume_m3 for p in parts) == pytest.approx(
        get_volume(shape.geometry)
    )
    report = run_section_benchmark(source, tmp_path / "out")
    assert report.slab_count == 2 and report.after_moscow_ok
    assert report.false_bodies == 0 and report.modified_delta_detected
    assert report.mode_a_complete and report.mode_b_complete
    assert report.global_id_stability_r1_r2 == 1.0
    assert report.volume_section_rel_err_pct == pytest.approx(0)


def test_stepped_slab_rejects_volume_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _multi_solid_section(tmp_path / "mismatch.ifc")
    model = ifcopenshell.open(source)
    (slab,) = model.by_type("IfcSlab")
    slab.Representation.Representations[0].Items[1].Depth = 300.0
    model.write(source)
    # Имитируем ошибку расчёта по профилям, сохраняя настоящую сетку IFC.
    monkeypatch.setattr(SlabSpec, "volume_m3", property(lambda spec: 2.2))
    with pytest.raises(ValueError, match="stepped_volume_mismatch"):
        extract_slabs_from_ifc(source)


def test_stepped_slab_rejects_openings(tmp_path: Path) -> None:
    source = tmp_path / "stepped-with-opening.ifc"
    spec = SlabSpec(
        "s",
        _IDS[0],
        "s",
        _OUTER,
        (_HOLE,),
        0,
        200,
        extra_profiles_mm=((_OTHER_OUTER, ()),),
    )
    write_slabs_ifc([spec], source)
    model = ifcopenshell.open(source)
    (slab,) = model.by_type("IfcSlab")
    slab.Representation.Representations[0].Items[1].Depth = 250.0
    model.write(source)
    with pytest.raises(ValueError, match="stepped_slab_with_openings"):
        extract_slabs_from_ifc(source)


def test_rejects_multi_solid_opening(tmp_path: Path) -> None:
    source = tmp_path / "compound-opening.ifc"
    write_slabs_ifc([SlabSpec("s", _IDS[0], "s", _OUTER, (_HOLE,), 0, 200)], source)
    model = ifcopenshell.open(source)
    (opening,) = model.by_type("IfcOpeningElement")
    body = opening.Representation.Representations[0]
    (item,) = body.Items
    body.Items = (item, model.create_entity("IfcExtrudedAreaSolid", *item))
    model.write(source)
    with pytest.raises(ValueError, match="multiple_opening_solids"):
        extract_slabs_from_ifc(source)


def test_rejects_sloped_second_solid(tmp_path: Path) -> None:
    source = _multi_solid_section(tmp_path / "sloped.ifc")
    model = ifcopenshell.open(source)
    (slab,) = model.by_type("IfcSlab")
    second = slab.Representation.Representations[0].Items[1]
    second.ExtrudedDirection = model.create_entity("IfcDirection", (1.0, 0.0, 1.0))
    model.write(source)
    with pytest.raises(ValueError, match="non_vertical_extrusion"):
        extract_slabs_from_ifc(source)


def test_section_benchmark(tmp_path: Path) -> None:
    source = _section(tmp_path / "input.ifc")
    floor, foundation = extract_slabs_from_ifc(source)
    assert floor.kind == "floor_slab"
    assert floor.spec.element_key == f"IfcSlab:{_IDS[1]}"
    assert floor.spec.holes_mm == (_HOLE,)
    assert floor.ref_volume_m3 == pytest.approx(2.2)
    assert foundation.kind == "foundation_slab"
    assert foundation.ref_volume_m3 == pytest.approx(3.6)

    out = tmp_path / "out"
    report = run_section_benchmark(source, out, section_alias="section-2")
    assert report.slab_count == 2
    assert report.before_moscow_ok is False
    assert "IFCPOLYLINE" in report.before_disallowed_entities
    assert report.after_moscow_ok is True
    assert report.after_disallowed_entities == ()
    assert report.after_schema_issues_count == 0
    assert report.volume_max_rel_err_pct < 0.5
    assert report.volume_section_rel_err_pct < 0.5
    assert report.false_bodies == 0
    assert report.global_id_stability_r1_r2 == 1.0
    assert report.modified_delta_detected is True
    assert report.mode_a_complete is True
    assert report.mode_b_complete is True

    raw = report.to_json()
    assert json.loads(raw)["section_alias"] == "section-2"
    for value in (str(tmp_path), source.name, "SyntheticProject", "part-a", *_IDS):
        assert value not in raw
    for mode in ("a", "b"):
        for revision, delta in (("rev-1", 0), ("rev-2", 20)):
            exported = extract_slabs_from_ifc(out / mode / f"{revision}.ifc")
            by_kind = {s.kind: s.spec for s in exported}
            base = by_kind["foundation_slab"]
            assert (base.bottom_mm, base.top_mm) == (-300, delta)
            fixed = by_kind["floor_slab"]
            assert (fixed.bottom_mm, fixed.top_mm) == (2800, 3000)
            assert fixed.global_id == stable_global_id(floor.spec.element_key)
            assert fixed.global_id not in raw


def test_cli_single_anonymous_report_and_sorted_limit(tmp_path: Path) -> None:
    source = _section(tmp_path / "input.ifc")
    out = tmp_path / "out"
    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "tools.ifc_bridge.jk_runner",
            "--ifc",
            str(source),
            "--out-dir",
            str(out),
            "--alias",
            "sample",
            "--stub-b",
            "--max-slabs",
            "1",
        ),
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    (raw,) = result.stdout.splitlines()
    report = json.loads(raw)
    assert report["section_alias"] == "sample" and report["slab_count"] == 1
    assert report["mode_b_complete"] and report["modified_delta_detected"]
    assert str(tmp_path) not in raw and all(gid not in raw for gid in _IDS)
    (slab,) = extract_slabs_from_ifc(out / "b" / "rev-1.ifc")
    assert slab.spec.global_id == stable_global_id(f"IfcSlab:{_IDS[0]}")


def test_metre_units_rotated_placement_and_local_opening(tmp_path: Path) -> None:
    path = tmp_path / "units.ifc"
    outer = ((0.0, 0.0), (4.0, 0.0), (4.0, 3.0), (0.0, 3.0))
    hole = ((0.0, 1.0), (1.0, 1.0), (1.0, 2.0), (0.0, 2.0))
    write_slabs_ifc([SlabSpec("s", _IDS[0], "s", outer, (hole,), 1, 1.2)], path)
    model = ifcopenshell.open(path)
    # Те же числа в метрах. Ось X этажа направлена вдоль мировой Y.
    model.by_type("IfcSIUnit")[0].Prefix = None
    (slab,) = model.by_type("IfcSlab")
    (opening,) = model.by_type("IfcOpeningElement")
    make = model.create_entity
    slab.ObjectPlacement.PlacementRelTo.RelativePlacement = make(
        "IfcAxis2Placement3D",
        make("IfcCartesianPoint", (10.0, 20.0, 2.0)),
        make("IfcDirection", (0.0, 0.0, 1.0)),
        make("IfcDirection", (0.0, 1.0, 0.0)),
    )
    slab.Representation.Representations[0].Items[0].Position = make(
        "IfcAxis2Placement3D", make("IfcCartesianPoint", (1.0, 2.0, 0.0))
    )
    opening.ObjectPlacement.RelativePlacement = make(
        "IfcAxis2Placement3D", make("IfcCartesianPoint", (2.0, 2.0, 0.0))
    )
    model.write(path)
    (info,) = extract_slabs_from_ifc(path)
    assert info.spec.outer_mm == (
        (8000, 21000),
        (8000, 25000),
        (5000, 25000),
        (5000, 21000),
    )
    assert info.spec.holes_mm == (
        ((7000, 22000), (7000, 23000), (6000, 23000), (6000, 22000)),
    )
    assert (info.spec.bottom_mm, info.spec.top_mm) == pytest.approx((3000, 3200))
    assert info.ref_volume_m3 == pytest.approx(2.2)


def test_missing_body_is_not_skipped(tmp_path: Path) -> None:
    source = _section(tmp_path / "incomplete.ifc")
    model = ifcopenshell.open(source)
    model.by_type("IfcSlab")[1].Representation = None
    model.write(source)
    with pytest.raises(
        ValueError, match="unsupported_slab_representation:missing_representation"
    ):
        extract_slabs_from_ifc(source)


def test_unsupported_body_is_not_skipped(tmp_path: Path) -> None:
    source = _section(tmp_path / "unsupported.ifc")
    model = ifcopenshell.open(source)
    body = model.by_type("IfcSlab")[1].Representation.Representations[0]
    body.RepresentationType = "CSG"
    body.Items = (model.create_entity("IfcSphere", body.Items[0].Position, 100.0),)
    model.write(source)
    with pytest.raises(ValueError, match="unsupported_slab_representation:CSG"):
        extract_slabs_from_ifc(source)


def test_failed_resolver_does_not_reuse_mode_a(tmp_path: Path) -> None:
    source = _section(tmp_path / "input.ifc")
    report = run_section_benchmark(
        source, tmp_path, resolver_b_cmd=(sys.executable, "-c", "raise SystemExit(1)")
    )
    assert report.mode_a_complete
    assert not report.mode_b_complete
    assert not report.modified_delta_detected


def test_never_overwrites_source(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    source = _section(tmp_path / "a" / "rev-1.ifc")
    original = source.read_bytes()
    with pytest.raises(ValueError, match="output_overwrites_source"):
        run_section_benchmark(source, tmp_path)
    assert source.read_bytes() == original


@pytest.mark.parametrize("alias", ["source.ifc", "folder/source", _IDS[0]])
def test_cannot_use_path_or_global_id_as_alias(tmp_path: Path, alias: str) -> None:
    with pytest.raises(ValueError, match="invalid_section_alias"):
        run_section_benchmark(tmp_path / "input.ifc", tmp_path, section_alias=alias)


def test_reference_grid_has_no_orphan_points(tmp_path: Path) -> None:
    path = _section(tmp_path / "grid.ifc", with_grid=True)
    model = ifcopenshell.open(path)
    assert not model.by_type("IfcPolyline")
    axes = model.by_type("IfcGridAxis")
    assert len(axes) == 2
    for axis in axes:
        assert axis.AxisCurve.is_a("IfcIndexedPolyCurve")
        assert axis.AxisCurve.Segments[0].wrappedValue == (1, 2)
    assert all(model.get_inverse(p) for p in model.by_type("IfcCartesianPoint"))
    assert check_moscow_ifc(path).content_verified is True


def test_pdf_floor_slab_to_building(tmp_path: Path) -> None:
    pdf = tmp_path / "plan.pdf"
    new_pdf: Callable[[], pymupdf.Document] = pymupdf.open
    with new_pdf() as document:
        page: pymupdf.Page = document.new_page()
        page.draw_rect((20, 20, 420, 320))
        page.insert_text((180, 140), "+3,000")
        page.insert_text((180, 170), "+2,800")
        document.save(pdf)

    result = run_pdf(
        pdf,
        [0],
        "rev-1",
        DeterministicResolver(),
        tmp_path,
        scale_mm_per_pt=10,
        element_kind="floor_slab",
    )
    assert result.build.complete
    (element,) = result.build.elements
    assert element.kind == "floor_slab"
    building = to_model_building(result.build, ctx=SectionContext("s", "section"))
    (solid,) = building.storeys[0].solids
    assert solid.kind == "floor_slab" and solid.global_id == element.global_id
