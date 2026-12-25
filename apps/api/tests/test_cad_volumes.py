"""«Объёмы» на главной проекта (ADR-0067): свод по видам, хранение итога и устаревание."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_vor import CadVorItemRead, CadVorLinkRead
from app.contracts.project_volumes import VolumeKind
from app.contracts.vor_fill import VorObjectRead
from app.models import Job, Project
from app.services import project_volumes, vor_fill
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import _ready_sheet, walls_settings
from tests.test_cad_vor_api import _upload, vor_settings, walls_tools  # noqa: F401
from tests.test_cad_vor_import import workbook_bytes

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
        computed = await api.post(url)
        assert computed.status_code == 200, computed.text
        body = computed.json()
        assert body["computed_at"] and body["stale"] is False and body["sheets_counted"] == 1
        masonry = next(g for g in body["groups"] if g["kind"] == "masonry")
        assert masonry["objects"] and masonry["quantities"]
        assert masonry["objects"][0]["sources"][0]["revision_id"] == revision_id
        assert VOR_ROW not in computed.text and "customer" not in computed.text
        assert (await api.get(url)).json() == body

        # Решение человека после расчёта.
        await db_session.commit()
        base = f"/api/v1/projects/{project_id}/cad/{job_id}/views/0/1"
        put = await api.put(f"{base}/levels", json={"floor_height_mm": 3300})
        assert put.status_code == 200, put.text
        assert (await api.get(url)).json()["stale"] is True

        await db_session.commit()
        assert (await api.post(url)).json()["stale"] is False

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

    async with build_api(make_context(workspace_id=uuid.uuid4()), settings=settings) as api:
        assert (await api.get(url)).status_code == 404
        assert (await api.post(url)).status_code == 404


async def test_volume_routes_are_closed_without_flag(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
) -> None:
    url = f"/api/v1/projects/{uuid.uuid4()}/volumes"
    async with build_api(make_context(), settings=vor_settings(flag=False)) as api:
        for method in ("get", "post"):
            response = await api.request(method, url)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
