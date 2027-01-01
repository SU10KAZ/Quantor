"""PR-F5. Синтетические развёртки в мм, проверка площади, ВОР и доступа."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook, load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_facades as routes
from app.auth.resolver import get_auth_context
from app.contracts import cad_facades_v2 as v2
from app.contracts.cad_facades import FacadeFloor
from app.contracts.cad_vor import GROUP_KEY_PATTERN, CadVorSheetColumnsRead
from app.core.config import get_settings
from app.db.session import get_session
from app.domain import JobType
from app.main import create_app
from app.models import CadFacadeView, CadVorItem, Job, Project, Workspace
from app.services import cad_facades_v2, projects, vor_fill, vor_suggest_rules
from app.services.cad_building3d import WindowSource
from app.services.cad_facade_area import Polygon, area_mm2, rectangle
from app.services.cad_facade_binding import build_bindings
from app.services.cad_facade_takeoff import FacadeObjects, FacadeParameters, build_takeoff
from app.services.cad_facade_windows import SheetLevel
from app.services.vor_fill_export import fill_workbook
from app.services.vor_fill_facades import takeoff_read
from app.storage import get_object_storage
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_facade_binding import BOX, GRID, NOW, SLAB, _one, _opening, _plan, _view
from tests.test_cad_qa import BROKEN_PDF, _upload

REV = UUID(int=9)


def _item(
    key: str, kind: v2.FacadeElementKind, x: int = 0, z: int = 0, u: int = 6000, v: int = 3000
) -> v2.FacadeElementV2:
    return v2.FacadeElementV2(
        element_id=key,
        element_kind=kind,
        status="accepted",
        bbox=(x / 6000, 0, u / 6000, 1),
        z_bottom_mm=z,
        z_top_mm=v,
        system="brick" if kind in ("cladding_zone", "plinth", "parapet", "balcony") else "unknown",
    )


def _data(*elements: v2.FacadeElementV2, key: int = 1) -> FacadeObjects:
    src = _view(key=key, elements_v2=list(elements))
    return FacadeObjects(REV, src.view, _one(src))


def test_crossings_concave_holes_and_union() -> None:
    # У треугольников общая нижняя часть площадью 25, пересечение сторон при x=5.
    left = Polygon([(0, 0), (10, 0), (0, 10)])
    right = Polygon([(0, 0), (10, 0), (10, 10)])
    assert area_mm2([left, right]) == pytest.approx(75)
    assert area_mm2([left], [right]) == pytest.approx(25)
    shape = Polygon(
        [(0, 0), (10, 0), (10, 5), (5, 5), (5, 10), (0, 10)],
        [rectangle(1, 1, 4, 4).shell],
    )
    assert area_mm2([shape]) == pytest.approx(66)
    assert area_mm2([shape], [rectangle(2, 2, 6, 6)]) == pytest.approx(55)
    assert area_mm2([shape, rectangle(1, 1, 4, 4)]) == pytest.approx(75)
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            area_mm2([shape], [rectangle(0, 0, bad, 2)])


def test_union_clips_nested_and_overlapping_openings_once() -> None:
    data = _data(
        _item("zone", "cladding_zone"),
        _item("wall", "curtain_wall", 1000, 0, 4000, 2000),
        _item("inside", "window", 1500, 200, 2500, 1200),
        _item("overlap", "window", 3000, 1000, 6500, 2500),
    )
    [view] = build_takeoff([data]).views
    zone = next(e for e in view.elements if e.element_id == "zone")
    assert zone.s_gross_m2 == 18
    assert zone.s_deducted_m2 == pytest.approx(6 + 4.5 - 1)
    assert zone.s_net_m2 == pytest.approx(8.5, rel=0.0001)
    assert zone.deducted_element_ids == ["inside", "overlap", "wall"]
    assert view.s_unclassified_m2 == 0


def test_polygon_and_hole_in_takeoff() -> None:
    zone = _item("z", "cladding_zone")
    zone.polygon = [(0, 0), (1, 1), (0, 1)]
    data = _data(zone, _item("o", "window"))
    window = Polygon(rectangle(0, 0, 3000, 3000).shell, [rectangle(0, 0, 1000, 1000).shell])
    [view] = build_takeoff([replace(data, profiles={"o": window})]).views
    cut = next(e for e in view.elements if e.element_id == "z")
    assert cut.s_gross_m2 == 9
    assert cut.s_net_m2 == pytest.approx(9 - (6.75 - 1), rel=0.0001)


@pytest.mark.parametrize("loggia", [False, True])
def test_glazing_planes_cut_only_outer_openings(loggia: bool) -> None:
    plan, zone = _plan(), _item("zone", "cladding_zone")
    zone.legend_key = "material"
    items = [zone, _item("w", "window", 2000, 1000, 4000, 2000)]
    openings = [_opening("w", 1200 if loggia else 100, "wall")]
    if loggia:
        items.append(_item("screen", "curtain_wall", 1000, 0, 3000, 3000))
        openings.append(_opening("screen", -150, None))
    level = SheetLevel(0, 3000, True)
    windows = WindowSource(
        tuple(openings), (), [plan.floor.outline], "1", "А", level, 0, None, None, GRID, None
    )
    src = _view(elements_v2=items)
    binding = _one(src, replace(plan, windows=windows))
    planes = {p["opening_id"]: p for p in binding.depth_planes or [] if "opening_id" in p}
    assert planes["w"]["plane_depth_mm"] == (-1200 if loggia else -100)
    if loggia:
        assert planes["w"]["behind_glazing_of"] == "screen"
        assert planes["screen"]["plane_depth_mm"] == 150
    data = FacadeObjects(REV, src.view, binding, [_legend(src.view.job_id)])
    [view] = build_takeoff([data]).views
    result = {e.element_id: e for e in view.elements}
    assert result["zone"].deducted_element_ids == (["screen"] if loggia else ["w"])
    assert result["zone"].s_net_m2 == (12 if loggia else 16)
    assert result["w"].reveal_depth_mm == (None if loggia else 100)
    assert view.windows[0].m2 == 2 and view.windows[0].pcs == 1


def test_view_once_across_storeys_duplicate_and_overlapping_intervals() -> None:
    zone = _item("zone", "cladding_zone")
    a, b = _data(zone), _data(zone, key=2)
    a.view.floors = [FacadeFloor(label=str(i), floor=i, bbox=BOX) for i in range(1, 10)]
    [only] = build_takeoff([b, a]).views
    assert only.multiplier == 1 and only.elements[0].s_net_m2 == 18
    assert a.binding.segments and b.binding.segments
    a.binding.segments[0].update(c1_mm=4000, end_mm=[4000, 0])
    b.binding.segments[0].update(c0_mm=3000, start_mm=[3000, 0])
    report = build_takeoff([a, b])
    assert report == build_takeoff([b, a]) and not report.incomplete
    assert [v.elements[0].s_net_m2 for v in report.views] == [12, 6]
    [obj] = vor_fill.build_objects([], [], facades=report)
    assert obj.quantities[0].value == 18 and obj.trace_count == 2
    a.binding.covered_edge_ids = []
    assert not build_takeoff([a]).views


def test_shifted_plans_at_same_elevation_count_once() -> None:
    src = _view(elements_v2=[_item("z", "cladding_zone")])
    shifted = _plan(outline=[[x + 2, y + 2] for x, y in SLAB], offset_mm=(2, 2))
    [binding] = build_bindings([src], [_plan(), shifted])
    assert len(binding.covered_edge_ids or []) == 2
    data = FacadeObjects(REV, src.view, binding)
    [view] = build_takeoff([data]).views
    assert view.s_silhouette_m2 == view.elements[0].s_net_m2 == 18
    binding.binding_status = "manual"
    binding.depth_planes = [{"plane_depth_mm": 10**400}]
    assert "facade_invalid_depth" in build_takeoff([data]).warnings
    binding.segments, binding.covered_edge_ids = [{"edge_id": "missing"}], None
    report = build_takeoff([data])
    assert report.incomplete and not report.views and "facade_invalid_segment" in report.warnings


def test_missing_upper_storeys_incomplete() -> None:
    data = _data(_item("z", "cladding_zone", v=9000))
    report = takeoff_read([data])
    assert report.incomplete and "facade_element_outside_binding" in report.views[0].warnings
    [obj] = report.objects
    assert obj.quantities[0].value == 18 and obj.verification_status == "incomplete"


@pytest.mark.parametrize("kind", ["cladding_zone", "parapet", "belt_course", "curtain_wall"])
def test_rejected_candidates_unknown_and_raster(kind: v2.FacadeElementKind) -> None:
    candidate, rejected = _item("c", "window"), _item("r", "entrance_door")
    candidate.status, rejected.status = "candidate", "rejected"
    unknown = _item("u", kind)
    unknown.system, unknown.material_label = "unknown", "Образец"
    data = _data(unknown, candidate, rejected)
    report = takeoff_read([data])
    assert report.incomplete and "facade_system_unknown" in report.warnings
    [zone] = report.views[0].elements
    assert zone.s_net_m2 == 18 and not zone.deducted_element_ids
    assert not report.objects and "facade" in {u.kind for u in report.unavailable}
    for status in ("candidate", "rejected"):
        view = data.view.model_copy(update={"status": status})
        assert not build_takeoff([replace(data, view=view)]).views
    data.view.body = "raster"
    assert not build_takeoff([data]).views


@pytest.mark.parametrize("status", ["conflict", "ambiguous", "unlinked", "manual", "weak"])
def test_binding_status(status: v2.FacadeBindingStatus) -> None:
    data = _data(_item("zone", "cladding_zone"))
    data.binding.binding_status = status
    objects = vor_fill.build_objects([], [], facades=[data])
    if status in ("weak", "manual"):
        assert objects[0].quantities[0].value == 18
        assert (objects[0].verification_status == "hold_do_not_guess") == (status == "weak")
    else:
        assert objects == []


@pytest.mark.parametrize(("width", "gap", "warn"), [(5940, 0.18, False), (5880, 0.36, True)])
def test_unclassified_threshold(width: int, gap: float, warn: bool) -> None:
    data = _data(_item("zone", "cladding_zone", u=width))
    [view] = build_takeoff([data]).views
    assert view.s_silhouette_m2 == 18 and view.s_unclassified_m2 == pytest.approx(gap)
    assert view.incomplete == warn
    assert ("facade_area_unclassified" in view.warnings) == warn


def _legend(job_id: UUID) -> v2.FacadeLegendItemRead:
    return v2.FacadeLegendItemRead(
        legend_key="material",
        label="Кирпич",
        id=uuid4(),
        job_id=job_id,
        revision_id=REV,
        status="accepted",
        reveal_depth_mm=100,
        decided_at=NOW,
        decided_by=uuid4(),
        created_at=NOW,
    )


def test_reveals_only_with_confirmed_depth_and_matching_revision() -> None:
    zone = _item("z", "plinth")
    zone.legend_key = "material"
    window = _item("w", "window", 500, 500, 1500, 2000)
    data = _data(zone, window, _item("d", "entrance_door", 3000, 0, 4000, 2000))
    legend = _legend(data.view.job_id)
    for patch in ({"revision_id": uuid4()}, {"job_id": uuid4()}, {"status": "candidate"}):
        invalid = legend.model_copy(update=patch)
        [view] = build_takeoff([replace(data, legend_items=[invalid])]).views
        assert view.s_reveals_m2 is None and view.incomplete
        assert view.l_reveals_m == 9 and view.l_drip_m == 1
    [view] = build_takeoff([replace(data, legend_items=[legend])]).views
    assert not view.incomplete and view.s_reveals_m2 == pytest.approx(0.9)
    assert next(e.s_net_m2 for e in view.elements if e.element_id == "z") == 14.5
    [view] = build_takeoff([replace(data, reveal_depth_mm=120)]).views
    assert view.s_reveals_m2 == pytest.approx(1.08)


def test_grouping_grid_and_linear_elements() -> None:
    data = _data(
        _item("z", "cladding_zone"),
        _item("w", "window", 0, 0, 1000, 2000),
        _item("x", "window", 1000, 0, 2000, 2000),
        _item("g", "curtain_wall", 2000, 0, 6000, 3000),
        _item("p", "parapet", 0, 2500, 6000, 3000),
        _item("b", "balcony", 0, 0, 3000, 900),
    )
    params = FacadeParameters(cells=3, sash=2)
    glass = FacadeParameters(
        glazing_system="A", spandrel=True, mullions_mm=(1000, 2000), transoms_mm=(700,)
    )
    data = replace(data, parameters={"w": params, "x": params, "g": glass})
    [view] = build_takeoff([data]).views
    [win] = view.windows
    assert win.window_type_key == "1000x2000|cells=3|sash=2"
    assert win.pcs == 2 and win.m2 == 4
    [wall] = view.curtain_walls
    assert wall.m2 == 12 and wall.spandrel and wall.system == "A"
    assert wall.l_mullions_m == 6 and wall.l_transoms_m == 4
    objects = vor_fill.build_objects([], [], facades=[data])
    expected = {"cladding", "curtain_wall", "opening", "band", "balcony"}
    assert {obj.group_key.split("|")[1] for obj in objects} == expected
    band = next(o for o in objects if o.group_key.startswith("facade|band|"))
    assert {q.unit: q.value for q in band.quantities} == {"m": 6, "m2": 3}
    reveals = next(o for o in objects if "Откосы" in o.title)
    assert reveals.incomplete and [q.unit for q in reveals.quantities] == ["m"]


def test_vor_key_trace_and_copy_of_workbook() -> None:
    data = _data(_item("z", "cladding_zone"))
    data = replace(data, global_ids={"z": "0123456789ABCDEFGHIJKL"})
    [obj] = vor_fill.build_objects([], [], facades=[data])
    [other] = vor_fill.build_objects([], [], facades=[replace(data, revision_id=uuid4())])
    assert obj.kind == "facade" and obj.group_key == other.group_key
    assert re.fullmatch(GROUP_KEY_PATTERN, obj.group_key)
    [part] = obj.contributions
    assert (part.revision_id, part.page_index, part.view_key) == (REV, 0, "1")
    assert part.axes_label == "1–3" and part.global_id == data.global_ids["z"]
    assert obj.verification_status == "verified"
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.append(["№", "Работа", "Ед.", "Количество"])
    source = BytesIO()
    book.save(source)
    raw = source.getvalue()
    digest = sha256(raw).hexdigest()
    layout = CadVorSheetColumnsRead(
        sheet=sheet.title, header_row=1, rows_count=0, columns={"name": 2, "unit": 3}
    )
    copy = fill_workbook(raw, [layout], [], [obj], document_sha256=digest)
    assert sha256(raw).hexdigest() == digest and copy != raw
    output = load_workbook(BytesIO(copy)).worksheets[0]
    assert output.cell(4, 2).value == obj.title and output.cell(4, 5).value == 18


@pytest.mark.parametrize(
    ("kind", "word", "unit"),
    [
        ("cladding", "нвф", "m2"),
        ("plinth", "цокол", "m2"),
        ("opening", "окн", "pcs"),
        ("curtain_wall", "витраж", "m2"),
        ("band", "карниз", "m"),
        ("balcony", "огражден", "m"),
    ],
)
async def test_word_and_unit_priority(kind: str, word: str, unit: str) -> None:
    key = f"facade|{kind}|abcd"
    rule = vor_suggest_rules.rule_for(key)
    assert rule and word in rule.any and unit in rule.units and rule.adjustment(word) > 0
    session = AsyncMock(spec=AsyncSession)
    doc = uuid4()
    session.scalars.return_value = [
        CadVorItem(
            id=uuid4(), document_id=doc, row_no=i, name=word, name_norm=word, unit=u, sheet="ВОР"
        )
        for i, u in enumerate(("м3", unit), 1)
    ]
    first, second = await vor_fill.suggest(session, document_id=doc, key=key)
    assert first.item.unit == unit and first.score > second.score


@pytest.mark.parametrize(
    "flags", ["cad.export=true", "cad.facades_v2=true", "cad.export=true,cad.facades_v2=true"]
)
async def test_takeoff_api_flags_and_tenant(flags: str, monkeypatch: pytest.MonkeyPatch) -> None:
    context = make_context()
    project = Project(id=uuid4(), workspace_id=context.tenant)
    settings = clean_settings(feature_flags=flags)
    app = create_app(settings)
    app.dependency_overrides.update(
        {
            get_settings: lambda: settings,
            get_session: lambda: None,
            get_auth_context: lambda: context,
            get_object_storage: lambda: FakeObjectStorage(),
        }
    )

    async def lookup(session: object, *, workspace_id: UUID, project_id: UUID) -> Project | None:
        return (
            project if workspace_id == project.workspace_id and project_id == project.id else None
        )

    monkeypatch.setattr(projects, "get_project", lookup)
    source = _view(elements_v2=[_item("z", "cladding_zone")])
    resolved = AsyncMock(return_value=([(REV, source)], [_one(source)]))
    monkeypatch.setattr(routes, "_resolve_bindings", resolved)
    monkeypatch.setattr(cad_facades_v2, "list_legend", AsyncMock(return_value=[]))
    url = f"/api/v1/projects/{project.id}/cad/facades/takeoff"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as api:
        response = await api.get(url)
        if "," not in flags:
            assert (
                response.status_code == 403
                and response.json()["detail"]["code"] == "FEATURE_DISABLED"
            )
            resolved.assert_not_awaited()
            return
        assert response.status_code == 200
        assert response.json()["views"][0]["elements"][0]["s_net_m2"] == 18
        assert response.json()["objects"][0]["kind"] == "facade"
        app.dependency_overrides[get_auth_context] = lambda: make_context(workspace_id=uuid4())
        assert (await api.get(url)).status_code == 404
        resolved.assert_awaited_once()


async def test_persisted_binding_and_tenant(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], second_workspace: Workspace
) -> None:
    context = make_context()
    settings = clean_settings(feature_flags="cad.export=true,cad.facades_v2=true")
    async with build_api(context, settings=settings) as api:
        project, revision = await _upload(api, BROKEN_PDF)
        job = Job(
            workspace_id=context.tenant, project_id=UUID(project), job_type=JobType.CAD_FACADES
        )
        db_session.add(job)
        await db_session.flush()
        data = _data(_item("z", "cladding_zone"), _item("c", "curtain_wall", 0, 0, 3000, 3000))
        raw = data.view.model_dump(
            exclude={"id", "job_id", "elements_v2", "issues_v2", "ground_line_points", "decided_by"}
        )
        row = CadFacadeView(
            workspace_id=context.tenant,
            project_id=UUID(project),
            revision_id=UUID(revision),
            job_id=job.id,
            decided_by=context.principal.user_id,
            elements_v2={
                "elements": [e.model_dump(mode="json") for e in data.view.elements_v2],
                "ground_line_points": [],
            },
            **raw,
        )
        db_session.add(row)
        await db_session.commit()
        base = f"/api/v1/projects/{project}/cad/facades"
        body = {
            "group_key": "k1",
            "segments": data.binding.segments,
            "depth_planes": [{"element_id": "c", "spandrel": True, "mullions_mm": [1400]}],
        }
        assert (await api.put(f"{base}/views/{row.id}/binding", json=body)).status_code == 200
        url = f"{base}/takeoff"
        result = await api.get(url, params={"revision_id": revision})
        assert result.status_code == 200
        [view] = result.json()["views"]
        assert view["revision_id"] == revision and view["binding_status"] == "manual"
        assert view["curtain_walls"][0]["l_mullions_m"] == 3
        assert view["curtain_walls"][0]["spandrel"] is True
        assert (await api.get(url, params={"revision_id": str(uuid4())})).status_code == 404
    outsider = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(outsider, settings=settings) as api:
        assert (await api.get(url)).status_code == 404


def test_grid_clips_to_hole_and_parts() -> None:
    data = _data(_item("g", "curtain_wall"))
    profile = Polygon(rectangle(0, 0, 6000, 3000).shell, [rectangle(2500, 500, 3500, 1500).shell])
    grid = FacadeParameters(mullions_mm=(3000,), transoms_mm=(1000,))
    [view] = build_takeoff([replace(data, parameters={"g": grid}, profiles={"g": profile})]).views
    [glass] = view.curtain_walls
    assert (glass.m2, glass.l_mullions_m, glass.l_transoms_m) == (17, 2, 5)


def test_shifted_origin_and_storey_intervals() -> None:
    wall = _item("z", "cladding_zone")
    a, b = _data(wall), _data(wall, key=2)
    assert a.binding.segments and b.binding.segments
    a.binding.segments[0].update(c1_mm=4000, end_mm=[4000, 0], z_top_mm=1500)
    b.binding.segments[0].update(c0_mm=0, c1_mm=3000, start_mm=[3000, 0], b=-3000)
    [first, second] = build_takeoff([a, b]).views
    assert first.elements[0].s_net_m2 == 6
    assert second.elements[0].s_net_m2 == 7.5


def test_candidate_curtain_wall_does_not_suppress_window_deduction() -> None:
    zone = _item("z", "cladding_zone")
    win = _item("w", "window", 0.2, 0.2, 0.4, 0.6)
    screen = _item("cw", "curtain_wall", 0.1, 0.0, 0.5, 1.0)
    screen.status = "candidate"
    data = _data(zone, win, screen)
    assert data.binding.depth_planes is not None
    data.binding.depth_planes.append(
        {
            "element_id": "w",
            "edge_id": data.binding.segments[0]["edge_id"],
            "behind_glazing_of": "cw",
            "plane_depth_mm": -100,
        }
    )
    [view] = build_takeoff([data]).views
    cladding = next(e for e in view.elements if e.element_id == "z")
    assert cladding.s_deducted_m2 > 0
    assert "w" in cladding.deducted_element_ids


def test_different_slab_overhangs_keep_single_reference_frame() -> None:
    zone = _item("z", "cladding_zone", 0.0, 0.0, 1.0, 1.0)
    zone.z_bottom_mm, zone.z_top_mm = 0, 6000
    data = _data(zone)
    assert data.binding.segments
    seg1 = data.binding.segments[0].copy()
    seg2 = data.binding.segments[0].copy()
    # Storey 1 has 500 mm left overhang (-500..6000), storey 2 starts at 0 (0..6000).
    seg1.update(
        edge_id="e1",
        c0_mm=0,
        c1_mm=6500,
        start_mm=[-500, 0],
        end_mm=[6000, 0],
        a=6500,
        b=0,
        z_bottom_mm=0,
        z_top_mm=3000,
    )
    seg2.update(
        edge_id="e2",
        c0_mm=0,
        c1_mm=6000,
        start_mm=[0, 0],
        end_mm=[6000, 0],
        a=6000,
        b=0,
        z_bottom_mm=3000,
        z_top_mm=6000,
    )
    data.binding.segments = [seg1, seg2]
    data.binding.covered_edge_ids = ["e1", "e2"]
    [view] = build_takeoff([data]).views
    assert "facade_element_outside_binding" in view.warnings
    assert view.incomplete is True


def test_window_on_stepped_plane_and_shifted_storey_no_keyerror() -> None:
    zone = _item("z", "cladding_zone", 0.0, 0.0, 1.0, 1.0)
    zone.z_bottom_mm, zone.z_top_mm = 0, 6000
    # Window sits inside the 500 mm overhang shift region (only on storey 2, x=0..400).
    win = _item("w_shift", "window", 0.0, 0.0, 0.067, 0.5)
    win.z_bottom_mm, win.z_top_mm = 3500, 5000
    data = _data(zone, win)
    assert data.binding.segments
    seg1 = data.binding.segments[0].copy()
    seg2 = data.binding.segments[0].copy()
    seg1.update(
        edge_id="e1",
        c0_mm=0,
        c1_mm=6500,
        start_mm=[-500, 0],
        end_mm=[6000, 0],
        a=6500,
        b=0,
        z_bottom_mm=0,
        z_top_mm=3000,
    )
    seg2.update(
        edge_id="e2",
        c0_mm=0,
        c1_mm=6000,
        start_mm=[0, 500],
        end_mm=[6000, 500],
        a=6000,
        b=0,
        z_bottom_mm=3000,
        z_top_mm=6000,
    )
    data.binding.segments = [seg1, seg2]
    data.binding.covered_edge_ids = ["e1", "e2"]
    [view] = build_takeoff([data]).views
    assert any(e.element_id == "w_shift" for e in view.elements)
