"""«Здание» в тела IFC (ADR-0071): отбор одобренного, высоты и причины пропуска."""

from __future__ import annotations

import uuid
from typing import Any

from app.contracts.cad_building3d import CadBuilding3dFloorRead, CadBuilding3dRead
from app.services import cad_building3d_overviews as overviews
from app.services import cad_model_ifc
from app.services.cad_building3d import NO_AXES, BuiltFloor
from app.services.cad_plan_parts import Footprint, PlanSheet

RING = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
JOB = uuid.UUID(int=1)
APPROVAL = uuid.UUID(int=99)
APPROVED = cad_model_ifc.ViewApproval(APPROVAL)


def _wall(wall_id: str, **changes: Any) -> dict[str, Any]:
    return {"id": wall_id, "kind": "monolith_wall", "shell": RING, **changes}


def _floor(page: int = 0, **changes: Any) -> dict[str, Any]:
    return {
        "job_id": JOB,
        "revision_id": uuid.UUID(int=2),
        "document_id": uuid.UUID(int=3),
        "page_index": page,
        "view": 1,
        "label": f"План {page + 1} этажа",
        "elevation_known": True,
        "base_z_mm": 3000 * page,
        "floor_height_mm": 3000,
        "floor_height_known": True,
        "slab_thickness_mm": 200,
        "slab_thickness_known": True,
        "outline": RING,
        "outline_source": "slab",
        "bbox": None,
        "corps": "1",
        "section": None,
        "group_key": "k1",
        "group_label": "Корпус 1",
        "offset_mm": (0.0, 0.0),
        "alignment": "axes",
        "alignment_axes": [],
        "alignment_message": None,
        "walls": [_wall("w1")],
        **changes,
    }


def _group(key: str = "k1", **changes: Any) -> dict[str, Any]:
    return {
        "key": key,
        "label": "Корпус 1",
        "floor_count": 2,
        "aligned_count": 2,
        "placement": "reference",
        "site_offset_mm": (0.0, 0.0),
        "placement_axes": [],
        "placement_anchor": None,
        "placement_message": None,
        **changes,
    }


def _plan(
    *floors: dict[str, Any],
    groups: list[dict[str, Any]] | None = None,
    approval: cad_model_ifc.ViewApproval | None = APPROVED,
    **changes: Any,
) -> cad_model_ifc.ModelPlan:
    building = CadBuilding3dRead.model_validate(
        {
            "units": "mm",
            "floors": list(floors),
            "groups": groups or [_group()],
            "warnings": [],
            **changes,
        }
    )
    approvals = {cad_model_ifc.sheet_key(f): approval for f in building.floors if approval}
    return cad_model_ifc.plan_model(building, approvals)


def _reasons(plan: cad_model_ifc.ModelPlan) -> list[str]:
    return [item.reason for item in plan.skipped]


def test_heights_match_the_building_viewer() -> None:
    plan = _plan(_floor(1, walls=[_wall("w1"), _wall("w2", top_mm=4500)]))
    (storey,) = plan.buildings[0].storeys
    slab, by_floor, by_mark = storey.solids
    assert (slab.z_bottom, slab.z_top) == (2800, 3000)
    assert (by_floor.z_bottom, by_floor.z_top) == (3000, 5800)
    assert (by_mark.z_bottom, by_mark.z_top) == (3000, 4500)
    assert by_floor.props["Верх принят по высоте этажа"] is True
    assert by_mark.props["Верх принят по высоте этажа"] is False
    assert slab.props["Одобрение вида"] == str(APPROVAL)


def test_view_without_approval_is_not_exported() -> None:
    plan = _plan(_floor(), approval=None)
    assert plan.buildings == ()
    assert plan.floors_exported == 0
    assert _reasons(plan) == [cad_model_ifc.REASON_NOT_APPROVED]


def test_unknown_place_is_not_exported() -> None:
    plan = _plan(
        _floor(0, elevation_known=False),
        _floor(1, alignment="none"),
        _floor(2, group_key="k2"),
        groups=[_group(), _group("k2", placement="none")],
    )
    assert plan.buildings == ()
    assert _reasons(plan) == [
        cad_model_ifc.REASON_NO_ELEVATION,
        cad_model_ifc.REASON_NOT_ALIGNED,
        cad_model_ifc.REASON_NOT_PLACED,
    ]


def test_single_floor_needs_no_alignment() -> None:
    plan = _plan(_floor(alignment="none"), groups=[_group(floor_count=1, placement="none")])
    assert plan.floors_exported == 1


def test_pending_height_and_bbox_slab_are_reported() -> None:
    plan = _plan(
        _floor(outline_source="bbox", walls=[_wall("w1"), _wall("w2", height_pending=True)])
    )
    (storey,) = plan.buildings[0].storeys
    assert [solid.kind for solid in storey.solids] == ["monolith_wall"]
    assert _reasons(plan) == [cad_model_ifc.REASON_SLAB_BBOX, cad_model_ifc.REASON_HEIGHT_PENDING]


def test_level_zones_replace_outline_and_keep_holes() -> None:
    hole = [[1000, 1000], [2000, 1000], [2000, 2000]]
    zone = {
        "shell": RING,
        "holes": [hole],
        "top_mm": 450,
        "mark_mm": None,
        "max_mm": None,
        "source": "marks",
    }
    plan = _plan(_floor(levels=[zone], walls=[]))
    (slab,) = plan.buildings[0].storeys[0].solids
    assert (slab.z_bottom, slab.z_top) == (250, 450)
    assert len(slab.holes) == 1
    assert cad_model_ifc.NOTE_SLAB_HOLES not in plan.notes


def test_open_remark_after_approval_keeps_the_view_out() -> None:
    plan = _plan(_floor(), approval=cad_model_ifc.ViewApproval(APPROVAL, open_remarks=True))
    assert plan.buildings == ()
    assert _reasons(plan) == [cad_model_ifc.REASON_REMARKS]


def test_walls_newer_than_approval_are_marked() -> None:
    plan = _plan(_floor(), approval=cad_model_ifc.ViewApproval(APPROVAL, walls_newer=True))
    (storey,) = plan.buildings[0].storeys
    assert all(s.props["Конструкции пересчитаны после одобрения"] is True for s in storey.solids)
    assert any("пересчитаны после одобрения" in note for note in plan.notes)


def test_wall_around_a_shaft_keeps_its_hole() -> None:
    hole = [[200, 200], [5800, 200], [5800, 3800], [200, 3800]]
    plan = _plan(_floor(walls=[_wall("w1", holes=[hole])]))
    wall = plan.buildings[0].storeys[0].solids[-1]
    assert wall.holes == [[(200, 200), (5800, 200), (5800, 3800), (200, 3800)]]


def _reduced(
    excluded: set[str], slab_left: dict[str, float], **changes: Any
) -> cad_model_ifc.ModelPlan:
    """Общий план, урезанный настоящим `reduced`: части 1 и 2 плиты и две стены."""
    square = ((0, 0), (6000, 0), (6000, 4000), (0, 4000))
    small = ((9000, 0), (10000, 0), (10000, 1000), (9000, 1000))
    floor = CadBuilding3dFloorRead.model_validate(
        _floor(outline_parts=[small], walls=[_wall("w1"), _wall("w2")], **changes)
    )
    plan = PlanSheet(
        document_id=uuid.UUID(int=3),
        part=False,
        floors=frozenset({1}),
        forced=False,
        footprints=(
            Footprint("slab", "slab", (square,)),
            Footprint("slab-2", "slab", (small,)),
            Footprint("w1", "wall", (square,)),
            Footprint("w2", "wall", (square,)),
        ),
    )
    item = overviews.reduced(
        BuiltFloor(floor, (0.0, 0.0, 0, 0), NO_AXES, plan=plan), frozenset(excluded)
    )
    sheet = {
        "job_id": JOB,
        "revision_id": uuid.UUID(int=2),
        "page_index": 0,
        "view": 1,
        "label": "Общий план",
        "excluded_ids": sorted(excluded),
        "slab_left": slab_left,
        "message": "",
    }
    return _plan(item.floor.model_dump(), reduced_sheets=[sheet])


def _names(plan: cad_model_ifc.ModelPlan) -> list[str]:
    return [solid.key.rsplit("-v1-", 1)[1] for solid in plan.buildings[0].storeys[0].solids]


def test_rest_of_the_overview_slab_is_exported() -> None:
    plan = _reduced({"slab", "w1"}, {})
    slab, _wall_left = plan.buildings[0].storeys[0].solids
    assert _names(plan) == ["slab", "w2"]
    assert max(x for x, _ in slab.shell) == 10000
    assert _reasons(plan) == []


def test_overview_slab_moved_to_parts_is_not_a_loss() -> None:
    plan = _reduced({"slab", "slab-2", "w1"}, {})
    assert _names(plan) == ["w2"]
    assert _reasons(plan) == []


def test_partly_shared_overview_slab_is_reported() -> None:
    zone = {
        "shell": RING,
        "holes": [],
        "top_mm": 450,
        "mark_mm": None,
        "max_mm": None,
        "source": "marks",
    }
    for plan in (_reduced({"w1"}, {"slab": 0.6}), _reduced({"slab"}, {}, levels=[zone])):
        assert "w2" in _names(plan) and all(name.startswith("w") for name in _names(plan))
        assert _reasons(plan) == [cad_model_ifc.REASON_SLAB_SHARED]


def test_partial_plans_of_one_level_share_a_storey() -> None:
    plan = _plan(_floor(0), _floor(1, base_z_mm=0))
    (storey,) = plan.buildings[0].storeys
    assert len(storey.solids) == 4
    assert len({solid.key for solid in storey.solids}) == 4
