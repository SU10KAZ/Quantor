"""Сборка ВОР на синтетических планах без PostgreSQL и внешнего хранилища."""

from __future__ import annotations

import json
import weakref
from dataclasses import replace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_constructions as api
from app.api.v1 import cad_vor_collect as collect
from app.auth.context import TenantScope
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.domain import JobStatus
from app.models import Job, Project
from app.services import (
    cad,
    cad_building3d,
    cad_building3d_assembly,
    cad_building3d_typical,
    cad_construction_store,
    cad_facade_windows,
    cad_partitions,
    cad_walls,
    vor_fill,
    vor_fill_underground,
)
from app.services.cad_constructions import PartitionHeight, ProjectSlab
from app.services.cad_walls_cache import WallsCache
from app.services.consistency.doc_questions import DocQuestionCode
from app.storage.base import ObjectStorage
from tests import test_cad_building3d_cache as building
from tests import test_cad_building3d_overviews as plans
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_facade_windows import FACADE_OK, SOUTH_WINDOW, VERTICAL, view
from tests.test_cad_floor3d import NO_LEVELS, raw_document, raw_extras


@pytest.mark.parametrize("accepted", [False, True])
async def test_shared_totals_match_single_sheets(
    monkeypatch: pytest.MonkeyPatch, accepted: bool
) -> None:
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    storage = FakeObjectStorage()
    workspace, project, revision = uuid4(), uuid4(), uuid4()
    parent = Job(id=uuid4(), workspace_id=workspace, project_id=project)
    slab = ProjectSlab(235, "Разрез")
    levels = {
        (revision, 0, 1): NO_LEVELS,
        (revision, 1, 1): NO_LEVELS.model_copy(
            update={"window_sill_mm": 800, "window_head_mm": 2100}
        ),
        (revision, 2, 1): NO_LEVELS.model_copy(update={"slab_thickness_mm": 190}),
    }
    shared = api.ProjectTotalsCache(workspace, project, slab, levels)
    quantities = api.ProjectTotalsCache(workspace, project, slab, levels, quantities_only=True)
    load_slab = AsyncMock(return_value=slab)
    load_views = AsyncMock(
        return_value=cad_facade_windows.LoadedViews([view([FACADE_OK], accepted=accepted)])
    )
    load_levels = AsyncMock(side_effect=list(levels.values()))
    answer = PartitionHeight(188, "manual", uuid4())

    async def answers(
        _session: AsyncSession, *, project_id: UUID, code: DocQuestionCode
    ) -> tuple[cad_partitions.ScopedHeight, ...]:
        assert project_id == project
        if code == DocQuestionCode.APARTMENT_PARTITION_HEIGHT:
            return (cad_partitions.ScopedHeight("1", "А", answer),)
        return ()

    heights = AsyncMock(side_effect=answers)
    finishes = AsyncMock(return_value=None)
    monkeypatch.setattr(cad_construction_store, "load_project_slab", load_slab)
    monkeypatch.setattr(cad_construction_store, "load_levels", load_levels)
    monkeypatch.setattr(cad_partitions, "height_answers", heights)
    monkeypatch.setattr(cad_partitions, "apartment_finishing", finishes)
    monkeypatch.setattr(cad_facade_windows, "load_views", load_views)
    monkeypatch.setattr(
        api, "_facade_axes", AsyncMock(return_value=cad_facade_windows.SheetAxes(VERTICAL))
    )
    for page, section in enumerate(("А", "Б", "А")):
        sheet = api._Sheet(parent, revision, page, 1, project)
        raw = raw_document(title={"corps": "1", "section": section})
        raw["openings"].append(SOUTH_WINDOW[0].model_dump())
        extras = WallsFloorExtras.model_validate(raw_extras())
        extras.openings.append(SOUTH_WINDOW[1])
        walls = api._Walls(
            parent, "sha", WallsDocument.model_validate(raw), raw, parent, extras, Mock(), Mock()
        )
        excluded = frozenset({"bbbbbbbbbbbb"})
        expected = await api._totals(
            session, storage, sheet, walls, excluded=excluded, slab_left={"slab": 0.5}
        )
        actual = await api._totals(
            session,
            storage,
            sheet,
            walls,
            excluded=excluded,
            slab_left={"slab": 0.5},
            shared=shared,
        )
        assert actual == expected
        assert (actual[0].heights.apartment_partition_height is not None) == (section == "А")
        # ВОР не передаёт предупреждения 3D, но ручной ввод и принятые окна должны сохраниться.
        result, _ = await api._totals(
            session,
            storage,
            sheet,
            walls,
            excluded=excluded,
            slab_left={"slab": 0.5},
            shared=quantities,
            page_zones=[],
        )
        source = vor_fill.SheetSource("План", parent.id, page, 1, revision_id=revision)
        assert vor_fill.SheetObjects.from_result(
            source, result
        ) == vor_fill.SheetObjects.from_result(source, expected[0])
    # Три одиночных расчёта плюс два общих обхода. Пустые ответы тоже запоминаются.
    assert load_levels.await_count == load_slab.await_count == 3
    assert load_views.await_count == 3 + 2
    assert heights.await_count == (3 + 2) * 2
    assert finishes.await_count == 3 + 2 * 2


async def test_collect_reuses_building_inputs_and_releases_walls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = replace(make_context(), permissions=frozenset())
    project = Project(id=uuid4(), workspace_id=context.tenant)
    session = AsyncMock(spec=AsyncSession)
    session.scalars.return_value = []
    storage = FakeObjectStorage()
    parent = Job(id=uuid4(), workspace_id=context.tenant, project_id=project.id, payload={})
    revision = uuid4()
    refs = []
    jobs = []
    for page, (title, walls, slab) in enumerate(
        [
            (plans.OVERVIEW_TITLE, plans.LEFT | plans.RIGHT, plans.WHOLE_SLAB),
            (plans.LEFT_TITLE, plans.LEFT, plans.LEFT_SLAB),
        ]
    ):
        job_id = uuid4()
        name = f"{cad.view_folder(page, 1)}/walls.json"
        key = cad.artifact_storage_key(revision, job_id, 1, name)
        raw = plans.raw_plan(walls, [slab])
        raw["slab"]["area_mm2"] = raw["slab"]["parts"][0]["area_mm2"] = (
            432_000_000 if page == 0 else 216_000_000
        )
        raw["openings"].append(SOUTH_WINDOW[0].model_dump())
        data = json.dumps(raw).encode()
        await storage.put_bytes(key, data, content_type="application/json")
        artifact = {"name": name, "key": key, "sha256": "a" * 64, "size": len(data)}
        jobs.append(
            Job(
                id=job_id,
                status=JobStatus.SUCCEEDED,
                payload={
                    "view_dxf_sha256": "dxf",
                    "cad_result": {"attempt": 1, "artifacts": [artifact]},
                },
            )
        )
        refs.append(
            plans.ref(
                title,
                page,
                job_id=parent.id,
                revision_id=revision,
                page_index=page,
                view=1,
                walls_key=key,
                plan_parts=False,
                passport_floor_from=2,
            )
        )
    building._serve(monkeypatch, refs)
    load_slab = AsyncMock(return_value=None)
    monkeypatch.setattr(cad_construction_store, "load_project_slab", load_slab)

    async def sheets(
        session: AsyncSession, *, workspace_id: UUID, project_id: UUID
    ) -> tuple[list[cad_building3d.SheetRef], list[object], ProjectSlab | None]:
        return (
            list(refs),
            [],
            await cad_construction_store.load_project_slab(session, project_id=project_id),
        )

    monkeypatch.setattr(cad_building3d, "collect_sheets", sheets)
    monkeypatch.setattr(cad_building3d, "_read_frame", AsyncMock(return_value=(plans.FRAME, True)))
    # Масок КР нет: типовые листы остаются как в документации.
    monkeypatch.setattr(cad_building3d_typical, "mask_pages", AsyncMock(return_value=()))
    # Эталон от штатной сборки по ADR-0065: на общем плане остаётся правая половина.
    expected = await cad_building3d_assembly.build_building3d(
        session, storage, workspace_id=context.tenant, project_id=project.id
    )
    [reduced] = expected.reduced_sheets
    assert reduced.slab_left == {"slab": 0.5}
    load_slab.reset_mock()
    monkeypatch.setattr(vor_fill_underground, "load", AsyncMock(return_value=None))
    monkeypatch.setattr(cad_walls, "view_has_dxf", Mock(return_value={"sha256": "dxf"}))
    monkeypatch.setattr(cad_walls, "walls_jobs_of_view", AsyncMock(side_effect=[[j] for j in jobs]))
    views = AsyncMock(
        return_value=cad_facade_windows.LoadedViews([view([FACADE_OK], accepted=False)])
    )
    monkeypatch.setattr(cad_facade_windows, "load_views", views)
    axes = AsyncMock()
    monkeypatch.setattr(api, "_facade_axes", axes)
    cache = WallsCache()
    monkeypatch.setattr(api, "walls_cache", cache)
    documents: list[weakref.ReferenceType[WallsDocument]] = []

    async def sheet(
        _session: AsyncSession,
        _context: TenantScope,
        project_id: UUID,
        job_id: UUID,
        page_index: int,
        view: int,
    ) -> api._Sheet:
        assert job_id == parent.id
        assert all(doc() is None for doc in documents)
        return api._Sheet(parent, revision, page_index, view, project_id)

    async def load(
        session: AsyncSession, storage: ObjectStorage, sheet: api._Sheet, *, cache_result: bool
    ) -> api._Walls:
        result = await api._load_walls(session, storage, sheet, cache_result=cache_result)
        documents.append(weakref.ref(result.document))
        return result

    monkeypatch.setattr(collect, "_sheet", sheet)
    monkeypatch.setattr(collect, "_load_walls", load)
    actual = await collect.collect(session, storage, clean_settings(), context, project)
    assert not actual.skipped
    assert len(actual.sheets) == 2
    assert reduced.message in actual.overview_warnings
    assert collect.SLAB_NOTE in (actual.sheets[0].source.note or "")
    assert [
        group.area_m2
        for sheet in actual.sheets
        for group in sheet.totals
        if group.kind == "floor_slab"
    ] == [216.0, 216.0]
    load_slab.assert_awaited_once_with(session, project_id=project.id)
    views.assert_awaited_once_with(session, workspace_id=context.tenant, project_id=project.id)
    axes.assert_not_awaited()
    assert len(cache) == 0
    assert len(documents) == 2 and all(doc() is None for doc in documents)
