"""Синтетическая проверка офлайн-сверки IFC и предложений по маскам плит."""

import json
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import ifcopenshell
import pytest
from ifcopenshell import entity_instance

from tools.ifc_core.context import (
    ScaleEvidence,
    SheetContext,
    SlabRegionMask,
    ViewRegion,
)
from tools.ifc_core.contracts import stable_global_id
from tools.ifc_skills import reference_normalizer, stage_matcher
from tools.ifc_skills.reference_normalizer import (
    NormalizedReferenceElement,
    normalize_reference,
    read_reference_jsonl,
    write_reference_jsonl,
)
from tools.ifc_skills.skill_runner import (
    read_proposals_jsonl,
    run_skill,
    write_proposals_jsonl,
)
from tools.ifc_skills.stage_matcher import (
    StagePElement,
    match_record_to_dict,
    match_stage_to_reference,
    read_matches_jsonl,
    write_matches_jsonl,
)


@pytest.fixture(params=(1, 1000), ids=("metres", "millimetres"))
def reference_file(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    model = ifcopenshell.file(schema="IFC4")
    create = model.create_entity
    scale = int(request.param)

    def axis(z: float) -> entity_instance:
        point = create("IfcCartesianPoint", Coordinates=(0.0, 0.0, z * scale))
        return create("IfcAxis2Placement3D", Location=point)

    def placement(z: float, parent: entity_instance | None = None) -> entity_instance:
        return create(
            "IfcLocalPlacement", RelativePlacement=axis(z), PlacementRelTo=parent
        )

    context = create(
        "IfcGeometricRepresentationContext",
        ContextType="Model",
        CoordinateSpaceDimension=3,
        Precision=1e-6,
        WorldCoordinateSystem=axis(0.0),
    )
    unit = create(
        "IfcSIUnit",
        UnitType="LENGTHUNIT",
        Name="METRE",
        Prefix="MILLI" if scale == 1000 else None,
    )
    create(
        "IfcProject",
        GlobalId=stable_global_id("project"),
        RepresentationContexts=[context],
        UnitsInContext=create("IfcUnitAssignment", Units=[unit]),
    )

    def shape(item: entity_instance, kind: str) -> entity_instance:
        representation = create(
            "IfcShapeRepresentation",
            ContextOfItems=context,
            RepresentationIdentifier="Body",
            RepresentationType=kind,
            Items=[item],
        )
        return create("IfcProductDefinitionShape", Representations=[representation])

    def box(width: float, depth: float, height: float) -> entity_instance:
        profile = create(
            "IfcRectangleProfileDef",
            ProfileType="AREA",
            XDim=width * scale,
            YDim=depth * scale,
        )
        solid = create(
            "IfcExtrudedAreaSolid",
            SweptArea=profile,
            Position=axis(0.0),
            ExtrudedDirection=create("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
            Depth=height * scale,
        )
        return shape(solid, "SweptSolid")

    lower = create(
        "IfcBuildingStorey",
        GlobalId=stable_global_id("lower"),
        Name="L1",
        ObjectPlacement=placement(1.0),
    )
    upper = create(
        "IfcBuildingStorey",
        GlobalId=stable_global_id("upper"),
        Name="L2",
        ObjectPlacement=placement(3.0, lower.ObjectPlacement),
    )
    slab = create(
        "IfcSlab",
        GlobalId=stable_global_id("slab"),
        Name="S",
        PredefinedType="FLOOR",
        ObjectPlacement=placement(0.1, upper.ObjectPlacement),
        Representation=box(2.0, 3.0, 0.2),
    )
    create(
        "IfcRelContainedInSpatialStructure",
        GlobalId=stable_global_id("containment"),
        RelatedElements=[slab],
        RelatingStructure=lower,
    )
    wall = create(
        "IfcWallStandardCase",
        GlobalId=stable_global_id("wall"),
        Name="W",
        ObjectPlacement=placement(0.0, lower.ObjectPlacement),
        Representation=box(5.0, 0.2, 3.0),
    )
    wall.ObjectPlacement.RelativePlacement.RefDirection = create(
        "IfcDirection", DirectionRatios=(1.0, 1.0, 0.0)
    )
    opening = create(
        "IfcOpeningElement",
        GlobalId=stable_global_id("opening"),
        Name="O",
        ObjectPlacement=placement(0.0, wall.ObjectPlacement),
        Representation=box(1.0, 0.4, 2.1),
    )
    door = create(
        "IfcDoor",
        GlobalId=stable_global_id("door"),
        Name="D",
        ObjectPlacement=placement(0.0, opening.ObjectPlacement),
        Representation=box(0.9, 0.1, 2.1),
        OverallWidth=0.9 * scale,
        OverallHeight=2.1 * scale,
    )
    create(
        "IfcRelVoidsElement",
        GlobalId=stable_global_id("void"),
        RelatingBuildingElement=wall,
        RelatedOpeningElement=opening,
    )
    create(
        "IfcRelFillsElement",
        GlobalId=stable_global_id("fill"),
        RelatingOpeningElement=opening,
        RelatedBuildingElement=door,
    )
    points = create(
        "IfcCartesianPointList3D",
        CoordList=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
    )
    surface = create(
        "IfcTriangulatedFaceSet",
        Coordinates=points,
        CoordIndex=[(1, 2, 3)],
        Closed=False,
    )
    create(
        "IfcSlab",
        GlobalId=stable_global_id("surface"),
        Name="T",
        ObjectType="Foundation Slab",
        ObjectPlacement=placement(0.0),
        Representation=shape(surface, "Tessellation"),
    )
    path = tmp_path / "synthetic.ifc"
    model.write(str(path))
    return path


def test_world_storey_and_mesh(reference_file: Path) -> None:
    rows = {row.name: row for row in normalize_reference(reference_file)}
    slab = rows["S"]
    assert slab.kind == "floor_slab"
    assert slab.container_storey == "L1"
    assert slab.actual_storey_by_z == "L2"
    assert slab.storey_elevation_mm == 4000
    assert slab.bim_defect_codes == ("storey_z_mismatch",)
    assert slab.bbox_min_mm == pytest.approx((-1000, -1500, 4100))
    assert slab.bbox_max_mm == pytest.approx((1000, 1500, 4300))
    assert slab.centroid_mm == pytest.approx((0, 0, 4200))
    assert slab.thickness_mm == pytest.approx(200)
    assert slab.solid_valid
    assert slab.volume_m3 == pytest.approx(1.2)
    assert rows["T"].kind == "foundation_slab"
    assert not rows["T"].solid_valid
    assert "open_mesh" in rows["T"].bim_defect_codes
    assert rows["T"].volume_m3 is None


def test_distinct_opening_and_filling(reference_file: Path) -> None:
    rows = {row.name: row for row in normalize_reference(reference_file)}
    door = rows["D"]
    assert door.overall_width_mm == 900
    assert door.overall_height_mm == 2100
    assert len(door.openings_mm) == 1
    assert door.openings_mm[0] == pytest.approx({"width_mm": 1000, "height_mm": 2100})
    assert rows["W"].thickness_mm == pytest.approx(200)
    assert rows["W"].openings_mm == door.openings_mm
    assert rows["O"].overall_width_mm is None
    assert door.bim_defect_codes == ("opening_dimension_mismatch",)


def test_reference_limit_and_roundtrip(reference_file: Path, tmp_path: Path) -> None:
    size = reference_file.stat().st_size
    with pytest.raises(ValueError, match="файл превышает лимит max_bytes"):
        normalize_reference(reference_file, max_bytes=size - 1)
    rows = normalize_reference(reference_file, max_bytes=size)
    path = tmp_path / "reference.v1.jsonl"
    write_reference_jsonl(path, reversed(rows))
    ids = [json.loads(line)["global_id"] for line in path.read_text().splitlines()]
    assert ids == sorted(row.global_id for row in rows)
    assert read_reference_jsonl(path) == rows


def test_type_and_properties_survive_missing_geometry(tmp_path: Path) -> None:
    model = ifcopenshell.file(schema="IFC4")
    create = model.create_entity
    unit = create("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    create(
        "IfcProject",
        GlobalId=stable_global_id("project"),
        UnitsInContext=create("IfcUnitAssignment", Units=[unit]),
    )
    slab = create("IfcSlab", GlobalId=stable_global_id("typed"), Name="S")
    slab_type = create(
        "IfcSlabType", GlobalId=stable_global_id("type"), PredefinedType="BASESLAB"
    )
    create(
        "IfcRelDefinesByType",
        GlobalId=stable_global_id("define-type"),
        RelatedObjects=[slab],
        RelatingType=slab_type,
    )
    beam = create("IfcBeam", GlobalId=stable_global_id("beam"), Name="B")
    properties = [
        create(
            "IfcPropertySingleValue", Name=key, NominalValue=create("IfcLabel", value)
        )
        for key, value in (("ElementKind", "Edge Beam"), ("Axes", "B, 2, B"))
    ]
    pset = create(
        "IfcPropertySet",
        GlobalId=stable_global_id("properties"),
        Name="Pset_Synthetic",
        HasProperties=properties,
    )
    create(
        "IfcRelDefinesByProperties",
        GlobalId=stable_global_id("define-properties"),
        RelatedObjects=[beam],
        RelatingPropertyDefinition=pset,
    )
    path = tmp_path / "types.ifc"
    model.write(str(path))
    rows = {row.name: row for row in normalize_reference(path)}
    assert rows["S"].kind == "foundation_slab"
    assert rows["B"].kind == "edge_beam"
    assert rows["B"].axes == ("2", "B")
    for row in rows.values():
        assert not row.solid_valid
        assert row.bim_defect_codes == ("geometry_error",)


def _stage() -> StagePElement:
    return StagePElement(
        element_key="p",
        kind="floor_slab",
        mark="S",
        storey="L2",
        bbox_min_mm=(0, 0, 4000),
        bbox_max_mm=(1000, 1000, 4200),
        axes=("A", "1"),
        thickness_mm=200,
        evidence_present=True,
    )


def _reference() -> NormalizedReferenceElement:
    return NormalizedReferenceElement(
        global_id="r",
        ifc_class="IfcSlab",
        kind="floor_slab",
        name="S",
        container_storey="L1",
        actual_storey_by_z="L2",
        storey_elevation_mm=4000,
        bbox_min_mm=(0, 0, 4010),
        bbox_max_mm=(1000, 1000, 4190),
        centroid_mm=(500, 500, 4100),
        thickness_mm=180,
        overall_width_mm=None,
        overall_height_mm=None,
        openings_mm=(),
        axes=("1", "B"),
        bim_defect_codes=("storey_z_mismatch",),
    )


def test_matching_contract_and_roundtrip(tmp_path: Path) -> None:
    stage, ref = _stage(), _reference()
    other = replace(stage, element_key="other", kind="beam", parameters_mm={"x_mm": 1})
    invalid = replace(
        ref,
        global_id="bad",
        bbox_min_mm=None,
        bbox_max_mm=None,
        solid_valid=False,
        bim_defect_codes=("geometry_error",),
    )
    rows = match_stage_to_reference([stage, other], [ref, invalid])
    assert rows == match_stage_to_reference([other, stage], [invalid, ref])
    by_status = {row.match_status: row for row in rows}
    assert len(rows) == 3
    matched = by_status["matched"]
    assert matched.reference_global_id == "r"
    assert matched.stage_p_present and matched.ifc_present
    assert matched.stage_p_evidence_present and matched.ifc_valid_solid
    assert matched.axis_match_ok
    assert matched.iou_2d == 1
    assert matched.centroid_distance_mm == 0
    assert matched.stage_p_mm == {
        "bottom_mm": 4000,
        "top_mm": 4200,
        "thickness_mm": 200,
    }
    assert matched.parameter_diffs == {
        "bottom_mm": 10,
        "top_mm": -10,
        "thickness_mm": -20,
    }
    assert match_record_to_dict(matched)["ifc_defect_codes"] == ["storey_z_mismatch"]
    assert not by_status["stage_p_only"].ifc_present
    assert by_status["stage_p_only"].stage_p_mm == {"x_mm": 1}
    assert not by_status["reference_only"].stage_p_present
    assert not by_status["reference_only"].ifc_valid_solid
    assert by_status["reference_only"].ifc_defect_codes == ("geometry_error",)
    out = tmp_path / "matches.v1.jsonl"
    write_matches_jsonl(out, reversed(rows))
    assert read_matches_jsonl(out) == rows


def test_ambiguity_axes_and_best_one_to_one() -> None:
    stage, ref = _stage(), _reference()
    close = replace(
        ref,
        global_id="near",
        bbox_min_mm=(1, 0, 4010),
        bbox_max_mm=(1001, 1000, 4190),
        centroid_mm=(501, 500, 4100),
    )
    rows = match_stage_to_reference([stage], [close, ref])
    ambiguous = [row for row in rows if row.stage_p_present]
    assert len(ambiguous) == 1 and ambiguous[0].match_status == "ambiguous"
    assert ambiguous[0].reference_global_id is None
    exact = match_stage_to_reference([stage], [close, ref], ambiguity_margin=0.0)
    paired = [r.reference_global_id for r in exact if r.match_status == "matched"]
    assert paired == ["r"]
    weaker = replace(stage, element_key="a", axes=("C",))
    assert not match_stage_to_reference([weaker], [ref])[0].axis_match_ok
    competition = match_stage_to_reference([weaker, stage], [ref])
    assert [(r.element_key, r.match_status) for r in competition] == [
        ("a", "stage_p_only"),
        ("p", "matched"),
    ]


def test_cli_pipeline(
    reference_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = tmp_path / "reference.v1.jsonl"
    stage_p = tmp_path / "stage-p.jsonl"
    matches = tmp_path / "matches.v1.jsonl"
    stage_p.write_text(json.dumps(asdict(_stage())) + "\n", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        ["normalize", "--ifc", str(reference_file), "--out", str(reference)],
    )
    reference_normalizer.main()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "match",
            "--stage-p",
            str(stage_p),
            "--reference",
            str(reference),
            "--out",
            str(matches),
        ],
    )
    stage_matcher.main()
    rows = read_matches_jsonl(matches)
    pairs = [row for row in rows if row.match_status == "matched"]
    assert len(pairs) == 1 and pairs[0].reference_global_id == stable_global_id("slab")


class _Provider:
    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]:
        assert revision_id == "v1"
        slab = SlabRegionMask(
            mask_id="a",
            kind="floor_slab",
            mark="S",
            outer_mm=((0, 0), (10, 0), (10, 10), (0, 10)),
            thickness_mm=200,
            evidence_ids=("note",),
        )
        view = ViewRegion(
            view_key="plan",
            page=1,
            title=None,
            storey="L2",
            scale=ScaleEvidence(1.0, "manual", True),
            slabs=(
                slab,
                replace(
                    slab, mask_id="b", top_mm=0, thickness_mm=None, evidence_ids=()
                ),
                replace(slab, mask_id="c", top_mm=0, confirmed=True),
                replace(slab, mask_id="d", kind="foundation_slab"),
            ),
        )
        return (SheetContext("a" * 64, revision_id, 1, 100, 100, views=(view,)),)


def _manifest(source: str = "rule_derived") -> dict[str, object]:
    body: dict[str, object] = {
        "id": "slabs",
        "version": "1.0.0",
        "applicability": {"element_kinds": ["floor_slab"]},
        "rules": [
            {
                "rule_id": "level",
                "element_kind": "floor_slab",
                "target_parameter": "top_mm",
                "condition": "missing_top_mm",
                "proposed_value_mm": 4200,
                "produces_source": source,
                "alternatives": ["4100"],
                "question_for_engineer": "Проверить отметку?",
            },
            {
                "rule_id": "depth",
                "target_parameter": "thickness_mm",
                "condition": "missing_thickness_mm",
                "value_mm": 200,
                "produces_source": "skill_assumption",
            },
            {
                "rule_id": "base",
                "target_parameter": "bottom_mm",
                "condition": "unconfirmed_base",
                "produces_source": "skill_assumption",
            },
        ],
        "provenance": {"kind": "synthetic"},
    }
    data = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {**body, "sha256": sha256(data.encode()).hexdigest(), "status": "ACTIVE"}


def test_skill_candidates_and_roundtrip(tmp_path: Path) -> None:
    manifest = _manifest()
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    rows = run_skill(path, _Provider(), "v1", project_key="P")
    assert rows == run_skill(manifest, _Provider(), "v1", project_key="P")
    assert {row.source for row in rows} == {"rule_derived", "skill_assumption"}
    assert all(row.package_sha256 == manifest["sha256"] for row in rows)
    assert [row.rule_id for row in rows] == ["base", "level", "base", "depth"]
    level, depth = rows[1], rows[3]
    assert level.element_key == "P:B1:L2:floor_slab:plan:S"
    assert level.target_parameter == "top_mm"
    assert level.proposed_value_mm == 4200
    assert level.alternatives == ("4100",)
    assert level.question_for_engineer == "Проверить отметку?"
    assert level.evidence_ids == ("note",)
    assert depth.element_key == level.element_key + ":2"
    assert depth.evidence_ids == ("ctx:aaaaaaaaaaaa:1:view:plan:slab:b",)
    assert depth.proposed_value_mm == 200
    out = tmp_path / "proposals.v1.jsonl"
    write_proposals_jsonl(out, reversed(rows))
    assert "confirmed" not in out.read_text(encoding="utf-8")
    assert read_proposals_jsonl(out) == rows


def test_reject_invalid_skill_before_loading_context() -> None:
    with pytest.raises(ValueError, match="sha256"):
        run_skill({**_manifest(), "sha256": "0" * 64}, _Provider(), "unreachable")
    with pytest.raises(ValueError, match="DEPRECATED"):
        run_skill({**_manifest(), "status": "DEPRECATED"}, _Provider(), "unreachable")
    with pytest.raises(ValueError, match="produces_source"):
        run_skill(_manifest("confirmed"), _Provider(), "unreachable")


def test_end_to_end_normalizer_matcher_classifier(
    reference_file: Path, tmp_path: Path
) -> None:
    """Синтетический прогон: нормализация IFC -> матчинг -> классификация -> сводка."""
    from tools.ifc_skills.error_classifier import (
        classify_matches,
        read_differences_jsonl,
        summarize_differences,
        write_differences_jsonl,
    )
    from tools.ifc_skills.error_classifier import (
        read_matches_jsonl as read_classifier_matches,
    )

    refs = normalize_reference(reference_file)
    assert refs
    target = next(item for item in refs if item.ifc_class == "IfcSlab")
    assert target.bbox_min_mm is not None and target.bbox_max_mm is not None
    stage_p = (
        StagePElement(
            element_key="p-slab-1",
            kind=target.kind,
            mark="P-1",
            storey=target.actual_storey_by_z,
            bbox_min_mm=target.bbox_min_mm,
            bbox_max_mm=target.bbox_max_mm,
            axes=target.axes,
            thickness_mm=(target.thickness_mm or 200.0) - 20.0,
            evidence_present=False,
        ),
    )
    matches = match_stage_to_reference(stage_p, refs)
    matches_path = tmp_path / "matches.v1.jsonl"
    write_matches_jsonl(matches_path, matches)

    # Проверяем строгий парсер error_classifier на выходе stage_matcher.
    loaded_matches = read_classifier_matches(matches_path)
    matched = [item for item in loaded_matches if item.element_key == "p-slab-1"]
    assert len(matched) == 1
    assert matched[0].reference_global_id == target.global_id

    diffs = classify_matches(loaded_matches)
    assert diffs
    diffs_path = tmp_path / "differences.v1.jsonl"
    write_differences_jsonl(diffs_path, diffs)
    assert read_differences_jsonl(diffs_path) == diffs

    summary = summarize_differences(diffs)
    assert isinstance(summary["by_class"], dict)
    assert sum(summary["by_class"].values()) == len(diffs)
    assert "total_volume_m3" not in summary
