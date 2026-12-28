"""Отчёт «монолит: АР и КР»: маршрут, чтение масок КР и то, что итогов он не меняет."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_building3d import CadBuilding3dRead
from app.core.config import Settings
from app.domain import JobStatus, JobType, Role
from app.main import create_app
from app.models import CadMonolithSheet, DocumentRevision, Job, SheetPassport, Workspace
from app.models.document import Document
from app.services import cad as cad_service
from app.services import cad_model_ifc, monolith_source, tender_base
from app.services import jobs as jobs_service
from app.services.monolith_source_load import sheet_date
from app.worker import registry
from tests.conftest import DEV_WORKSPACE_ID, FakeObjectStorage, clean_settings, make_context
from tests.monolith_source_fixtures import CORE, WALLS, X_AXES, Y_AXES, kr_page, ring, shifted
from tests.test_cad_constructions_api import PARAMS, STUB, _ready_sheet, walls_settings
from tests.test_cad_volumes import _run_volumes_job

LEVEL = 47600
# Кадр вида у заглушки конвертации: 35,2778 мм в пункте, начало (10, 20).
MM_PER_PT, ORIGIN = 35.2778, (10.0, 20.0)


def _wall(index: int, box: tuple[float, float, float, float]) -> dict[str, Any]:
    x0, y0, x1, y1 = box
    return {
        "id": f"mono{index:08d}",
        "kind": "monolith_wall",
        "source_layers": ["МОНОЛИТ"],
        "polygon": {"shell": [list(p) for p in ring(box)], "holes": []},
        "area_plan_mm2": (x1 - x0) * (y1 - y0),
        "thickness_measured_mm": 200.0,
        "thickness_nominal_mm": 200.0,
        "thickness_status": "matched",
        "length_axis_mm": max(x1 - x0, y1 - y0),
        "centroid": [(x0 + x1) / 2, (y0 + y1) / 2],
        "bbox": [x0, y0, x1, y1],
    }


def _axis(name: str, orient: str, pos: float) -> dict[str, Any]:
    return {
        "label": name,
        "orient": orient,
        "pos_pt": pos,
        "bubbles_pt": [[pos, 0.0]],
        "confirmed": True,
    }


@pytest.fixture
def walls_tools(tmp_path: Path) -> Path:
    """Генератор-заглушка: план с монолитом и подтверждёнными осями."""
    root = tmp_path / "tools" / "cad_walls"
    (root / "params").mkdir(parents=True)
    (root / "cad_walls").mkdir()
    (root / "params" / "v1.json").write_text(json.dumps(PARAMS), encoding="utf-8")
    axes = [
        *(_axis(n, "vertical", ORIGIN[0] + x / MM_PER_PT) for n, x in X_AXES.items()),
        *(_axis(n, "horizontal", ORIGIN[1] - y / MM_PER_PT) for n, y in Y_AXES.items()),
    ]
    plan = {
        "constructions": [_wall(i, box) for i, box in enumerate(WALLS + CORE)],
        "axes": {"status": "found", "message": None, "items": axes},
    }
    (root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    marker = "out = pathlib.Path(args.out)\n"
    assert marker in STUB
    patch = (
        'plan = json.loads((here / "plan.json").read_text())\n'
        'doc["constructions"] += plan["constructions"]\n'
        'doc["axes"] = plan["axes"]\n'
        'doc["heights"].update(plan.get("heights", {}))\n'
    )
    (root / "run_walls.py").write_text(STUB.replace(marker, patch + marker), encoding="utf-8")
    return root


async def _publish(
    session: AsyncSession,
    storage: FakeObjectStorage,
    project_id: str,
    *pages: dict[str, Any],
    status: str = "approved",
    include: bool | None = None,
    display_name: str = "Раздел 4 КР2.pdf",
    captions: dict[int, dict[str, Any]] | None = None,
) -> uuid.UUID:
    """Том КР с опубликованным авторазбором; `captions` - паспорта листов."""
    project = uuid.UUID(project_id)
    document = Document(
        project_id=project,
        display_name=display_name,
        document_kind="pdf",
        include_in_calc_override=include,
    )
    session.add(document)
    await session.flush()
    revision = DocumentRevision(
        document_id=document.id,
        source_filename="Раздел 4 КР2.pdf",
        source_mime="application/pdf",
        source_size=10,
        source_sha256="c" * 64,
        storage_key=f"revisions/{document.id}/source.pdf",
    )
    session.add(revision)
    await session.flush()
    raw = json.dumps({"generator_version": "test", "pages": list(pages)}).encode()
    sha = hashlib.sha256(raw).hexdigest()
    numbers = [page["page"] for page in pages]
    job = Job(
        job_type=JobType.CAD_MONOLITH,
        workspace_id=DEV_WORKSPACE_ID,
        project_id=project,
        status=JobStatus.QUEUED,
        payload={"revision_id": str(revision.id), "stage_mode": "auto_masks"},
    )
    session.add(job)
    await session.flush()
    name = "monolith_pages.json"
    key = cad_service.artifact_storage_key(revision.id, job.id, 1, name)
    await storage.put_bytes(key, raw, content_type="application/json")
    result = {
        "attempt": 1,
        "monolith_pages_sha256": sha,
        "processed_pages": numbers,
        "region_axis_pages": numbers,
        "input_sha256": "c" * 64,
        "artifacts": [{"name": name, "sha256": sha, "size": len(raw), "key": key}],
    }
    await session.execute(
        update(Job)
        .where(Job.id == job.id)
        .values(
            status=JobStatus.SUCCEEDED,
            attempt=1,
            finished_at=datetime.now(UTC),
            payload={**job.payload, "cad_result": result},
        )
    )
    session.add_all(
        CadMonolithSheet(
            workspace_id=DEV_WORKSPACE_ID,
            project_id=project,
            revision_id=revision.id,
            page_index=number,
            sheet_kind="combined",
            extraction_mode="vector_hatch",
            mask_status=status,
            polygons_storage_key=key,
            counts={"wall": 1},
        )
        for number in numbers
    )
    session.add_all(
        SheetPassport(
            project_id=project,
            revision_id=revision.id,
            page_index=number - 1,
            file_name="Раздел 4 КР2.pdf",
            evidence={},
            versions={},
            **fields,
        )
        for number, fields in (captions or {}).items()
    )
    revision_id = revision.id
    await session.commit()
    session.expire_all()
    return revision_id


def _url(project_id: str, tail: str = "building3d/monolith-source") -> str:
    return f"/api/v1/projects/{project_id}/cad/{tail}"


async def run_report_job(
    session: AsyncSession, storage: FakeObjectStorage, settings: Settings
) -> Job:
    """Один цикл основного исполнителя: захват своего типа, затем обработчик из реестра."""
    job = await jobs_service.claim(
        session,
        worker_id="monolith-test",
        job_types=[JobType.CAD_MONOLITH_SOURCE.value],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None
    handler = registry.handler_for(job.job_type)
    assert handler is not None
    return await handler(session, job, storage, settings)


async def job_status(session: AsyncSession, job_id: uuid.UUID) -> tuple[JobStatus, str | None]:
    """Состояние из базы: у объекта задания статус поменялся бы и без записи."""
    await session.commit()
    row = (await session.execute(select(Job.status, Job.error_code).where(Job.id == job_id))).one()
    await session.commit()
    return row.status, row.error_code


async def compute_report(
    api: AsyncClient,
    session: AsyncSession,
    storage: FakeObjectStorage,
    settings: Settings,
    project_id: str,
) -> dict[str, Any]:
    """Отчёт как у человека: поставить, исполнить, прочитать сохранённое."""
    await session.commit()
    queued = await api.post(_url(project_id))
    assert queued.status_code == 202, queued.text
    job = await run_report_job(session, storage, settings)
    assert await job_status(session, job.id) == (JobStatus.SUCCEEDED, None)
    response = await api.get(_url(project_id))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["computed_at"] and body["stale"] is False and body["job"] is None
    return body


def test_route_is_in_openapi_and_the_building_contract_is_the_same() -> None:
    schema = create_app(clean_settings()).openapi()
    path = "/api/v1/projects/{project_id}/cad/building3d/monolith-source"
    assert set(schema["paths"][path]) == {"get", "post"}
    assert set(schema["paths"][f"{path}/job"]) == {"get"}
    assert not [name for name in CadBuilding3dRead.model_fields if "monolith" in name]


def test_nobody_but_the_report_reads_the_source() -> None:
    """Решение «чей монолит» пока только показывается: объёмы, ВОР, 3D, IFC и база его не знают.

    Имя контракта (`cad_monolith_source`) содержит имя модуля, поэтому видно и того, кто его ввёз.
    """
    root = Path(__file__).parents[1] / "app"
    readers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if "monolith_source" in path.read_text(encoding="utf-8")
    }
    assert readers == {
        "api/v1/cad_building3d.py",
        "contracts/cad_monolith_source.py",
        # Имя типа задания и его обработчик в основном исполнителе.
        "domain.py",
        "worker/monolith_report.py",
        "services/monolith_report.py",
        "services/monolith_source.py",
        "services/monolith_source_load.py",
    }


@pytest.mark.parametrize(
    ("text", "dated"),
    [
        ("Стадия П 11.2026 Лист 5", (2026, 11)),
        ("Разраб. 22.05.26 Пров. 17.07.26 ГИП 22.05.2026", (2026, 7)),
        ("СП 70.13330.2012, отм. +12.300, 3.13.13, масштаб 1:200", None),
        ("99.99.26 13.2026", None),
        ("", None),
    ],
)
def test_sheet_date_is_the_latest_date_of_the_stamp(
    text: str, dated: tuple[int, int] | None
) -> None:
    assert sheet_date(text) == dated


async def test_route_is_closed_without_the_flag(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path, flag=False)
    url = _url(str(uuid.uuid4()))
    async with build_api(make_context(), settings=settings) as api:
        for method, path in (("get", url), ("post", url), ("get", f"{url}/job")):
            response = await api.request(method, path)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_report_of_a_project_and_its_borders(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        assert (await api.get(_url(str(uuid.uuid4())))).status_code == 404
        project_id, revision_id, _job, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        empty = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert empty["floors"] == [] and "сравнивать не с чем" in empty["notes"][-1]
        await _publish(
            db_session,
            fake_storage,
            project_id,
            kr_page(3, levels=(LEVEL,)),
            kr_page(4, levels=(90000,)),
            status="ready",
        )
        await compute_report(api, db_session, fake_storage, settings, project_id)
    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=settings) as reader:
        response = await reader.get(_url(project_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["matched"], body["diverged"], body["unknown"]) == (1, 0, 0)
    (floor,) = body["floors"]
    assert (floor["outcome"], floor["source"], floor["revision_id"]) == (
        "matched",
        "ar",
        revision_id,
    )
    assert (floor["level_mm"], floor["page"]) == (LEVEL, 1)
    # Колонна заглушки 5 × 0,2 м лежит на наружной стене: сечение считается один раз.
    assert floor["ar_verticals_m2"] == pytest.approx(19.16, abs=0.02)
    assert [(s["page"], s["state"], s["accepted"]) for s in body["sheets"]] == [
        (3, "used", False),
        (4, "unplaced", False),
    ]
    assert any("толщина стен не сверялась" in note for note in body["notes"])
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as foreign:
        assert (await foreign.get(_url(project_id))).status_code == 404


async def test_document_out_of_calculation_does_not_take_part(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        page = kr_page(3, levels=(LEVEL,))
        await _publish(db_session, fake_storage, project_id, page, include=False)
        body = await compute_report(api, db_session, fake_storage, settings, project_id)
    assert body["sheets"] == []
    assert "Раздел 4 КР2.pdf: документ убран из расчёта" in body["notes"]


async def test_document_of_an_unknown_section_does_not_take_part(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    """Расчёт такой документ не берёт, пока его не включит человек: сверка - тем же правилом."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        page = kr_page(3, levels=(LEVEL,))
        revision = await _publish(
            db_session, fake_storage, project_id, page, display_name="Чертежи.pdf"
        )
        body = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert body["sheets"] == []
        assert any("раздел документа не определён" in note for note in body["notes"])
        await db_session.execute(
            update(Document)
            .where(Document.revisions.any(DocumentRevision.id == revision))
            .values(include_in_calc_override=True)
        )
        await db_session.commit()
        body = await compute_report(api, db_session, fake_storage, settings, project_id)
    assert (len(body["sheets"]), body["matched"]) == (1, 1)


@pytest.mark.parametrize(
    ("fields", "outcome"),
    [
        ({"title": "План на отм. +47.600", "level_from_ordinal": 15}, "unknown"),
        ({"title": "План 15 этажа", "status": "rejected"}, "unknown"),
        ({"title": "План 3 этажа", "level_from_ordinal": 3}, "matched"),
    ],
)
async def test_passport_tells_the_floor_of_an_unread_sheet(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    fields: dict[str, Any],
    outcome: str,
) -> None:
    """Лист без масштаба: движок этажа не назвал, а паспорт со штампа - назвал."""
    settings = walls_settings(walls_tools, tmp_path)
    plan = json.loads((walls_tools / "plan.json").read_text(encoding="utf-8"))
    plan["heights"] = {"title": {"kind": "floor", "floors": ["15"], "marks_mm": [LEVEL]}}
    (walls_tools / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    lost = kr_page(4, floors=(), title=None)
    lost["scale"]["confirmed"] = False
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(
            db_session,
            fake_storage,
            project_id,
            kr_page(3, levels=(LEVEL,), floors=()),
            lost,
            captions={4: {"status": "candidate"} | fields},
        )
        body = await compute_report(api, db_session, fake_storage, settings, project_id)
    (floor,) = body["floors"]
    assert floor["label"] == "15 эт."
    assert floor["outcome"] == outcome, floor["reason"]
    if outcome == "unknown":
        assert "Раздел 4 КР2.pdf, стр. 4" in floor["reason"]


async def test_connection_is_free_while_the_report_is_calculated(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    used: list[int] = []
    open_now: set[int] = set()
    real = monolith_source.resolve
    await db_session.commit()
    pool = db_session.get_bind().pool
    event.listen(pool, "checkout", lambda _raw, record, _proxy: open_now.add(id(record)))
    event.listen(pool, "checkin", lambda _raw, record: open_now.discard(id(record)))

    def counted(*args: Any) -> Any:
        used.append(len(open_now))
        return real(*args)

    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        await _publish(db_session, fake_storage, project_id, kr_page(3, levels=(LEVEL,)))
        monkeypatch.setattr(monolith_source, "resolve", counted)
        report = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert report["matched"] == 1
    assert used == [0]


async def test_accepted_kr_changes_no_totals(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    """КР принят и разошёлся с АР, отчёт говорит «главный КР», а все итоги - прежние."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, *_ = await _ready_sheet(api, db_session, fake_storage, settings)
        key = uuid.UUID(project_id)

        async def totals() -> dict[str, Any]:
            await db_session.commit()
            assert (await api.post(f"/api/v1/projects/{project_id}/volumes")).status_code == 202
            await db_session.commit()
            job = await _run_volumes_job(db_session, fake_storage, settings)
            assert job.status is JobStatus.SUCCEEDED, job.error_message
            volumes = (await api.get(f"/api/v1/projects/{project_id}/volumes")).json()
            shown = await api.get(_url(project_id, "building3d"), params={"walls": "true"})
            fill = await api.get(f"/api/v1/projects/{project_id}/vor/fill")
            assert (shown.status_code, fill.status_code) == (200, 200)
            building = CadBuilding3dRead.model_validate(shown.json())
            approvals = {
                (floor.job_id, floor.page_index, floor.view): cad_model_ifc.ViewApproval(
                    id=uuid.UUID(int=1), walls_newer=False, open_remarks=False
                )
                for floor in building.floors
            }
            views, warnings = await tender_base.load_sources(
                db_session, fake_storage, workspace_id=DEV_WORKSPACE_ID, project_id=key
            )
            return {
                "объёмы": (volumes["groups"], volumes["sheets_counted"]),
                "ВОР": fill.json(),
                "3D": shown.json(),
                "3D без стен": (await api.get(_url(project_id, "building3d"))).json(),
                "IFC": cad_model_ifc.plan_model(building, approvals),
                "выпуск базы": ([(v.key, v.floor, v.problems) for v in views], warnings),
            }

        before = await totals()
        assert before["объёмы"][0] and before["IFC"].buildings and before["выпуск базы"][0]
        page = kr_page(3, WALLS + shifted(CORE, 200), levels=(LEVEL,))
        await _publish(db_session, fake_storage, project_id, page)
        report = await compute_report(api, db_session, fake_storage, settings, project_id)
        assert (report["diverged"], report["floors"][0]["source"]) == (1, "kr")
        after = await totals()
    for name, value in before.items():
        assert after[name] == value, name
