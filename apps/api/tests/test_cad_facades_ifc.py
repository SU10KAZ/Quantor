"""PR-F4. Синтетический фасад, принятый план и повторное чтение IFC4 RV 1.2."""

from __future__ import annotations

import math
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

import pytest

from app.contracts.cad_building3d import CadBuilding3dRead
from app.contracts.cad_facades_v2 import (
    FacadeElementKind,
    FacadeElementV2,
    FacadeLegendItemRead,
)
from app.services import cad_model_ifc
from app.services.cad_facades_ifc import (
    FacadeDetail,
    FacadePanels,
    FacadePanelSolid,
    build_facade_panels,
)
from app.services.ifc_step import ifc_guid
from app.services.model_ifc import model_ifc
from tests.test_cad_facade_binding import NOW, _one, _view
from tests.test_cad_model_ifc import APPROVED, _door_floor, _floor, _group
from tests.test_track_c_e2e_ifc import MOMENT, NAME, PROJECT, RV, _approvals, _props, _validated

if TYPE_CHECKING:
    import ifcopenshell


def _item(
    key: str, kind: FacadeElementKind, x: int, z: int, right: int, top: int
) -> FacadeElementV2:
    return FacadeElementV2(
        element_id=key,
        element_kind=kind,
        status="accepted",
        bbox=(x / 6000, 0, right / 6000, 1),
        z_bottom_mm=z,
        z_top_mm=top,
    )


def _panels(*, reverse: bool = False) -> list[FacadePanelSolid]:
    zone = _item("finish", "cladding_zone", 0, 0, 3800, 2700)
    zone.legend_key = "L1"
    zone.system = "brick"
    zone.material_label = "Кирпич"
    candidates = [
        _item("proposal", "window", 50, 500, 300, 1800),
        _item("discard", "window", 3100, 200, 3500, 2000),
    ]
    candidates[0].status = "candidate"
    candidates[1].status = "rejected"
    items = [
        zone,
        _item("d1", "entrance_door", 500, 80, 1500, 2180),
        _item("glass", "window", 1800, 800, 3000, 2200),
        _item("screen", "curtain_wall", 4000, 0, 6000, 2800),
        _item("rail", "balcony", 3900, 0, 5900, 900),
        _item("sun", "cornice", 0, 2700, 2000, 2800),
        _item("trim", "belt_course", 2100, 2700, 3100, 2800),
        _item("shade", "cornice", 3200, 2700, 3800, 2800),
        _item("paving", "blind_area", 0, 0, 6000, 80),
        *candidates,
    ]
    source = _view(elements_v2=items[::-1] if reverse else items)
    binding = _one(source)
    assert binding.depth_planes
    binding.depth_planes.extend(
        {
            "base_z_mm": 0,
            "floor_z_mm": 0,
            "edge_id": "k1:0,0,6000,0",
            "plane_depth_mm": depth,
            "element_id": key,
            "has_host_wall": host,
            "opening_id": key,
        }
        for key, depth, host in (("glass", -100, True), ("screen", 150, False))
    )
    legend = FacadeLegendItemRead(
        id=UUID(int=10),
        revision_id=UUID(int=11),
        job_id=source.view.job_id,
        status="accepted",
        legend_key="L1",
        label="Облицовка",
        finish_thickness_mm=30,
        decided_by=UUID(int=4),
        decided_at=NOW,
        created_at=NOW,
    )
    return build_facade_panels(
        source.view,
        binding,
        legend_items=[legend],
        details={
            "screen": FacadeDetail(mullions=((980, 1020),), transoms=((1300, 1350),)),
            "sun": FacadeDetail(shading="awning"),
            "shade": FacadeDetail(shading="shading_device"),
            "trim": FacadeDetail(thickness_mm=35, complete=False),
        },
    )


def _plan(panels: list[FacadePanelSolid], enabled: bool = True) -> cad_model_ifc.ModelPlan:
    # Убираем перемычку внутри стены, чтобы на полноту влияли только фасады.
    floor = {**_door_floor(), "lintels": []}
    building = CadBuilding3dRead.model_validate(
        {"units": "mm", "groups": [_group()], "floors": [floor], "warnings": []}
    )
    return cad_model_ifc.plan_model(
        building,
        {cad_model_ifc.sheet_key(building.floors[0]): APPROVED},
        include_ar_elements=True,
        include_facades=enabled,
        facade_panels=panels,
    )


def _export(plan: cad_model_ifc.ModelPlan, enabled: bool = True, view: str = RV) -> bytes:
    out = BytesIO()
    result = model_ifc(
        plan.buildings,
        out,
        project_id=PROJECT,
        project_name=NAME,
        moment=MOMENT,
        view_definition=view,
        include_facades=enabled,
    )
    assert not result.skipped and not result.unmapped_kinds
    return out.getvalue()


@pytest.fixture(scope="module")
def facade_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("facades") / "accepted.ifc"
    _validated(path, _export(_plan(_panels())))
    return path


@pytest.fixture(scope="module")
def model(facade_file: Path) -> ifcopenshell.file:
    import ifcopenshell

    return ifcopenshell.open(str(facade_file))


def test_inventory_and_moscow_profile(facade_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    from tools.ifc_bridge.verify_worker import _verify
    from tools.ifc_core._rv12_entities import RV12_ENTITIES
    from tools.ifc_core.moscow_profile import INVENTORY_TYPES, check_moscow_ifc

    report = check_moscow_ifc(facade_file)
    assert report.schema_issues == () and report.schema_validated
    assert report.reference_view_ok and report.entities_ok and report.content_verified
    assert not report.submission_ready and list(report.disallowed_entities) == []
    assert dict(report.entity_counts).keys() <= RV12_ENTITIES
    verified = _verify(facade_file, report.ifc_sha256, None)
    assert verified.moscow_content_verified and not verified.moscow_disallowed_entities
    for name, count in {
        "IfcCurtainWall": 1,
        "IfcWindow": 1,
        "IfcCovering": 2,
        "IfcMember": 3,
        "IfcPlate": 4,
        "IfcRailing": 1,
        "IfcShadingDevice": 2,
        "IfcDoor": 1,
        "IfcSlab": 1,
        "IfcOpeningElement": 2,
    }.items():
        assert name.upper() in dict(INVENTORY_TYPES)[name]
        assert dict(verified.model_inventory)[name] == count


def test_aggregates_and_filling(model: ifcopenshell.file) -> None:
    (curtain,) = model.by_type("IfcCurtainWall")
    assert curtain.PredefinedType == "NOTDEFINED" and curtain.Representation is None
    (rel,) = curtain.IsDecomposedBy
    assert rel.is_a("IfcRelAggregates")
    members, plates = model.by_type("IfcMember"), model.by_type("IfcPlate")
    assert set(rel.RelatedObjects) == {*members, *plates}
    assert all(not part.ContainedInStructure for part in rel.RelatedObjects)
    assert {m.PredefinedType for m in members} == {"MULLION", "USERDEFINED"}
    assert [m.ObjectType for m in members if m.PredefinedType == "USERDEFINED"] == ["TRANSOM"] * 2
    assert {p.PredefinedType for p in plates} == {"CURTAIN_PANEL"}
    assert {p.PredefinedType for p in model.by_type("IfcShadingDevice")} == {
        "AWNING",
        "USERDEFINED",
    }
    assert model.by_type("IfcRailing")[0].PredefinedType == "GUARDRAIL"
    (window,) = model.by_type("IfcWindow")
    (fills,) = window.FillsVoids
    opening = fills.RelatingOpeningElement
    (voids,) = opening.VoidsElements
    assert fills.is_a("IfcRelFillsElement") and voids.is_a("IfcRelVoidsElement")
    assert voids.RelatingBuildingElement.Tag.endswith("-w1")
    assert _body(opening).Depth == 200 and _body(window).Depth == 20
    assert _body(window).Position.Location.Coordinates == (0, 100, 0)
    assert _body(plates[0]).Position.Location.Coordinates == (0, -150, 0)


def _body(item: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance:
    import ifcopenshell

    (shape,) = item.Representation.Representations
    (body,) = shape.Items
    assert body.is_a("IfcExtrudedAreaSolid")
    assert isinstance(body, ifcopenshell.entity_instance)
    return body


def _quantities(item: ifcopenshell.entity_instance) -> dict[str, float]:
    (qto,) = [
        r.RelatingPropertyDefinition
        for r in item.IsDefinedBy
        if r.RelatingPropertyDefinition.is_a("IfcElementQuantity")
    ]
    return {q.Name: q[3] for q in qto.Quantities}


def test_void_profiles_styles_and_provenance(model: ifcopenshell.file) -> None:
    finish, trim = sorted(model.by_type("IfcCovering"), key=lambda e: e.Tag)
    assert (finish.PredefinedType, trim.PredefinedType) == ("CLADDING", "MOLDING")
    profile = _body(finish).SweptArea
    assert profile.is_a("IfcArbitraryProfileDefWithVoids") and len(profile.InnerCurves) == 2
    assert all(r.is_a("IfcIndexedPolyCurve") for r in [profile.OuterCurve, *profile.InnerCurves])
    # Кандидат proposal внутри finish не вырезается, чистые количества неизвестны.
    assert _quantities(finish) == pytest.approx({"GrossArea": 10.26, "Length": 3800})
    assert _body(finish).Depth == 30 and _body(trim).Depth == 35
    assert _quantities(trim) == pytest.approx({"GrossArea": 0.1, "Length": 1000})
    assert not model.by_type("IfcQuantityVolume")
    props = _props(finish, "Quantor_Facade")
    assert props["Толщина принята условно для 3D"].wrappedValue is False
    assert props["Материал"].wrappedValue == "Кирпич"
    assert props["Код легенды"].wrappedValue == "L1"
    assert props["Система облицовки"].wrappedValue == "brick"
    assert props["Привязка к 3D"].wrappedValue == "linked"
    assert props["Покрытые этажи"].wrappedValue == '["z0"]'
    assert _props(finish)["Оси"].wrappedValue == "1–3"
    for product in [
        *model.by_type("IfcWindow"),
        *model.by_type("IfcPlate"),
        *model.by_type("IfcRailing"),
    ]:
        source = _props(product)
        assert source["Таблица классов"].wrappedValue == "quantor.ifc_classes.v2"
        assert source["Статус"].wrappedValue == "accepted"
        assert (
            _props(product, "Quantor_Facade")["Толщина принята условно для 3D"].wrappedValue is True
        )
        assert "NetVolume" not in _quantities(product)
        (style,) = _body(product).StyledByItem[0].Styles
        assert style.is_a("IfcSurfaceStyle")
        (shade,) = style.Styles
        assert shade.is_a("IfcSurfaceStyleShading")
        assert (shade.Transparency > 0) == (product.Tag != "rail")


def test_guid_and_decisions(facade_file: Path, model: ifcopenshell.file) -> None:
    assert _export(_plan(_panels(reverse=True))) == facade_file.read_bytes()
    ids = [r.GlobalId for r in model.by_type("IfcRoot")]
    assert len(set(ids)) == len(ids)
    window = model.by_type("IfcWindow")[0]
    assert window.Tag == "glass"
    path = "model-ifc/building/k1/facade/unversioned/1/el/glass"
    assert window.GlobalId == ifc_guid(uuid5(PROJECT, path))
    assert not {r.Tag for r in model.by_type("IfcElement")} & {
        "discard",
        "proposal",
        "paving",
        "d1",
    }
    panels = _panels()
    planned = _plan(panels)
    for p in panels:
        p.element.status = "rejected" if p.kind == "window" else "candidate"
    assert _export(planned) == _export(_plan([]))


def test_same_view_and_element_in_two_revisions(tmp_path: Path) -> None:
    def panels(revision: int, run: int) -> FacadePanels:
        window = _item("window-0", "window", 500, 700, 1700, 2100)
        source = _view(key=run, job_id=UUID(int=run), view_key="p1v1", elements_v2=[window])
        return build_facade_panels(source.view, _one(source), revision_id=UUID(int=revision))

    data = _export(_plan(FacadePanels.combine(panels(1, 10), panels(2, 20))))
    assert data == _export(_plan(FacadePanels.combine(panels(2, 30), panels(1, 40))))
    model = _validated(tmp_path / "two-documents.ifc", data)
    ids = [r.GlobalId for r in model.by_type("IfcRoot")]
    assert len(ids) == len(set(ids))
    path = "model-ifc/building/k1/facade/{}/p1v1/el/window-0"
    assert [w.GlobalId for w in model.by_type("IfcWindow")] == [
        ifc_guid(uuid5(PROJECT, path.format(UUID(int=i)))) for i in (1, 2)
    ]


@pytest.mark.parametrize(
    ("view", "digest"),
    [
        ("CoordinationView", "3ab4db98536aef0cb98f27f05a66ca62c199127faca3108a71e00815ca89fb8d"),
        (RV, "05420c7d9c573a4fa6b8d81ae96502480a76aced1fd28d52000a50e7575c4f13"),
    ],
)
def test_disabled_identical_to_previous_writer(view: str, digest: str) -> None:
    panels = _panels()
    legacy = _plan([])
    stream = BytesIO()
    model_ifc(
        legacy.buildings,
        stream,
        project_id=PROJECT,
        project_name=NAME,
        moment=MOMENT,
        view_definition=view,
    )
    expected = stream.getvalue()
    assert sha256(expected).hexdigest() == digest
    assert _export(_plan(panels, False), True, view) == expected
    assert _export(_plan(panels), False, view) == expected
    if view == "CoordinationView":
        assert _export(_plan(panels), True, view) == expected


def test_reverse_manual_normal_keeps_world_profile_and_right_handed_axes(tmp_path: Path) -> None:
    item = _item("corner", "window", 500, 700, 1700, 2100)
    item.polygon = [(0, 1), (0.2, 1), (0.2, 0.3), (0, 0)]
    source = _view(elements_v2=[item])
    binding = _one(source)
    binding.binding_status = "manual"
    assert binding.segments
    binding.segments[0].update(start_mm=[100, 200], end_mm=[3700, 5000], normal=[-0.8, 0.6])
    panels = build_facade_panels(source.view, binding)
    (panel,) = panels
    assert panel.u_dir == complex(-0.6, -0.8)
    model = _validated(tmp_path / "mirrored.ifc", _export(_plan(panels)))
    (window,) = model.by_type("IfcWindow")
    assert not window.FillsVoids
    body = _body(window)
    axis = body.Position
    x = axis.RefDirection.DirectionRatios
    n = axis.Axis.DirectionRatios
    assert math.hypot(*x) == pytest.approx(1)
    assert math.hypot(*n) == pytest.approx(1)
    assert math.sumprod(x, n) == pytest.approx(0)
    assert x[2] == n[2] == 0
    # X × (0,0,1) = Z, при этом Z совпадает с внешней нормалью.
    assert (x[1], -x[0], 0) == n == (-0.8, 0.6, 0)
    assert body.ExtrudedDirection.DirectionRatios == (0, 0, 1)
    points = body.SweptArea.OuterCurve.Points.CoordList
    world = {(100 + x[0] * u, 200 + x[1] * u, z) for u, z in points}
    assert world == {(100, 200, 700), (820, 1160, 700), (820, 1160, 1680), (100, 200, 2100)}


def test_only_accepted_linked_vector_geometry() -> None:
    item = _item("glass", "window", 500, 700, 1700, 2100)
    source = _view(elements_v2=[item])
    binding = _one(source)
    for status in ("candidate", "rejected"):
        assert not build_facade_panels(source.view.model_copy(update={"status": status}), binding)
    for state in ("weak", "ambiguous", "unlinked", "conflict"):
        assert not build_facade_panels(
            source.view, binding.model_copy(update={"binding_status": state})
        )
    assert not build_facade_panels(source.view.model_copy(update={"body": "raster"}), binding)
    thin = build_facade_panels(
        source.view, binding, details={"glass": FacadeDetail(thickness_mm=0.9)}
    )
    assert not list(thin)
    assert [s.reason for s in thin.skipped] == ["facade_invalid_thickness"]


def test_multistorey_screen_belongs_to_lowest_approved_storey() -> None:
    item = _item("wide", "curtain_wall", 0, 0, 6000, 6000)
    source = _view(elements_v2=[item])
    binding = _one(source)
    assert binding.segments
    binding.segments.append(
        {**binding.segments[0], "floor": 2, "z_bottom_mm": 3000, "z_top_mm": 6000}
    )
    panels = build_facade_panels(source.view, binding)
    assert len(panels) == 1 and panels[0].storeys == (0, 3000)
    building = CadBuilding3dRead.model_validate(
        {"units": "mm", "groups": [_group()], "floors": [_floor(0), _floor(1)], "warnings": []}
    )
    approvals = _approvals(building)
    plan = cad_model_ifc.plan_model(building, approvals, include_facades=True, facade_panels=panels)
    assert _export(plan).count(b"=IFCCURTAINWALL(") == 1
    assert not plan.buildings[0].storeys[1].facades
    approvals.pop(cad_model_ifc.sheet_key(building.floors[1]))
    partial = cad_model_ifc.plan_model(
        building, approvals, include_facades=True, facade_panels=panels
    )
    assert not partial.complete and b"=IFCCURTAINWALL(" not in _export(partial)
    assert "facade_storey_unavailable" in {s.reason for s in partial.skipped}


def test_pilot_requires_facades_and_reference_view() -> None:
    from app.core.features import REGISTRY

    assert not REGISTRY["cad.ifc_facades"].default
    flags = dict.fromkeys(
        (
            "cad.export",
            "cad.ifc_export",
            "cad.ifc_reference_view",
            "cad.facades_v2",
            "cad.ifc_facades",
        ),
        True,
    )
    assert cad_model_ifc.facades_enabled(flags)
    for key in flags:
        assert not cad_model_ifc.facades_enabled({**flags, key: False})


def test_no_opening_in_absent_host_and_no_invalid_grid() -> None:
    panels = _panels()
    glass = next(p for p in panels if p.kind == "window")
    missing = replace(glass, detail=FacadeDetail(host_key="absent"))
    assert _export(_plan([missing])).count(b"=IFCOPENINGELEMENT(") == 1
    screen = next(p for p in panels if p.kind == "curtain_wall")
    invalid = replace(screen, detail=FacadeDetail(mullions=((300, 400), (350, 380))))
    with pytest.raises(ValueError, match="границы сетки"):
        _export(_plan([invalid]))


def test_edge_and_overlapping_openings_are_cut_once(tmp_path: Path) -> None:
    zone = _item("band", "cladding_zone", 0, 0, 4000, 2500)
    door = _item("entry", "entrance_door", 500, 0, 1500, 2100)
    window = _item("light", "window", 1000, 1000, 2000, 2000)
    source = _view(elements_v2=[zone, door, window])
    panels = build_facade_panels(source.view, _one(source))
    model = _validated(tmp_path / "edge.ifc", _export(_plan(panels)))
    (cover,) = model.by_type("IfcCovering")
    (shape,) = cover.Representation.Representations
    assert len(shape.Items) > 1 and all(body.Depth == 50 for body in shape.Items)
    assert _quantities(cover) == pytest.approx({"NetArea": 7.4, "GrossArea": 10, "Length": 4000})
    assert _props(cover, "Quantor_Facade")["Толщина принята условно для 3D"].wrappedValue is True


def test_balcony_block_with_shared_edge_and_recovered_levels(tmp_path: Path) -> None:
    zone = _item("zone", "cladding_zone", 0, 0, 4000, 2500)
    door = _item("door", "balcony_door", 500, 0, 1500, 2100)
    door.z_bottom_mm, door.height_mm = None, 2100
    window = _item("window", "window", 1500, 900, 3000, 2100)
    window.z_top_mm, window.height_mm = None, 1200
    # Разница между границами меньше шага STEP.
    window.bbox = (1500.0001 / 6000, 0, 0.5, 1)
    outside = _item("outside", "window", 4500, 500, 5500, 2000)
    outside.status = "candidate"
    rejected = _item("discard", "window", 3200, 300, 3600, 1800)
    rejected.status = "rejected"
    source = _view(elements_v2=[zone, door, window, outside, rejected])
    panels = build_facade_panels(
        source.view, _one(source), details={"zone": FacadeDetail(thickness_mm=30)}
    )
    plan = _plan(panels)
    assert plan.complete and not plan.skipped
    model = _validated(tmp_path / "balcony.ifc", _export(plan))
    (cover,) = model.by_type("IfcCovering")
    net = 10 - 2.1 - 1.5 * 1.2
    assert _quantities(cover) == pytest.approx(
        {"GrossArea": 10, "NetArea": net, "Length": 4000, "NetVolume": net * 0.03}
    )
    (glass,) = model.by_type("IfcWindow")
    assert _quantities(glass)["NetArea"] == pytest.approx(1.8)


@pytest.mark.parametrize("missing", ["height", "width"])
def test_incomplete_accepted_opening_suppresses_net_quantities(missing: str) -> None:
    zone = _item("zone", "cladding_zone", 0, 0, 4000, 2500)
    door = _item("door", "entrance_door", 500, 0, 1500, 2100)
    if missing == "height":
        door.z_top_mm = None
    else:
        door.bbox = None
    source = _view(elements_v2=[zone, door])
    panels = build_facade_panels(
        source.view, _one(source), details={"zone": FacadeDetail(thickness_mm=30)}
    )
    assert not panels[0].detail.complete
    plan = _plan(panels)
    assert not plan.complete
    data = _export(plan)
    assert b"'GrossArea'" in data and b"'NetArea'" not in data and b"'NetVolume'" not in data


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("covered", "facade_no_remaining_area"),
        ("sliver", "facade_no_remaining_area"),
        ("triangle", "facade_nonrectangular_cut"),
        ("invalid", "facade_invalid_geometry"),
    ],
)
def test_bad_covering_leaves_no_step_records(case: str, reason: str) -> None:
    zone = _item("cover", "cladding_zone", 0, 0, 3000, 500)
    glass = _item("screen", "curtain_wall", 0, 0, 3000, 500)
    if case == "sliver":
        glass.bbox = (0, 0, 2999.999 / 6000, 1)  # остаток 0,5 мм²
    elif case == "triangle":
        glass.polygon = [(0, 1), (0.5, 1), (0, 0)]
    elif case == "invalid":
        zone.polygon = [(0, 0), (0.5, 1), (0, 1), (0.5, 0)]
    source = _view(elements_v2=[zone, glass])
    panels = build_facade_panels(source.view, _one(source))
    plan = _plan(panels)
    assert not plan.complete
    assert [(i.floor, i.reason) for i in plan.skipped] == [("cover", reason)]
    expected = _export(_plan([panels[1]]))
    assert _export(plan) == expected and b"=IFCCURTAINWALL(" in expected
    # Прямой вызов писателя без предварительного отбора в plan_model.
    (building,) = plan.buildings
    (storey,) = building.storeys
    raw = replace(building, storeys=(replace(storey, facades=panels),))
    out = BytesIO()
    report = model_ifc(
        [raw],
        out,
        project_id=PROJECT,
        project_name=NAME,
        moment=MOMENT,
        view_definition=RV,
        include_facades=True,
    )
    assert report.skipped == (("k1 / unversioned / 1 / cover", reason),)
    assert out.getvalue() == expected


def test_unplaced_accepted_elements_are_reported_in_plan() -> None:
    source = _view(
        elements_v2=[
            _item("corner", "cladding_zone", 1000, 0, 5000, 2000),
            _item("low", "plinth", 0, -300, 2000, 300),
            _item("double", "window", 100, 500, 900, 2000),
            _item("step", "cladding_zone", 0, 2000, 2500, 4000),
        ]
    )
    binding = _one(source)
    assert binding.segments
    first = binding.segments[0]
    first.update(c1_mm=3000, end_mm=[3000, 0])
    binding.covered_edge_ids = None
    binding.segments.extend(
        [
            {
                **first,
                "edge_id": "corner",
                "c0_mm": 3000,
                "c1_mm": 6000,
                "start_mm": [3000, 0],
                "end_mm": [3000, 3000],
                "normal": [1, 0],
            },
            {
                **first,
                "edge_id": "step",
                "z_bottom_mm": 3000,
                "z_top_mm": 6000,
                "start_mm": [0, 200],
                "end_mm": [3000, 200],
            },
        ]
    )
    binding.depth_planes = [
        {
            "edge_id": first["edge_id"],
            "element_id": "double",
            "base_z_mm": 0,
            "floor_z_mm": 0,
            "plane_depth_mm": depth,
        }
        for depth in (10, 20)
    ]
    panels = build_facade_panels(source.view, binding)
    assert not panels
    plan = _plan(panels)
    assert not plan.complete
    assert {s.floor: s.reason for s in plan.skipped} == {
        "corner": "facade_outside_edge",
        "low": "facade_outside_storeys",
        "double": "facade_ambiguous_depth",
        "step": "facade_discontinuous_edge",
    }
    assert _plan(panels, False) == _plan([], False)


def test_empty_view_keeps_omissions_when_combined_with_another_document() -> None:
    missing = _item("missing", "window", 100, 700, 1000, 2000)
    missing.z_top_mm = None
    a = _view(elements_v2=[missing])
    b = _view(elements_v2=[_item("ok", "window", 2000, 700, 3000, 2000)])
    invalid = build_facade_panels(a.view, _one(a), revision_id=UUID(int=1))
    valid = build_facade_panels(b.view, _one(b), revision_id=UUID(int=2))
    assert not invalid and _plan(valid).complete
    combined = _plan(FacadePanels.combine(invalid, valid))
    assert not combined.complete and _export(combined) == _export(_plan(valid))
    assert [(s.floor, s.reason) for s in combined.skipped] == [
        ("missing", "facade_missing_profile")
    ]


@pytest.mark.parametrize("defect", ["a", "b", "normal", "end", "span"])
def test_bad_manual_segment_does_not_affect_other_segments(defect: str) -> None:
    source = _view(elements_v2=[_item("ok", "window", 500, 700, 1700, 2100)])
    binding = _one(source)
    binding.binding_status = "manual"
    assert binding.segments
    bad = binding.segments[0].copy()
    if defect in ("a", "b"):
        bad.pop(defect)
    elif defect == "normal":
        bad["normal"] = [0.00001, -0.99999]
    elif defect == "end":
        bad["end_mm"] = [5999.99, 0]
    else:
        bad["c1_mm"] = bad["c0_mm"]
    binding.segments.insert(0, bad)
    panels = build_facade_panels(source.view, binding)
    assert [p.element.element_id for p in panels] == ["ok"]
    plan = _plan(panels)
    assert not plan.complete
    assert [s.reason for s in plan.skipped] == ["facade_invalid_segment"]
    assert _export(plan).count(b"=IFCWINDOW(") == 1


def test_thin_legend_thickness_is_skipped_not_fatal() -> None:
    zone = _item("thin", "cladding_zone", 0, 0, 3000, 2500)
    zone.legend_key = "sheet_metal"
    source = _view(elements_v2=[zone])
    legend = FacadeLegendItemRead(
        id=PROJECT,
        job_id=source.view.job_id,
        revision_id=PROJECT,
        legend_key="sheet_metal",
        label="Лист стальной 0.7 мм",
        system="metal_cassette",
        material_label="Сталь",
        finish_thickness_mm=0.7,
        source_kind="observed",
        status="accepted",
        decided_by=PROJECT,
        decided_at=NOW,
        created_at=NOW,
    )
    panels = build_facade_panels(source.view, _one(source), legend_items=[legend])
    assert list(panels) == []
    assert [s.reason for s in panels.skipped] == ["facade_invalid_thickness"]


def test_polygon_at_storey_boundary_rounds_z_cleanly() -> None:
    # Polygon spanning y=0..0.69 with 3000..6000 mm would yield 2999.9999999999995 without rounding.
    poly = [(0.1, 0.0), (0.5, 0.0), (0.5, 0.69), (0.1, 0.69)]
    zone = _item("upper", "cladding_zone", 600, 3000, 3000, 6000)
    zone.polygon = poly
    source = _view(elements_v2=[zone])
    binding = _one(source)
    seg0 = binding.segments[0].copy()
    seg1 = binding.segments[0].copy()
    seg0["z_bottom_mm"], seg0["z_top_mm"] = 0, 3000
    seg1["z_bottom_mm"], seg1["z_top_mm"] = 3000, 6000
    binding.segments = [seg0, seg1]
    panels = build_facade_panels(source.view, binding)
    assert [p.element.element_id for p in panels] == ["upper"]
    assert panels[0].storeys == (3000,)
    assert not panels.skipped
