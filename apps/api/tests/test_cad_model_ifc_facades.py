"""Выгрузка IFC и сборка ВОР читают одни и те же принятые фасады (ADR-0082)."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from unittest.mock import ANY, AsyncMock, Mock, call
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_facades, cad_vor_collect
from app.contracts.cad_building3d import CadBuilding3dRead
from app.domain import OverrideScope
from app.models import FeatureFlagOverride, Job, Project
from app.services import (
    cad_building3d_assembly,
    cad_facades_v2,
    cad_finish_templates,
    cad_model_ifc,
    cad_partitions,
    cad_project_context,
    cad_roof_templates,
    cad_waterproofing_templates,
    feature_flags,
    model_ifc,
    projects,
    vor_fill,
    vor_fill_underground,
)
from app.services import cad_model_ifc_job as export
from app.services.ifc_step import ifc_guid
from app.storage.keys import model_ifc_key
from tests import test_cad_building3d_cache as building_cache
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_facade_binding import NOW, _one, _view
from tests.test_cad_facade_takeoff import REV, _item, _legend
from tests.test_cad_model_ifc import APPROVED, JOB, _floor, _group


def _facades(
    monkeypatch: pytest.MonkeyPatch, *, conflict: bool = False
) -> tuple[AsyncMock, AsyncMock]:
    zone = _item("finish", "cladding_zone")
    zone.legend_key = "material"
    source = _view(elements_v2=[zone])
    binding = _one(source)
    if conflict:
        binding.binding_status = "conflict"
    other = _view(key=2, elements_v2=[zone], status="candidate")
    raster = _view(key=3, elements_v2=[zone], body="raster")
    resolved = AsyncMock(
        return_value=(
            [(REV, source), (REV, other), (REV, raster)],
            [_one(other), binding, _one(raster)],
        )
    )
    legend = _legend(source.view.job_id)
    legend.finish_thickness_mm = 32
    legend.material_label = "Керамика"
    wrong = legend.model_copy(update={"finish_thickness_mm": 5, "material_label": "Бетон"})
    items = AsyncMock(
        return_value=[
            legend,
            wrong.model_copy(update={"revision_id": uuid4()}),
            wrong.model_copy(update={"job_id": uuid4()}),
            wrong.model_copy(update={"status": "candidate"}),
        ]
    )
    monkeypatch.setattr(cad_facades, "_resolve_bindings", resolved)
    monkeypatch.setattr(cad_facades_v2, "list_legend", items)
    return resolved, items


@pytest.mark.parametrize("accepted", [False, True])
async def test_accepted_facades_checks_vector_before_binding(
    monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    """Выполняем сам SELECT без PostgreSQL, в том числе с чужим и осиротевшим видами."""
    session = AsyncMock(spec=AsyncSession)
    project = Project(id=uuid4(), workspace_id=uuid4())
    storage = FakeObjectStorage()
    resolved, items = _facades(monkeypatch)
    workspace, own = project.workspace_id.hex, project.id.hex
    rows = [
        (workspace, own, REV.hex, "accepted", "raster"),
        (workspace, own, REV.hex, "candidate", "vector"),
        (workspace, own, REV.hex, "rejected", "vector"),
        (workspace, uuid4().hex, REV.hex, "accepted", "vector"),
        (uuid4().hex, own, REV.hex, "accepted", "vector"),
        (workspace, own, uuid4().hex, "accepted", "vector"),
    ]
    if accepted:
        rows.append((workspace, own, REV.hex, "accepted", "vector"))
    with create_engine("sqlite://").connect() as db:
        db.exec_driver_sql("CREATE TABLE document_revisions (id TEXT)")
        db.exec_driver_sql("INSERT INTO document_revisions VALUES (?)", (REV.hex,))
        db.exec_driver_sql(
            "CREATE TABLE cad_facade_views (id TEXT, workspace_id TEXT, project_id TEXT, "
            "revision_id TEXT, status TEXT, body TEXT)"
        )
        db.exec_driver_sql(
            "INSERT INTO cad_facade_views VALUES (?, ?, ?, ?, ?, ?)",
            [(uuid4().hex, *row) for row in rows],
        )
        session.scalar.side_effect = db.scalar
        result = await cad_vor_collect.accepted_facades(session, storage, project)
    session.scalar.assert_awaited_once()
    if not accepted:
        assert result == []
        resolved.assert_not_awaited()
        items.assert_not_awaited()
        return
    resolved.assert_awaited_once_with(session, storage, project, None)
    items.assert_awaited_once_with(session, project)
    [facade] = result
    assert facade.view == resolved.return_value[0][0][1].view
    assert facade.legend_items == [items.return_value[0]]


@pytest.mark.parametrize(
    ("enabled", "v2", "profile"),
    [
        (False, True, export.VIEW_REFERENCE_12),
        (True, False, export.VIEW_REFERENCE_12),
        (True, True, export.VIEW_COORDINATION),
        (True, True, export.VIEW_REFERENCE_12),
    ],
)
async def test_ifc_job_facades(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, v2: bool, profile: str
) -> None:
    project = Project(id=uuid4(), workspace_id=uuid4(), name="Корпус")
    job = Job(
        id=uuid4(),
        attempt=1,
        workspace_id=project.workspace_id,
        project_id=project.id,
        payload={"view_definition": profile},
    )
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = uuid4()
    storage = FakeObjectStorage()
    settings = clean_settings(
        feature_flags="cad.export=true,cad.ifc_export=true,cad.ifc_reference_view=true,"
        f"cad.facades_v2={v2},cad.ifc_facades={enabled}"
    )
    building = CadBuilding3dRead.model_validate(
        {"units": "mm", "floors": [_floor()], "groups": [_group()], "warnings": []}
    )
    approvals = {(JOB, 0, 1): APPROVED}
    monkeypatch.setattr(projects, "get_project", AsyncMock(return_value=project))
    monkeypatch.setattr(
        cad_building3d_assembly, "build_building3d", AsyncMock(return_value=building)
    )
    monkeypatch.setattr(export, "load_approvals", AsyncMock(return_value=approvals))
    monkeypatch.setattr(
        cad_project_context,
        "live_coordination_and_frames",
        AsyncMock(return_value=(None, {})),
    )
    monkeypatch.setattr(export, "datetime", Mock(now=Mock(return_value=NOW)))
    flags = AsyncMock(return_value={})
    monkeypatch.setattr(feature_flags, "_load_overrides", flags)
    resolved, items = _facades(monkeypatch)
    report = await export._export(session, job, storage, settings)
    data = storage.objects[model_ifc_key(project.id, job.id, job.attempt)]
    flags.assert_awaited_once_with(session, project.workspace_id)
    if not (enabled and v2 and profile == export.VIEW_REFERENCE_12):
        assert not session.method_calls
        resolved.assert_not_awaited()
        items.assert_not_awaited()
        expected = BytesIO()
        model_ifc.model_ifc(
            cad_model_ifc.plan_model(building, approvals).buildings,
            expected,
            project_id=project.id,
            project_name=project.name,
            moment=NOW,
            view_definition=profile,
        )
        assert data == expected.getvalue()
        return

    assert session.method_calls == [call.scalar(ANY)]
    resolved.assert_awaited_once_with(session, storage, project, None)
    items.assert_awaited_once_with(session, project)
    assert report.elements["cladding_zone"] == 1
    key = f"model-ifc/building/k1/facade/{REV}/1/el/finish"
    assert ifc_guid(uuid5(project.id, key)).encode() in data
    assert b"IFCCOVERING(" in data and b",32.0);" in data


@pytest.mark.parametrize(("enabled", "conflict"), [(False, False), (True, False), (True, True)])
async def test_vor_facades_workspace_flag(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, conflict: bool
) -> None:
    context = make_context()
    project = Project(id=uuid4(), workspace_id=context.tenant)
    settings = clean_settings(feature_flags="cad.export=true")
    storage = FakeObjectStorage()
    session = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = uuid4()
    override = FeatureFlagOverride(
        workspace_id=context.tenant,
        flag_key="cad.facades_v2",
        scope=OverrideScope.WORKSPACE,
        enabled=enabled,
    )
    session.execute.return_value = Mock()
    session.execute.return_value.scalars.return_value.all.return_value = [override]
    # Маршрут уже проверил cad.export. Второй SELECT флагов здесь не нужен.
    await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=context.tenant)
    )
    session.execute.assert_awaited_once()
    session.reset_mock()
    building_cache._serve(monkeypatch, [])
    monkeypatch.setattr(cad_partitions, "apartment_finishing", AsyncMock(return_value=None))
    monkeypatch.setattr(cad_finish_templates, "list_templates", AsyncMock(return_value=[]))
    monkeypatch.setattr(cad_roof_templates, "list_templates", AsyncMock(return_value=[]))
    monkeypatch.setattr(cad_waterproofing_templates, "read_templates", AsyncMock(return_value=[]))
    monkeypatch.setattr(vor_fill_underground, "load", AsyncMock(return_value=None))
    resolved, items = _facades(monkeypatch, conflict=conflict)

    built = await cad_vor_collect.build_project_objects(
        session, storage, settings, context, project
    )
    assert session.method_calls == ([call.scalar(ANY)] if enabled else [])
    if not enabled:
        resolved.assert_not_awaited()
        items.assert_not_awaited()
        assert built.objects == [] and built.warnings == []
        assert built.unavailable == vor_fill.unavailable_kinds(
            [], sheets_count=0, mop_zones_count=0
        )
        return

    resolved.assert_awaited_once_with(session, storage, project, None)
    items.assert_awaited_once_with(session, project)
    assert built.collected.facade_views_count == 1
    if conflict:
        assert not built.objects and "facade_binding_conflict" in built.warnings
        assert any(reason.kind == "facade" for reason in built.unavailable)
        return
    [obj] = built.objects
    assert obj.kind == "facade" and "Керамика" in obj.title
    assert obj.sources[0].revision_id == REV
    assert obj.quantities[0].value == 18
    assert all(reason.kind != "facade" for reason in built.unavailable)


async def test_vor_facades_need_read_access_to_project(monkeypatch: pytest.MonkeyPatch) -> None:
    context = make_context()
    project = Project(id=uuid4(), workspace_id=context.tenant)
    session = AsyncMock(spec=AsyncSession)
    settings = clean_settings(feature_flags="cad.export=true,cad.facades_v2=true")
    resolved, items = _facades(monkeypatch)
    for denied in (replace(context, permissions=frozenset()), make_context(workspace_id=uuid4())):
        collected = cad_vor_collect._Collected()
        await cad_vor_collect._collect_facades(
            session, FakeObjectStorage(), settings, denied, project, collected
        )
        assert collected.facades is None
    resolved.assert_not_awaited()
    items.assert_not_awaited()
    assert not session.method_calls
