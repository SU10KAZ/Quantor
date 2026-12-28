"""«Объёмы» на главной проекта (ADR-0067): свод по видам, хранение итога и устаревание."""

from __future__ import annotations

import asyncio
import copy
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.cad_worker import HANDLERS as CAD_HANDLERS
from app.contracts.cad_constructions import CadConstructionGroupRead, CadConstructionKind
from app.contracts.cad_vor import CadVorItemRead, CadVorLinkRead
from app.contracts.project_volumes import ProjectVolumesRead, VolumeKind
from app.contracts.vor_fill import VorObjectRead, VorQuantityRead
from app.core.config import Settings
from app.domain import GeometryStatus, JobStatus, JobType, Role
from app.errors import DomainError, ErrorCode
from app.models import CadDecision, CadZone, DocumentRevision, Job, Project, Sheet, SheetPassport
from app.models.cad_decision import DECISION_VIEW_APPROVAL
from app.services import jobs as jobs_service
from app.services import project_volumes, vor_fill
from app.services import projects as projects_service
from app.services.cad_sheet_state import SheetState
from app.worker import heartbeat, registry, runner
from app.worker import project_volumes as volumes_worker
from tests.conftest import DEV_USER_ID, DEV_WORKSPACE_ID, FakeObjectStorage, make_context
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_summary import child_job
from tests.test_cad_vor_api import XLSX, _upload, vor_settings, walls_tools  # noqa: F401
from tests.test_cad_vor_import import workbook_bytes
from tests.test_cad_zones import BROKEN_PDF, _room, _upload_calibrated, cad_settings

REVISION = uuid.uuid4()
SOURCE = vor_fill.SheetSource("План 1 · лист 1", uuid.uuid4(), 0, 1, revision_id=REVISION)
VOR_ROW = "Кладка стен заказчика из газобетона"


def _object(key: str, kind: str, incomplete: bool = False, **quantities: float) -> VorObjectRead:
    return VorObjectRead.model_validate(
        {
            "group_key": key,
            "kind": kind,
            "title": key,
            "quantities": [{"unit": unit, "value": value} for unit, value in quantities.items()],
            "incomplete": incomplete,
            "sources": [SOURCE.read()],
        }
    )


def test_groups_sum_only_equal_quantities_and_never_show_zero() -> None:
    read = project_volumes.build_volumes(
        computed_at=datetime.now(UTC),
        objects=[
            _object("monolith_wall|200|", "construction", m3=2.0, m2=10.0, m=5.0),
            _object("floor_slab|200|", "construction", m3=3.0, m2=15.0, m=0.0),
            _object("masonry|200|", "construction", m3=1.0, m2=5.0, m=2.5),
            _object("masonry|100|", "construction", incomplete=True),
            _object("finish|walls|0123456789", "finish", m2=40.0),
        ],
        sheets=[],
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
    )
    groups = {group.kind: group for group in read.groups}
    assert [group.kind for group in read.groups] == list(project_volumes.KIND_TITLES)

    def totals(kind: VolumeKind) -> dict[str, float]:
        return {q.unit: q.value for q in groups[kind].quantities}

    assert totals("concrete") == {"m3": 5.0}
    assert totals("masonry") == {"m3": 1.0, "m2": 5.0, "m": 2.5}
    assert groups["masonry"].incomplete and groups["masonry"].incomplete_reason
    assert totals("finish") == {} and groups["finish"].unavailable is None
    slab = next(o for o in groups["concrete"].objects if o.group_key == "floor_slab|200|")
    assert {q.unit for q in slab.quantities} == {"m3", "m2"}
    assert groups["door"].unavailable and groups["door"].quantities == []
    assert groups["roof"].unavailable == "участков кровли на листах нет"
    assert read.sheets_counted == 1


def _sheet(
    page: int, *totals: CadConstructionGroupRead, floors: int = 1, no_height: bool = False
) -> vor_fill.SheetObjects:
    source = vor_fill.SheetSource(
        f"План · лист {page + 1}", uuid.uuid4(), page, 1, None, floors, revision_id=REVISION
    )
    missing = (
        vor_fill.Missing(groups=(("masonry", 200.0, None),), height_count=1)
        if no_height
        else vor_fill.Missing()
    )
    return vor_fill.SheetObjects(source, totals, (), None, missing)


def _total(kind: CadConstructionKind, volume: float) -> CadConstructionGroupRead:
    return CadConstructionGroupRead(
        kind=kind,
        material=None,
        thickness_mm=200,
        count=1,
        length_m=volume,
        wall_area_m2=volume * 5,
        volume_m3=volume,
    )


def _values(quantities: list[VorQuantityRead]) -> dict[str, float]:
    return {q.unit: q.value for q in quantities}


def _computed(*sheets: vor_fill.SheetObjects) -> ProjectVolumesRead:
    return project_volumes.build_volumes(
        computed_at=datetime.now(UTC),
        objects=vor_fill.build_objects(sheets, ()),
        sheets=sheets,
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
        parts=project_volumes.contributions(sheets, (), ()),
    )


def test_split_divides_each_row_by_accepted_sheets_without_changing_the_total() -> None:
    volumes = _computed(
        _sheet(0, _total("masonry", 2.0), _total("floor_slab", 10.0), floors=3),
        _sheet(1, _total("masonry", 1.5)),
        _sheet(2, _total("masonry", 0.25)),
        _sheet(3, _total("masonry", 0.125)),
    )
    # Принят только `done`; отказ, другое состояние и лист прежней ревизии (его нет) - на проверке.
    states: dict[tuple[uuid.UUID, int], SheetState] = {
        (REVISION, 0): "done",
        (REVISION, 1): "review",
        (REVISION, 2): "failed",
    }
    read = project_volumes.with_split(volumes, states)
    groups = {group.kind: group for group in read.groups}
    (row,) = groups["masonry"].objects
    assert row.split is not None and groups["masonry"].split is not None
    # Типовой лист входит всеми своими этажами.
    assert _values(row.split.accepted)["m3"] == 6.0
    assert _values(row.split.review)["m3"] == 1.875
    assert [source.state for source in row.sources] == ["done", "review", "failed", None]
    for whole, split in (
        (row.quantities, row.split),
        (groups["masonry"].quantities, groups["masonry"].split),
    ):
        accepted, review = _values(split.accepted), _values(split.review)
        assert {unit: accepted[unit] + review[unit] for unit in accepted} == _values(whole)
    # Плита есть только на принятом листе: на проверке - пусто, а не 0; складывается один м³.
    concrete = groups["concrete"].split
    assert concrete is not None
    assert (_values(concrete.accepted), concrete.review) == ({"m3": 30.0}, [])
    assert not concrete.review_incomplete
    assert groups["door"].split is None and groups["door"].unavailable
    # Прежние поля от приёмки не зависят.
    assert [g.quantities for g in read.groups] == [g.quantities for g in volumes.groups]


def test_volumes_of_a_replaced_conversion_are_not_accepted() -> None:
    """Объёмы посчитаны, лист преобразовали заново и приняли: прежние числа никто не принимал."""
    volumes = _computed(_sheet(0, _total("masonry", 2.0)))
    page = (REVISION, 0)
    (source,) = next(g for g in volumes.groups if g.kind == "masonry").objects[0].sources
    assert source.job_id is not None

    def accepted(job_id: uuid.UUID) -> dict[str, float]:
        read = project_volumes.with_split(volumes, {page: "done"}, converts={page: job_id})
        split = next(g for g in read.groups if g.kind == "masonry").split
        assert split is not None
        return _values(split.accepted)

    assert accepted(source.job_id)["m3"] == 2.0
    assert accepted(uuid.uuid4()) == {}


def test_gap_of_a_replaced_conversion_is_not_in_the_accepted_part() -> None:
    """«Неполно» относится к той же части, что и числа листа: прежнее преобразование не принято."""
    volumes = _computed(_sheet(0, _total("masonry", 2.0)), _sheet(1, no_height=True))
    states: dict[tuple[uuid.UUID, int], SheetState] = {
        (REVISION, 0): "done",
        (REVISION, 1): "done",
    }

    def incomplete(converts: dict[tuple[uuid.UUID, int], uuid.UUID]) -> tuple[bool, bool]:
        read = project_volumes.with_split(volumes, states, converts=converts)
        split = next(g for g in read.groups if g.kind == "masonry").split
        assert split is not None
        return split.accepted_incomplete, split.review_incomplete

    assert incomplete({}) == (True, False)
    assert incomplete({(REVISION, 1): uuid.uuid4()}) == (False, True)


def test_split_says_which_part_is_incomplete() -> None:
    volumes = _computed(_sheet(0, _total("masonry", 2.0)), _sheet(1, no_height=True))
    group = next(
        g
        for g in project_volumes.with_split(volumes, {(REVISION, 0): "done"}).groups
        if g.kind == "masonry"
    )
    assert group.split is not None
    assert (group.split.accepted_incomplete, group.split.review_incomplete) == (False, True)
    # Величины нет, но это не ноль: лист назван вместе с причиной.
    assert group.split.review == []
    assert [(gap.page_index, gap.reasons) for gap in group.gaps] == [
        (1, ["у части конструкций нет высоты или толщины"])
    ]


def test_result_saved_without_sheet_shares_is_not_split() -> None:
    sheet = _sheet(0, _total("masonry", 2.0))
    old = project_volumes.build_volumes(
        computed_at=datetime.now(UTC),
        objects=vor_fill.build_objects([sheet], ()),
        sheets=[sheet],
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
    )
    read = project_volumes.with_split(old, {(REVISION, 0): "done"})
    group = next(g for g in read.groups if g.kind == "masonry")
    assert group.split is None and group.objects[0].split is None
    assert _values(group.quantities)["m3"] == 2.0


def test_position_sources_keep_revision_and_have_no_repeats() -> None:
    item = CadVorItemRead.model_validate(
        {
            "id": uuid.uuid4(),
            "document_id": uuid.uuid4(),
            "sheet": "Расчет",
            "row_no": 3,
            "code": None,
            "name": "Кладка",
            "unit": "м2",
            "quantity": 5.0,
            "section": None,
            "kind_hint": None,
            "thickness_hint_mm": None,
        }
    )
    objects = {key: _object(key, "construction", m2=1.0) for key in ("a", "b")}
    links = [
        CadVorLinkRead(id=uuid.uuid4(), group_key=key, item=item, created_at=datetime.now(UTC))
        for key in objects
    ]
    (row,) = vor_fill.compare(links, objects)
    assert [(s.revision_id, s.label) for s in row.sources] == [(REVISION, SOURCE.label)]


async def _run_volumes_job(
    session: AsyncSession, storage: FakeObjectStorage, settings: Settings
) -> Job:
    """Один цикл основного исполнителя: захват своего типа, затем обработчик из реестра."""
    job = await jobs_service.claim(
        session,
        worker_id="volumes-test",
        job_types=[JobType.PROJECT_VOLUMES.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None
    handler = registry.handler_for(job.job_type)
    assert handler is not None
    job = await handler(session, job, storage, settings)
    await session.commit()
    return job


async def _jobs_count(session: AsyncSession) -> int:
    query = select(func.count()).select_from(Job).where(Job.job_type == JobType.PROJECT_VOLUMES)
    return int((await session.execute(query)).scalar_one())


async def compute_volumes(
    api: AsyncClient,
    session: AsyncSession,
    storage: FakeObjectStorage,
    settings: Settings,
    project_id: str,
) -> str:
    """Расчёт по запросу и исполнителем; возвращает адрес «Объёмов» проекта."""
    url = f"/api/v1/projects/{project_id}/volumes"
    await session.commit()
    assert (await api.post(url)).status_code == 202
    await session.commit()
    job = await _run_volumes_job(session, storage, settings)
    assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
    return url


async def volumes_stale(api: AsyncClient, session: AsyncSession, url: str) -> tuple[bool, bool]:
    """«Устарело» от сервера и то, что видно по одним отметкам времени."""
    await session.commit()
    body = (await api.get(url)).json()
    project_id = uuid.UUID(url.split("/")[-2])
    moment = datetime.fromisoformat(body["computed_at"])
    return body["stale"], await project_volumes.changed_after(session, project_id, moment)


def test_volumes_job_belongs_to_main_worker_only() -> None:
    assert JobType.PROJECT_VOLUMES.value in registry.supported_types()
    assert JobType.PROJECT_VOLUMES not in CAD_HANDLERS
    assert JobType.PROJECT_VOLUMES not in project_volumes.VOLUME_JOB_TYPES


async def test_volumes_are_stored_and_become_stale(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, walls_id = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        url = f"/api/v1/projects/{project_id}/volumes"
        empty = (await api.get(url)).json()
        assert empty["computed_at"] is None and empty["groups"] == [] and empty["stale"] is False
        assert empty["job"] is None

        vor = workbook_bytes(
            {
                "Расчет": [
                    ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
                    [1, VOR_ROW, "м2", 7],
                ]
            }
        )
        assert (await _upload(api, project_id, data=vor)).status_code in (200, 201)

        await db_session.commit()
        queued = await api.post(url)
        assert queued.status_code == 202, queued.text
        first = queued.json()["job"]
        assert first["status"] == "queued" and first["error_message"] is None
        assert queued.json()["computed_at"] is None
        # Активное задание одно: второй запрос его возвращает.
        again = await api.post(url)
        assert again.status_code == 202 and again.json()["job"] == first
        assert await _jobs_count(db_session) == 1

        await db_session.commit()
        job = await _run_volumes_job(db_session, fake_storage, settings)
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
        assert str(job.id) == first["job_id"] and job.workspace_id == DEV_WORKSPACE_ID
        assert job.payload["sheets_counted"] == 1

        computed = await api.get(url)
        body = computed.json()
        assert body["job"] is None
        assert body["computed_at"] and body["stale"] is False and body["sheets_counted"] == 1
        masonry = next(g for g in body["groups"] if g["kind"] == "masonry")
        assert masonry["objects"] and masonry["quantities"]
        assert masonry["objects"][0]["sources"][0]["revision_id"] == revision_id
        assert VOR_ROW not in computed.text and "customer" not in computed.text
        assert (await api.get(url)).json() == body

        # ВОР Заказчика, загруженный документом проекта, на объёмы не влияет.
        await db_session.commit()
        book = await api.post(
            f"/api/v1/projects/{project_id}/uploads", files={"file": ("ВОР.xlsx", vor, XLSX)}
        )
        assert book.status_code == 201, book.text
        assert (await api.get(url)).json() == body

        # Решение человека после расчёта.
        await db_session.commit()
        base = f"/api/v1/projects/{project_id}/cad/{job_id}/views/0/1"
        put = await api.put(f"{base}/levels", json={"floor_height_mm": 3300})
        assert put.status_code == 200, put.text
        assert (await api.get(url)).json()["stale"] is True

        # После завершения ставится новое задание; прежний итог во время расчёта отдаётся.
        await db_session.commit()
        pending = (await api.post(url)).json()
        assert pending["job"]["job_id"] != first["job_id"]
        assert pending["computed_at"] == body["computed_at"] and pending["stale"] is True
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        assert (await api.get(url)).json()["stale"] is False

        # Успешно завершившееся задание CAD после расчёта.
        await db_session.commit()
        await db_session.execute(
            update(Job).where(Job.id == uuid.UUID(walls_id)).values(finished_at=func.now())
        )
        await db_session.commit()
        assert (await api.get(url)).json()["stale"] is True

        # Битый и чужой версии JSON - как «ещё не считали».
        project = await db_session.get(Project, uuid.UUID(project_id))
        assert project is not None
        key = project_volumes.storage_key(project)
        for data in (b"{", json.dumps({"version": 0, "volumes": body}).encode()):
            await fake_storage.put_bytes(key, data, content_type="application/json")
            assert (await api.get(url)).json()["computed_at"] is None

        # Сохранённый итог прежней формы (без `job`) читается; новый пишется такой же формы.
        old = {name: copy.deepcopy(value) for name, value in body.items() if name != "job"}
        for stored_source in (s for g in old["groups"] for o in g["objects"] for s in o["sources"]):
            # Полей этажа и листа в прежних итогах нет: этажи пусты, лист находится при чтении.
            assert stored_source.pop("floors") == [] and stored_source.pop("sheet_id")
        assert '"floors"' not in json.dumps(old) and '"floors"' in json.dumps(body)
        data = json.dumps({"version": 1, "volumes": old}).encode()
        await fake_storage.put_bytes(key, data, content_type="application/json")
        read = (await api.get(url)).json()
        assert read["groups"] == body["groups"] and read["job"] is None
        await db_session.commit()
        await api.post(url)
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        stored = b"".join([chunk async for chunk in fake_storage.iter_stream(key)])
        assert "job" not in json.loads(stored)["volumes"]

    async with build_api(make_context(workspace_id=uuid.uuid4()), settings=settings) as api:
        assert (await api.get(url)).status_code == 404
        assert (await api.post(url)).status_code == 404


async def test_removed_rows_make_volumes_stale(
    build_api: Callable[..., AsyncClient],
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Удаление отметки времени не оставляет: его видно по сохранённым счётчикам входов."""
    settings = cad_settings(tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        zones = f"/api/v1/projects/{project_id}/cad/zones"
        first, second = [
            (await api.post(zones, json=_room(revision_id))).json()["id"] for _ in range(2)
        ]
        url = await compute_volumes(api, db_session, fake_storage, settings, project_id)
        assert await volumes_stale(api, db_session, url) == (False, False)

        assert (await api.delete(f"/api/v1/cad/zones/{first}")).status_code == 204
        assert await volumes_stale(api, db_session, url) == (True, False)

        # Файл без счётчиков или со списком другой длины - только по отметкам времени.
        project = await db_session.get(Project, uuid.UUID(project_id))
        assert project is not None
        key = project_volumes.storage_key(project)
        stored = json.loads(b"".join([chunk async for chunk in fake_storage.iter_stream(key)]))
        counts = stored.pop("inputs")
        assert counts
        for extra in ({}, {"inputs": None}, {"inputs": counts[:-1]}, {"inputs": [*counts, 0]}):
            data = json.dumps(stored | extra).encode()
            await fake_storage.put_bytes(key, data, content_type="application/json")
            assert await volumes_stale(api, db_session, url) == (False, False), extra

        # Удаление во время расчёта, после счётчиков: итог сразу устаревший.
        build = volumes_worker.build_project_objects
        other = async_sessionmaker(db_engine, expire_on_commit=False)

        async def build_then_delete(*args: Any) -> object:
            built = await build(*args)
            async with other() as session:
                await session.execute(delete(CadZone).where(CadZone.id == uuid.UUID(second)))
                await session.commit()
            return built

        monkeypatch.setattr(volumes_worker, "build_project_objects", build_then_delete)
        await compute_volumes(api, db_session, fake_storage, settings, project_id)
        assert await volumes_stale(api, db_session, url) == (True, False)


async def test_accepting_a_sheet_moves_its_volumes_without_a_recount(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        parent = await db_session.get(Job, uuid.UUID(job_id))
        assert parent is not None
        # «План.pdf» - без раздела в названии: в сводке листов его нет, а в объёмы он входит.
        revision = await db_session.get(DocumentRevision, uuid.UUID(revision_id))
        assert revision is not None
        revision.geometry_status = GeometryStatus.READY
        zones = child_job(
            db_session,
            parent=parent,
            job_type=JobType.CAD_ZONES,
            page_index=0,
            status=JobStatus.SUCCEEDED,
        )
        zones.payload = {**zones.payload, "view": 1}
        await db_session.commit()
        url = f"/api/v1/projects/{project_id}/volumes"
        await api.post(url)
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)

        async def masonry() -> dict[str, Any]:
            body = (await api.get(url)).json()
            assert body["stale"] is False
            group: dict[str, Any] = next(g for g in body["groups"] if g["kind"] == "masonry")
            return group

        sheet_id = await db_session.scalar(
            select(Sheet.id).where(Sheet.revision_id == uuid.UUID(revision_id))
        )

        async def fill() -> dict[str, Any]:
            """Тот же объект в заполнении ВОР: разбивка и состояние - одни на оба ответа."""
            rows = (await api.get(f"/api/v1/projects/{project_id}/vor/fill")).json()["objects"]
            row: dict[str, Any] = next(o for o in rows if o["kind"] == "construction")
            stored = [o for g in (await api.get(url)).json()["groups"] for o in g["objects"]]
            twin = next(o for o in stored if o["group_key"] == row["group_key"])
            assert row["split"] == twin["split"]
            for one, other in zip(row["sources"], twin["sources"], strict=True):
                assert one.items() <= other.items()
                assert one["sheet_id"] == str(sheet_id)
            return row

        assert (await fill())["sources"][0]["state"] == "review"
        waiting = await masonry()
        assert waiting["split"]["accepted"] == []
        assert waiting["split"]["review"] == waiting["quantities"]
        assert waiting["objects"][0]["sources"][0]["state"] == "review"

        approval = CadDecision(
            workspace_id=DEV_WORKSPACE_ID,
            project_id=uuid.UUID(project_id),
            revision_id=uuid.UUID(revision_id),
            kind=DECISION_VIEW_APPROVAL,
            job_id=parent.id,
            attempt=parent.payload["cad_result"]["attempt"],
            page_index=0,
            view=1,
            artifact_sha256="a" * 64,
            decided_by=DEV_USER_ID,
        )
        db_session.add(approval)
        await db_session.commit()
        assert (await fill())["sources"][0]["state"] == "done"
        accepted = await masonry()
        assert accepted["split"]["accepted"] == waiting["quantities"] == accepted["quantities"]
        assert accepted["split"]["review"] == []

        # Решение отозвано - количество вернулось на проверку, тоже без пересчёта.
        approval.revoked_at = datetime.now(UTC)
        approval.revoked_by = DEV_USER_ID
        await db_session.commit()
        assert (await masonry())["split"] == waiting["split"]


async def test_typical_sheet_is_split_by_its_passport_floors_in_both_answers(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    walls_tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        fill_url = f"/api/v1/projects/{project_id}/vor/fill"
        single = {o["group_key"]: o for o in (await api.get(fill_url)).json()["objects"]}
        await db_session.commit()
        passport = await db_session.scalar(
            select(SheetPassport).where(SheetPassport.revision_id == uuid.UUID(revision_id))
        )
        if passport is None:
            passport = SheetPassport(
                project_id=uuid.UUID(project_id),
                revision_id=uuid.UUID(revision_id),
                page_index=0,
                file_name="План.pdf",
            )
            db_session.add(passport)
        passport.level_from_ordinal, passport.level_to_ordinal = 2, 4
        await db_session.commit()
        url = f"/api/v1/projects/{project_id}/volumes"
        await api.post(url)
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)

        groups = (await api.get(url)).json()["groups"]
        stored = {o["group_key"]: o for g in groups for o in g["objects"]}
        filled = {o["group_key"]: o for o in (await api.get(fill_url)).json()["objects"]}
        assert set(filled) == set(stored) == set(single)
        for key, row in stored.items():
            (source,) = row["sources"]
            assert filled[key]["sources"][0]["floors"] == source["floors"]
            assert [(f["floor"], f["label"]) for f in source["floors"]] == [
                (2, "2 этаж"),
                (3, "3 этаж"),
                (4, "4 этаж"),
            ]
            for whole in source["quantities"]:
                shares = [
                    q["value"]
                    for floor in source["floors"]
                    for q in floor["quantities"]
                    if q["unit"] == whole["unit"]
                ]
                assert len(shares) == 3 and round(sum(shares), 4) == whole["value"]
                one = next(q for q in single[key]["quantities"] if q["unit"] == whole["unit"])
                assert whole["value"] == pytest.approx(one["value"] * 3, abs=2e-4)


async def test_failed_volumes_job_keeps_previous_result(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    settings = vor_settings()
    async with build_api(make_context(), settings=settings) as api:
        created = await api.post("/api/v1/projects", json={"name": "Объёмы"})
        url = f"/api/v1/projects/{created.json()['id']}/volumes"
        await db_session.commit()
        assert (await api.post(url)).status_code == 202
        await db_session.commit()
        await _run_volumes_job(db_session, fake_storage, settings)
        previous = (await api.get(url)).json()
        assert previous["computed_at"] and previous["job"] is None

        errors: list[tuple[Exception, str, str]] = [
            (
                DomainError(ErrorCode.STORAGE_UNAVAILABLE),
                "STORAGE_UNAVAILABLE",
                "Хранилище файлов недоступно",
            ),
            # Текст неожиданного сбоя наружу не уходит.
            (
                RuntimeError("внутренняя подробность"),
                "PROJECT_VOLUMES_FAILED",
                "Посчитать объёмы проекта не удалось",
            ),
        ]
        for error, code, message in errors:

            async def broken(*_args: object, raised: Exception = error) -> NoReturn:
                raise raised

            monkeypatch.setattr(volumes_worker, "build_project_objects", broken)
            await db_session.commit()
            assert (await api.post(url)).status_code == 202
            await db_session.commit()
            job = await _run_volumes_job(db_session, fake_storage, settings)
            assert job.status is JobStatus.FAILED
            assert (job.error_code, job.error_message) == (code, message)
            body = (await api.get(url)).json()
            assert body["job"] == {
                "job_id": str(job.id),
                "status": "failed",
                "error_message": message,
            }
            assert body["computed_at"] == previous["computed_at"]
            assert body["groups"] == previous["groups"]

        # Отмена показывается так же, отказ старше сохранённого итога - уже нет.
        await db_session.commit()
        queued = (await api.post(url)).json()["job"]
        cancelled = await db_session.get(Job, uuid.UUID(queued["job_id"]))
        assert cancelled is not None
        await jobs_service.cancel(db_session, job=cancelled)
        await db_session.commit()
        assert (await api.get(url)).json()["job"]["status"] == "cancelled"
        before = datetime.fromisoformat(previous["computed_at"]) - timedelta(hours=1)
        await db_session.execute(
            update(Job).where(Job.job_type == JobType.PROJECT_VOLUMES).values(created_at=before)
        )
        await db_session.commit()
        assert (await api.get(url)).json()["job"] is None


async def test_volumes_job_without_project_fails_clearly(
    db_session: AsyncSession, fake_storage: FakeObjectStorage
) -> None:
    await jobs_service.enqueue(
        db_session, job_type=JobType.PROJECT_VOLUMES, workspace_id=DEV_WORKSPACE_ID
    )
    await db_session.commit()
    job = await _run_volumes_job(db_session, fake_storage, vor_settings())
    assert job.status is JobStatus.FAILED
    assert job.error_message == "Проект удалён или не найден"


async def test_main_worker_runs_volumes_job(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Настоящий цикл `worker/runner.py`: захват, обработчик своей сессией, сохранённый итог."""
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(runner, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(heartbeat, "get_worker_session_factory", lambda: factory)
    monkeypatch.setattr(runner, "get_object_storage", lambda: fake_storage)
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Объёмы исполнителя"
    )
    job = await project_volumes.schedule(db_session, project=project)
    await db_session.commit()

    assert await runner.Worker(vor_settings())._claim_and_run() is True

    await db_session.refresh(job)
    assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
    volumes = await project_volumes.load(fake_storage, project)
    assert volumes is not None and volumes.computed_at is not None


async def test_concurrent_requests_schedule_one_job(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    """Второй запрос ждёт блокировку проекта и получает задание первого, а не ставит своё."""
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Гонка"
    )
    await db_session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    async with factory() as first, factory() as second:
        job = await project_volumes.schedule(first, project=project)
        waiting = asyncio.create_task(project_volumes.schedule(second, project=project))
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await first.commit()
        assert (await waiting).id == job.id
        await second.commit()
    assert await _jobs_count(db_session) == 1


async def test_viewer_may_schedule_volumes(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    """Права прежние: расчёт ставит и читатель - как раньше считал."""
    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Читатель"
    )
    await db_session.commit()
    url = f"/api/v1/projects/{project.id}/volumes"
    async with build_api(make_context(role=Role.VIEWER), settings=vor_settings()) as api:
        response = await api.post(url)
        assert response.status_code == 202, response.text
        assert response.json()["job"]["status"] == "queued"
        assert (await api.get(url)).status_code == 200
    async with build_api() as api:
        assert (await api.post(url)).status_code == 401


async def test_job_state_is_read_by_viewer_without_storage(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Читатель без права на задания видит весь ход расчёта; сохранённый итог не читается."""

    def forbidden(*_args: object, **_kwargs: object) -> NoReturn:
        raise AssertionError("состояние задания читать хранилище не должно")

    project = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Ход расчёта"
    )
    await db_session.commit()
    url = f"/api/v1/projects/{project.id}/volumes/job"
    viewer = make_context(role=Role.VIEWER)
    async with build_api(viewer, settings=vor_settings()) as api:

        async def state() -> dict[str, str | None] | None:
            with monkeypatch.context() as patch:
                patch.setattr(fake_storage, "iter_stream", forbidden)
                response = await api.get(url)
            assert response.status_code == 200, response.text
            body: dict[str, str | None] | None = response.json()
            return body

        assert await state() is None
        job = await project_volumes.schedule(db_session, project=project)
        await db_session.commit()
        expected = {"job_id": str(job.id), "status": "queued", "error_message": None}
        assert await state() == expected
        await jobs_service.start(db_session, job=job)
        await db_session.commit()
        assert await state() == {**expected, "status": "running"}
        await jobs_service.succeed(db_session, job=job)
        await db_session.commit()
        assert await state() == {**expected, "status": "succeeded"}

        failed = await project_volumes.schedule(db_session, project=project)
        await jobs_service.fail(
            db_session, job=failed, error_code="PROJECT_VOLUMES_FAILED", error_message="сбой"
        )
        await db_session.commit()
        assert await state() == {
            "job_id": str(failed.id),
            "status": "failed",
            "error_message": "сбой",
        }

    async with build_api(make_context(workspace_id=uuid.uuid4()), settings=vor_settings()) as api:
        assert (await api.get(url)).status_code == 404
    async with build_api() as api:
        assert (await api.get(url)).status_code == 401


async def test_volume_routes_are_closed_without_flag(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    url = f"/api/v1/projects/{uuid.uuid4()}/volumes"
    async with build_api(make_context(), settings=vor_settings(flag=False)) as api:
        for method, path in (("get", url), ("post", url), ("get", f"{url}/job")):
            response = await api.request(method, path)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
