"""Синтетические планы и виды. Все размеры в мм, X вида в долях листа."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_facades as routes
from app.contracts import cad_sections as sections
from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.contracts.cad_constructions import WallsOpening
from app.contracts.cad_facades import FacadeAxis, FacadeFloor, FacadeMark, FacadeViewRead
from app.contracts.cad_facades_v2 import FacadeBindingRead, FacadeElementV2
from app.domain import JobType, OverrideScope
from app.models import CadFacadeView, FeatureFlagOverride, Job
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_building3d_windows as windows
from app.services import cad_facade_windows as fw
from app.services.cad_facade_binding import Source, build_bindings
from app.services.cad_facade_geometry import Plan
from tests.test_cad_facade_windows import fwindow, plan_window
from tests.test_cad_model_ifc import _floor
from tests.test_cad_qa import BROKEN_PDF, _upload

NOW = datetime(2026, 12, 1, tzinfo=UTC)
BOX = (0.0, 0.0, 1.0, 1.0)
SLAB = [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]
GRID = b3d.FloorAxes({"1": 0, "2": 3000, "3": 6000}, {"A": 0, "B": 2000, "C": 4000}, None)
MARKS = (("1", 0), ("2", 3000), ("3", 6000))


def _plan(**updates: object) -> Plan:
    raw = _floor(outline=SLAB, walls=[], section="А", alignment="reference")
    return Plan(CadBuilding3dFloorRead.model_validate({**raw, **updates}), GRID, 1)


def _view(
    axes: tuple[tuple[str, int], ...] = MARKS, /, *, key: int = 1, **updates: object
) -> Source:
    view = FacadeViewRead(
        id=UUID(int=key),
        job_id=UUID(int=5),
        seq=0,
        page_index=0,
        view_key=str(key),
        title="Фасад",
        axis_from=axes[0][0],
        axis_to=axes[-1][0],
        corps="1",
        section="А",
        body="vector",
        scale_status="fitted",
        mm_per_pt=None,
        residual_mm=None,
        bbox=BOX,
        axes=[FacadeAxis(label=name, x=u / axes[-1][1], y=0.9, u_mm=u) for name, u in axes],
        marks=[],
        floors=[],
        windows=[],
        window_count=0,
        status="accepted",
        decided_by=UUID(int=3),
        decided_at=NOW,
    )
    return Source(view.model_copy(update=updates), NOW, NOW)


def _one(source: Source, plan: Plan | None = None) -> FacadeBindingRead:
    [read] = build_bindings([source], [plan or _plan()])
    return read


def _codes(read: FacadeBindingRead) -> list[str]:
    return [str(i["code"]) for i in read.issues or ()]


@pytest.mark.parametrize(
    ("labels", "angle", "normal"),
    [("123", 0, [0, -1]), ("ABC", 90, [1, 0]), ("321", 180, [0, 1]), ("CBA", 270, [-1, 0])],
)
def test_four_sides(labels: str, angle: int, normal: list[int]) -> None:
    step = 2000 if angle % 180 else 3000
    source = _view(tuple((label, i * step) for i, label in enumerate(labels)))
    result = _one(source)
    assert result.binding_status == "linked" and result.orientation_deg == angle
    assert result.axis_transform and result.axis_transform["a"] == pytest.approx(step * 2)
    assert result.segments and result.segments[0]["normal"] == normal
    assert result.covered_edge_ids == [result.segments[0]["edge_id"]]


@pytest.mark.parametrize("angle", [35, 45])
def test_rotated_shifted_outline_already_in_site_coordinates(angle: int) -> None:
    floor = b3d._rotated(_plan().floor, angle, 12000, -5000)
    result = _one(_view(), Plan(floor, GRID))
    assert result.orientation_deg == angle
    assert result.segments and result.segments[0]["start_mm"] == [12000, -5000]
    assert result.axis_transform and result.axis_transform["max_deviation_mm"] == pytest.approx(0)
    # Тот же фасад, но наклон задан самими осями на листе.
    rad = math.radians(angle)
    c, s = math.cos(rad), math.sin(rad)
    oblique = tuple(
        b3d.ObliqueAxis(label, (12000 + c * x, -5000 + s * x), (-s, c)) for label, x in MARKS
    )
    axes = b3d.FloorAxes({}, {}, None, oblique)
    result = _one(
        _view(), Plan(floor.model_copy(update={"rotation_deg": 0, "offset_mm": (0, 0)}), axes)
    )
    assert result.orientation_deg == angle and result.binding_status == "linked"


def test_unfolded_l_and_third_segment() -> None:
    plan = _plan(outline=[*SLAB[:3], [3000, 4000], [3000, 6000], [0, 6000]])
    marks = (*MARKS, ("B", 8000), ("C", 10000))
    read = _one(_view(marks), plan)
    assert read.binding_status == "linked"
    assert read.segments and [s["c0_mm"] for s in read.segments] == [0, 6000]
    # При дубле одной стороны оставшаяся грань развёртки остаётся учтённой.
    other = _view(marks, key=2, status="candidate")
    primary, partial = build_bindings([_view(), other], [plan])
    assert partial.covered_edge_ids and primary.covered_edge_ids
    assert set(partial.covered_edge_ids).isdisjoint(primary.covered_edge_ids)
    assert partial.segments and [s["c0_mm"] for s in partial.segments] == [6000]
    axes = replace(GRID, vertical={**GRID.vertical, "4": 4500})
    read = _one(_view((*marks, ("4", 11500))), replace(plan, axes=axes))
    assert read.covered_edge_ids and len(read.covered_edge_ids) == 3


def test_two_parts_gap_and_opposite_winding() -> None:
    second = [[x + 6100, y] for x, y in reversed(SLAB)]
    plan = _plan(outline_parts=[second])
    left = _one(_view((("A", 0), ("C", 4000))), plan)
    assert left.binding_status == "ambiguous"  # одинаковые оси у обоих корпусов
    # Сдвиг по Y позволяет установить корпус. Проба в 600 мм пересекла бы зазор.
    second = [[x + 6100, y + 1000] for x, y in reversed(SLAB)]
    plan = _plan(outline_parts=[second])
    first = _one(_view((("A", 0), ("C", 4000))), plan)
    assert first.segments and first.segments[0]["normal"] == [1, 0]
    assert first.segments[0]["start_mm"] == [6000, 0]
    axes = replace(GRID, horizontal={"D": 5000, "E": 1000})
    other = _one(_view((("D", 0), ("E", 4000))), replace(plan, axes=axes))
    assert other.segments and other.segments[0]["normal"] == [-1, 0]
    assert other.segments[0]["start_mm"] == [6100, 5000]


def test_multiple_chains_and_missing_slab_are_held() -> None:
    read = _one(_view(), _plan(outline_parts=[[[x, y + 4100] for x, y in SLAB]]))
    assert read.binding_status == "ambiguous" and not read.covered_edge_ids
    assert "facade_chain_ambiguous" in _codes(read)
    assert _one(_view(), _plan(outline_source="bbox")).binding_status == "unlinked"
    assert _one(_view(axis_from="3", axis_to="1")).binding_status == "unlinked"
    assert _one(_view(axes=_view().view.axes[:1])).binding_status == "unlinked"


def test_axis_noise_cannot_select_corps() -> None:
    axes = replace(GRID, vertical={**GRID.vertical, "2": 3001})
    second = replace(_plan(corps="2", group_key="k2"), axes=axes)
    [read] = build_bindings([_view(corps=None)], [_plan(), second])
    assert read.binding_status == "ambiguous" and read.group_key is None and not read.segments


def test_each_storey_keeps_its_outline() -> None:
    plans = []
    for i, dy in enumerate((-1200, -600, 0)):
        axes = replace(GRID, vertical={**GRID.vertical, "2": 3000 + i})
        floor = _plan(base_z_mm=3000 * (i - 1), outline=[[x, y + dy] for x, y in SLAB])
        plans.append(replace(floor, axes=axes, number=i))
    [read] = build_bindings([_view()], plans)
    assert read.binding_status == "linked" and len(read.covered_edge_ids or []) == 3
    assert [(s["z_bottom_mm"], s["z_top_mm"], s["start_mm"]) for s in read.segments or []] == [
        (-3000, 0, [0, -1200]),
        (0, 3000, [0, -600]),
        (3000, 6000, [0, 0]),
    ]


def test_shifted_edges_and_v1_windows() -> None:
    axes = replace(GRID, vertical={"4": 0, "5": 3000, "6": 6001})
    shifted = replace(_plan(outline=[[0, 1], [6001, 1], [6001, 4001], [0, 4001]]), axes=axes)
    b = _view((("4", 0), ("5", 3000), ("6", 6001)), key=2)
    plans = [_plan(), shifted]
    first, second = build_bindings([_view(), b], plans)
    assert first.binding_status == "linked" and "facade_duplicate_view" in _codes(second)
    assert second.binding_status == "weak" and not second.segments
    manual = first.model_copy(update={"binding_status": "manual"})
    assert not build_bindings([b], plans, saved=[manual])[0].covered_edge_ids
    a = _view(windows=[fwindow(0.2, 0.4, 900, 2400)], window_count=1)
    assert all(r.binding_status == "conflict" for r in build_bindings([a, b], plans))
    b.view.windows = [fwindow(0.2, 0.5, 900, 2400)]
    b.view.window_count = 1
    assert all(r.binding_status == "conflict" for r in build_bindings([a, b], plans))


def test_adjacent_intervals_and_partial_manual() -> None:
    axes = replace(GRID, vertical={**GRID.vertical, "4": 9000, "5": 12000})
    plan = replace(_plan(outline=[[2 * x, y] for x, y in SLAB]), axes=axes)
    right = _view((("3", 0), ("4", 3000), ("5", 6000)), key=2)
    a, b = build_bindings([_view(), right], [plan])
    assert a.binding_status == b.binding_status == "linked" and not a.issues and not b.issues
    assert a.segments and b.segments and a.segments[0]["c1_mm"] == b.segments[0]["c0_mm"] == 6000
    manual = a.model_copy(update={"binding_status": "manual"})
    window = fwindow(0.6, 0.8, 900, 2400)
    full = _view((("1", 0), ("5", 12000)), key=3, windows=[window], window_count=1)
    assert build_bindings([_view(), full], [plan])[1].binding_status == "linked"
    kept = build_bindings([full], [plan], saved=[manual])[0]
    assert kept.segments and kept.segments[0]["start_mm"] == [6000, 0]
    assert kept.segments[0]["end_mm"] == [12000, 0]


def test_lsq_residual_and_independent_units_check() -> None:
    axes = _view().view.axes
    axes[1].x = 0.6
    result = _one(_view(axes=axes))
    assert result.binding_status == "unlinked" and fw.CODE_AXES_MISMATCH in _codes(result)
    two = _view((("1", 0), ("3", 6000)))
    two.view.axes[1].u_mm = 6180
    assert _one(two).binding_status == "linked"
    two.view.axes[1].u_mm = 6181
    assert fw.CODE_UNITS_MISMATCH in _codes(_one(two))


def _element(kind: str, top: int, *, left: float = 0, right: float = 1) -> FacadeElementV2:
    return FacadeElementV2.model_validate(
        {
            "element_id": kind,
            "element_kind": kind,
            "bbox": [left, 0, right, 1],
            "z_bottom_mm": 900 if kind == "window" else 0,
            "z_top_mm": top,
            "status": "accepted",
        }
    )


def _level_view(delta: int = 0, *, key: int = 1, **updates: object) -> Source:
    floors = [
        FacadeFloor(label=str(i), floor=i, mark_mm=z, bbox=BOX)
        for i, z in enumerate([0, 3000 + delta], 1)
    ]
    tips = [
        FacadeMark(value_mm=z, text=str(z), bbox=BOX, tip=(0, y), used=True)
        for z, y in [(0, 0.9), (3000 + delta, 0.5)]
    ]
    return _view(key=key, floors=floors, marks=tips, **updates)


@pytest.mark.parametrize("scale", ["weak", "fitted"])
def test_raster_only_observed_floor_pairs(scale: str) -> None:
    source = _level_view(
        body="raster",
        scale_status=scale,
        elements_v2=[_element("window", 2200), _element("cladding_zone", 3000)],
    )
    result = _one(source)
    assert result.binding_status == ("weak" if scale == "weak" else "linked")
    assert isinstance(result.storey_alignment, list)
    assert result.storey_alignment[0]["height_mm"] == 3000
    assert result.depth_planes is None
    assert "window" not in result.model_dump_json() and "cladding" not in result.model_dump_json()
    source.view.marks[0].tip = None
    assert not _one(source).storey_alignment


def test_stack_height_control() -> None:
    plan = _plan(floor_height_known=False, floor_height_source="derived_stack")
    assert not _one(_level_view(50), plan).issues
    result = _one(_level_view(51), plan)
    assert "facade_storey_elevation_mismatch" in _codes(result)
    assert isinstance(result.storey_alignment, list)
    assert result.storey_alignment[1]["elevation_mm"] == 3051


def test_section_window_control() -> None:
    window = sections.SectionWindow(
        sill_mm=900, head_mm=2400, height_mm=1500, source="observed", dims=[], bbox=BOX
    )
    level = sections.SectionLevelFile(
        elevation_mm=0,
        upper_elevation_mm=2800,
        floor=1,
        source="observed",
        evidence="тест",
        markup=sections.SectionMarkup(upper_mark=BOX, lower_mark=BOX, band=BOX, dims=[]),
        windows=[window],
    )
    page = sections.SectionPageFile(
        page_index=0, page_size_pt=(50, 50), rotation=0, corps="1", levels=[level]
    )
    for height, mismatch in [(2450, False), (2451, True)]:
        view = _view(elements_v2=[_element("window", height)])
        [result] = build_bindings([view], [_plan()], sections=[page])
        assert ("facade_section_window_mismatch" in _codes(result)) is mismatch
    extra = _element("window", 1900, left=0.6)
    view.view.elements_v2 = [_element("window", 2400, right=0.5), extra]
    assert build_bindings([view], [_plan()], sections=[page])[0].binding_status == "linked"
    view.view.elements_v2 = [_element("window", 2451)]
    page.corps = "2"
    assert not build_bindings([view], [_plan()], sections=[page])[0].issues


@pytest.mark.parametrize(
    ("kind", "base", "delta", "conflict"),
    [
        ("window", 2300, 51, True),
        ("window", 2300, 50, False),
        ("cladding_zone", 3000, 61, True),
        ("cladding_zone", 3000, 60, False),
    ],
)
def test_duplicate_conflict(kind: str, base: int, delta: int, conflict: bool) -> None:
    a = _view(elements_v2=[_element(kind, base)])
    b = _view(key=2, elements_v2=[_element(kind, base + delta)])
    results = build_bindings([a, b], [_plan()])
    if conflict:
        assert all(r.binding_status == "conflict" for r in results)
        assert all("facade_duplicate_view_conflict" in _codes(r) for r in results)
    else:
        assert sum(bool(r.covered_edge_ids) for r in results) == 1


def test_duplicate_net_excludes_overlapping_openings_once() -> None:
    zone = _element("cladding_zone", 3000)
    opening = _element("window", 2400, right=0.5)
    door = _element("entrance_door", 2400, right=0.5)
    a = _view(elements_v2=[zone, door, opening])
    b = _view(key=2, elements_v2=[zone, door])
    assert build_bindings([a, b], [_plan()])[0].binding_status == "linked"
    b.view.elements_v2 = [zone]
    assert build_bindings([a, b], [_plan()])[0].binding_status == "conflict"


def test_precedence_and_manual_unchanged() -> None:
    best = replace(_view(key=8), revision_created_at=NOW + timedelta(days=1))
    others = [
        _view(key=2, status="candidate"),
        _level_view(key=3, body="raster"),
        _view(key=4, scale_status="weak"),
        _view(key=5),
    ]
    reads = build_bindings([*others, best], [_plan()])
    assert all(not r.covered_edge_ids for r in reads[:-1])
    assert reads[-1].binding_status == "linked"
    manual = reads[0].model_copy(update={"binding_status": "manual", "orientation_deg": 71})
    manual.covered_edge_ids = reads[-1].covered_edge_ids
    original = manual.model_dump_json()
    first, last = build_bindings(
        [others[0], best], [_plan()], saved={manual.facade_view_id: manual}
    )
    assert first is manual and manual.model_dump_json() == original
    assert not last.covered_edge_ids
    others[0].view.status = "rejected"
    _, last = build_bindings([others[0], best], [_plan()], saved=[manual])
    assert last.binding_status == "linked" and not last.issues


def _opening(key: str, y: int, host: str | None) -> WallsOpening:
    opening, extra = plan_window(key, 2000, 4000, y - 50, y + 50)
    update = {"host_id": host, "lintel": extra.lintel, "thickness_mm": 100}
    return opening.model_copy(update=update)


def test_loggia_retains_inner_window_and_unhosted_screen_reaches_next_slab() -> None:
    plan = _plan()
    source = b3d.WindowSource(
        openings=(_opening("outer", -150, None), _opening("inner", 1200, "wall")),
        extras=(),
        slab_rings=[plan.floor.outline],
        corps="1",
        section="А",
        level=fw.SheetLevel(0, 3000, True),
        opening_floor_z_mm=0,
        manual_sill_mm=None,
        manual_head_mm=None,
        axes=GRID,
        frame_problem=None,
    )
    items = [_element("window", 2400), _element("curtain_wall", 3000)]
    read = _one(_view(elements_v2=items), replace(plan, windows=source))
    planes = {p["opening_id"]: p for p in read.depth_planes or [] if "opening_id" in p}
    assert planes["outer"]["has_host_wall"] is False
    assert planes["inner"]["behind_glazing_of"] == "curtain_wall"
    assert planes["inner"]["plane_depth_mm"] == -1200
    assert planes["outer"]["plane_depth_mm"] == 150
    loaded = fw.LoadedViews([])
    assert not windows.floor_windows(source, 0, loaded).windows
    result = windows.floor_windows(source, 0, loaded, elements_v2=items, binding=read)
    floor = plan.floor.model_copy(update={"windows": result.windows})
    [glass, inner] = windows.finalize_windows(floor).windows or []
    assert (inner.glass_z_bottom_mm, inner.glass_z_top_mm) == (900, 2400)
    assert isinstance(glass, windows.CurtainWallRead) and glass.has_host_wall is False
    assert glass.sill_z_bottom_mm == glass.glass_z_bottom_mm == 0
    assert glass.lintel_z_top_mm == glass.glass_z_top_mm == 3000
    assert glass.shell == source.openings[0].lintel
    read.binding_status = "conflict"
    assert not windows.floor_windows(source, 0, loaded, elements_v2=items, binding=read).windows


def test_stepped_facade_depths() -> None:
    bay = [[1000, 0], [1000, -600], [2000, -600], [2000, 0]]
    recess = [[4000, 0], [4000, 1200], [5000, 1200], [5000, 0]]
    plan = _plan(outline=[SLAB[0], *bay, *recess, *SLAB[1:]])
    read = _one(_view(), plan)
    assert read.binding_status == "linked"
    assert [p["plane_depth_mm"] for p in read.depth_planes or ()] == [-1200, 0, 600]


async def test_get_computes_then_keeps_put(
    db_session: AsyncSession, api: AsyncClient, workspace_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    for flag in ("cad.export", "cad.facades_v2"):
        db_session.add(
            FeatureFlagOverride(
                flag_key=flag, scope=OverrideScope.SYSTEM, enabled=True, reason="тест"
            )
        )
    await db_session.commit()
    project, revision = await _upload(api, BROKEN_PDF)
    base = f"/api/v1/projects/{project}"
    job = Job(workspace_id=workspace_id, project_id=UUID(project), job_type=JobType.CAD_FACADES)
    db_session.add(job)
    await db_session.flush()
    raw = _view(status="candidate", decided_at=None, decided_by=None).view.model_dump(
        mode="json", exclude={"elements_v2", "issues_v2", "ground_line_points", "job_id", "id"}
    )
    view = CadFacadeView(
        workspace_id=workspace_id,
        project_id=UUID(project),
        revision_id=UUID(revision),
        job_id=job.id,
        **raw,
    )
    db_session.add(view)
    await db_session.commit()
    assemble = AsyncMock()
    monkeypatch.setattr(assembly, "assemble_building3d", assemble)
    monkeypatch.setattr(routes, "_plans", lambda _: [_plan()])
    url = f"{base}/cad/facades/bindings?revision_id={revision}"
    [auto] = (await api.get(url)).json()
    assert auto["binding_status"] == "linked" and auto["covered_edge_ids"]
    put = await api.put(f"{base}/cad/facades/views/{view.id}/binding", json={"group_key": "g"})
    assert (await api.get(url)).json() == [put.json()]
    assemble.assert_awaited_once()


def test_view_elevation_span_excludes_basement_and_separates_bottom_top() -> None:
    basement = replace(
        _plan(),
        number=-1,
        floor=_plan().floor.model_copy(
            update={
                "base_z_mm": -3000,
                "floor_height_mm": 3000,
                "floor_height_known": True,
                "elevation_known": True,
            }
        ),
    )
    first = replace(
        _plan(),
        number=1,
        floor=_plan().floor.model_copy(
            update={
                "base_z_mm": 0,
                "floor_height_mm": 3000,
                "floor_height_known": True,
                "elevation_known": True,
            }
        ),
    )
    second = replace(
        _plan(),
        number=2,
        floor=_plan().floor.model_copy(
            update={
                "base_z_mm": 3000,
                "floor_height_mm": 3000,
                "floor_height_known": True,
                "elevation_known": True,
            }
        ),
    )
    low = _view(key=1, windows=[fwindow(0.1, 0.3, 900, 2400)])
    low = replace(low, view=low.view.model_copy(update={"marks": [], "floors": []}))
    high = _view(key=2, windows=[fwindow(0.1, 0.3, 3900, 5400)])
    high = replace(high, view=high.view.model_copy(update={"marks": [], "floors": []}))
    r_low, r_high = build_bindings([low, high], [basement, first, second])
    assert r_low.binding_status == "linked" and [s["floor"] for s in r_low.segments] == [1]
    assert r_high.binding_status == "linked" and [s["floor"] for s in r_high.segments] == [2]


async def test_get_ignores_manual_binding_of_rejected_view(
    db_session: AsyncSession, api: AsyncClient, workspace_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    for flag in ("cad.export", "cad.facades_v2"):
        db_session.add(
            FeatureFlagOverride(
                flag_key=flag, scope=OverrideScope.SYSTEM, enabled=True, reason="тест"
            )
        )
    await db_session.commit()
    project, revision = await _upload(api, BROKEN_PDF)
    base = f"/api/v1/projects/{project}"
    job = Job(workspace_id=workspace_id, project_id=UUID(project), job_type=JobType.CAD_FACADES)
    db_session.add(job)
    await db_session.flush()
    rej_raw = _view(key=1, status="rejected", decided_at=None, decided_by=None).view.model_dump(
        mode="json", exclude={"elements_v2", "issues_v2", "ground_line_points", "job_id", "id"}
    )
    acc_raw = _view(key=2, status="accepted", decided_at=None, decided_by=None).view.model_dump(
        mode="json", exclude={"elements_v2", "issues_v2", "ground_line_points", "job_id", "id"}
    )
    rej_raw["seq"] = 0
    acc_raw["seq"] = 1
    rej_raw["decided_at"] = acc_raw["decided_at"] = datetime(2026, 12, 1, tzinfo=UTC)
    rej_raw["decided_by"] = acc_raw["decided_by"] = workspace_id
    rej = CadFacadeView(
        workspace_id=workspace_id,
        project_id=UUID(project),
        revision_id=UUID(revision),
        job_id=job.id,
        **rej_raw,
    )
    acc = CadFacadeView(
        workspace_id=workspace_id,
        project_id=UUID(project),
        revision_id=UUID(revision),
        job_id=job.id,
        **acc_raw,
    )
    db_session.add_all([rej, acc])
    await db_session.commit()
    put = await api.put(f"{base}/cad/facades/views/{rej.id}/binding", json={"group_key": "g"})
    assert put.status_code == 200
    monkeypatch.setattr(assembly, "assemble_building3d", AsyncMock())
    monkeypatch.setattr(routes, "_plans", lambda _: [_plan()])
    rows = {
        r["facade_view_id"]: r
        for r in (await api.get(f"{base}/cad/facades/bindings?revision_id={revision}")).json()
    }
    assert rows[str(rej.id)]["binding_status"] == "manual"
    assert rows[str(acc.id)]["binding_status"] == "linked" and rows[str(acc.id)]["covered_edge_ids"]
