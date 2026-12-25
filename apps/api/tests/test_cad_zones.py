"""Зоны листа во вкладке CAD: CRUD, величины по калибровке, границы доступа и валидация."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain import JobStatus, JobType
from app.models import (
    AuditEvent,
    CadMonolithSheet,
    CadZone,
    DocumentRevision,
    Job,
    Project,
    ScaleCalibration,
    Workspace,
)
from app.services.cad_monolith import masks_storage_key
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_monolith_api import FLAG_ON, _seed_revision
from tests.test_cad_qa import (
    A3_HEIGHT,
    A3_WIDTH,
    BROKEN_PDF,
    _upload,
    _upload_calibrated,
    cad_settings,
)

# Прямоугольник 0,2 x 0,3 листа.
RECT = [[0.1, 0.2], [0.3, 0.2], [0.3, 0.5], [0.1, 0.5]]
BOW_TIE = [[0.1, 0.1], [0.4, 0.4], [0.4, 0.1], [0.1, 0.4]]


def _room(revision_id: str, **patch: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "revision_id": revision_id,
        "page_index": 0,
        "kind": "room_apartment",
        "apartment_no": "0042",
        "room_mark": "3-1/6",
        "points": RECT,
    }
    body.update(patch)
    return body


def _door(revision_id: str, **patch: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "revision_id": revision_id,
        "page_index": 0,
        "kind": "door",
        "points": [[0.1, 0.5], [0.2, 0.5]],
        "door_height_mm": 2100,
    }
    body.update(patch)
    return body


async def _factor(db_session: AsyncSession) -> float:
    calibration = (await db_session.scalars(select(ScaleCalibration))).one()
    return float(calibration.mm_per_pt)


async def test_crud_and_server_side_measures(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], tmp_path: Path
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        url = f"/api/v1/projects/{project_id}/cad/zones"
        factor = await _factor(db_session)
        width_pt, height_pt = float(A3_WIDTH), float(A3_HEIGHT)

        assert (await api.get(f"{url}?revision_id={revision_id}")).json() == []

        created = await api.post(url, json=_room(revision_id))
        assert created.status_code == 201, created.text
        room = created.json()
        assert (room["kind"], room["apartment_no"], room["room_mark"]) == (
            "room_apartment",
            "0042",
            "3-1/6",
        )
        assert room["calibration_missing"] is False and room["geometry_issue"] is None
        # Независимый пересчёт: стороны 0,2 и 0,3 листа в мм, затем в м и м².
        side_x = 0.2 * width_pt * factor
        side_y = 0.3 * height_pt * factor
        assert room["area_m2"] == pytest.approx(side_x * side_y / 1e6)
        assert room["perimeter_m"] == pytest.approx(2 * (side_x + side_y) / 1e3)
        assert room["width_m"] is None

        door = (await api.post(url, json=_door(revision_id))).json()
        assert door["width_m"] == pytest.approx(0.1 * width_pt * factor / 1e3)
        assert door["area_m2"] is None and door["perimeter_m"] is None
        assert door["door_height_mm"] == 2100

        mop = await api.post(url, json=_room(revision_id, kind="room_mop", apartment_no=None))
        assert mop.status_code == 201, mop.text

        listed = (await api.get(f"{url}?revision_id={revision_id}&page_index=0")).json()
        assert len(listed) == 3
        assert (await api.get(f"{url}?revision_id={revision_id}&page_index=1")).json() == []

        renamed = await api.patch(
            f"/api/v1/cad/zones/{room['id']}", json={"name": "Кухня", "room_mark": None}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["name"] == "Кухня" and renamed.json()["room_mark"] is None
        assert renamed.json()["apartment_no"] == "0042"
        assert renamed.json()["area_m2"] == room["area_m2"]

        moved = await api.patch(
            f"/api/v1/cad/zones/{room['id']}",
            json={"points": [[0.1, 0.2], [0.5, 0.2], [0.5, 0.5], [0.1, 0.5]]},
        )
        assert moved.json()["area_m2"] == pytest.approx(2 * room["area_m2"])

        # Смена вида сбрасывает № квартиры: МОП его не имеет.
        switched = await api.patch(f"/api/v1/cad/zones/{room['id']}", json={"kind": "room_mop"})
        assert switched.status_code == 200 and switched.json()["apartment_no"] is None

        assert (await api.delete(f"/api/v1/cad/zones/{room['id']}")).status_code == 204
        assert (await api.delete(f"/api/v1/cad/zones/{room['id']}")).status_code == 404
        count = await db_session.scalar(select(func.count()).select_from(CadZone))
        assert count == 2
        stored = (await db_session.scalars(select(CadZone).where(CadZone.kind == "door"))).one()
        assert stored.created_by is not None and stored.points == [[0.1, 0.5], [0.2, 0.5]]


async def _published_zone_mask(
    db_session: AsyncSession, fake_storage: FakeObjectStorage
) -> tuple[Project, DocumentRevision, Job]:
    project, revision = await _seed_revision(db_session)
    job_id = uuid.uuid4()
    key = masks_storage_key(project.workspace_id, project.id, revision.id, job_id, 1, 1)
    ring = [[20, 90], [20, 70], [50, 70], [50, 90]]
    proof = {
        "schema": "cad_monolith.primitive_review.v1",
        "edge_match": True,
        "ambiguous": 0,
        "source_ring_pt": ring,
        "edge_count": 4,
        "edges": [{"side": i, "primitive": f"1:2:0:{i}"} for i in range(4)],
    }
    mask = {
        "id": "m",
        "element_class": "review",
        "polygons_pt": [[ring]],
        "details": {"primitive_review": proof},
    }
    stored = await fake_storage.put_bytes(
        key,
        json.dumps({"page_size_pt": [100, 100], "rotation": 90, "elements": [mask]}).encode(),
        content_type="application/json",
    )
    job = Job(
        id=job_id,
        attempt=1,
        workspace_id=project.workspace_id,
        project_id=project.id,
        job_type=JobType.CAD_MONOLITH,
        status=JobStatus.SUCCEEDED,
        payload={
            "revision_id": str(revision.id),
            "stage_mode": "auto_masks",
            "cad_result": {
                "attempt": 1,
                "processed_pages": [1],
                "polygons_sha256": {"1": stored.sha256},
            },
        },
    )
    db_session.add(job)
    db_session.add(
        CadMonolithSheet(
            workspace_id=project.workspace_id,
            project_id=project.id,
            revision_id=revision.id,
            page_index=1,
            sheet_kind="horizontal",
            extraction_mode="mixed",
            counts={"review": 1},
            polygons_storage_key=key,
        )
    )
    await db_session.commit()
    return project, revision, job


async def test_unverified_mask_cannot_create_zone(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project, revision, job = await _published_zone_mask(db_session, fake_storage)
    job.payload = {
        **job.payload,
        "cad_result": {**job.payload["cad_result"], "polygons_sha256": {}},
    }
    await db_session.commit()
    ref = {"snapshot_id": str(job.id), "mask_id": "m"}
    async with build_api(make_context(), settings=FLAG_ON) as api:
        url = f"/api/v1/projects/{project.id}/cad/zones"
        response = await api.post(url, json=_room(str(revision.id), selected_mask=ref))
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "CAD_RESULT_NOT_READY"
    # Тестовая зависимость отдаёт общую сессию; воспроизводим откат get_session.
    await db_session.rollback()
    assert await db_session.scalar(select(func.count()).select_from(CadZone)) == 0
    assert await db_session.scalar(select(func.count()).select_from(AuditEvent)) == 0


async def test_zone_audit_tracks_published_edges_and_rejects_stale_preview(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project, revision, job = await _published_zone_mask(db_session, fake_storage)
    ref = {"snapshot_id": str(job.id), "mask_id": "m"}
    async with build_api(make_context(), settings=FLAG_ON) as api:
        url = f"/api/v1/projects/{project.id}/cad/zones"
        response = await api.post(url, json=_room(str(revision.id), selected_mask=ref))
        assert response.status_code == 201, response.text
        zone_id = response.json()["id"]
        path = f"/api/v1/cad/zones/{zone_id}"
        moved = [[0.1, 0.2], [0.4, 0.2], [0.4, 0.5], [0.1, 0.5]]
        patch = {"points": moved, "selected_mask": ref}
        assert (await api.patch(path, json=patch)).status_code == 200
        for invalid in (dict(ref, snapshot_id=str(uuid.uuid4())), dict(ref, mask_id="other")):
            response = await api.patch(
                path, json={"points": [[0, 0], [1, 0], [1, 1]], "selected_mask": invalid}
            )
            assert response.status_code == 409
            await db_session.rollback()
        sheet = (await db_session.scalars(select(CadMonolithSheet))).one()
        sheet.mask_status = "failed"
        await db_session.commit()
        assert (await api.patch(path, json=patch)).status_code == 409
        await db_session.rollback()
        assert (await api.delete(path)).status_code == 204
    events = (
        await db_session.scalars(select(AuditEvent).where(AuditEvent.resource_id == zone_id))
    ).all()
    assert len(events) == 3
    records = {event.action: event for event in events}
    created = records["cad_zone_created"].after_summary
    updated = records["cad_zone_reshaped"].after_summary
    assert created and updated
    assert created["selected_mask"] == {
        **ref,
        "vertices_on_pdf_edges": {f"1:2:0:{i}": 2 for i in range(4)},
    }
    assert updated["selected_mask"]["vertices_on_pdf_edges"] == {
        "1:2:0:0": 1,
        "1:2:0:1": 0,
        "1:2:0:2": 1,
        "1:2:0:3": 2,
    }
    deleted = records["cad_zone_deleted"].before_summary
    assert deleted and updated["points_sha256"] == deleted["points_sha256"]
    assert created["points_sha256"] != updated["points_sha256"]
    assert "points" not in created


async def test_without_calibration_values_are_null_not_zero(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], tmp_path: Path
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        url = f"/api/v1/projects/{project_id}/cad/zones"
        for body in (_room(revision_id), _door(revision_id)):
            created = await api.post(url, json=body)
            assert created.status_code == 201, created.text
            zone = created.json()
            assert zone["calibration_missing"] is True
            assert zone["area_m2"] is None and zone["perimeter_m"] is None
            assert zone["width_m"] is None


async def test_validation_by_kind(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], tmp_path: Path
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        url = f"/api/v1/projects/{project_id}/cad/zones"
        bad: list[dict[str, Any]] = [
            _room(revision_id, points=[[0.1, 0.1], [0.4, 0.4]]),  # помещение из двух точек
            _room(revision_id, points=BOW_TIE),  # самопересечение
            _room(revision_id, apartment_no=None),  # квартира без номера
            _room(revision_id, apartment_no="  "),
            _room(revision_id, kind="room_mop", apartment_no="1"),  # МОП с номером квартиры
            _room(revision_id, door_height_mm=2100),  # высота не двери
            _room(revision_id, points=[[0.1, 0.1], [1.5, 0.4], [0.4, 0.9]]),  # вне листа
            _door(revision_id, door_height_mm=None),  # дверь без высоты
            _door(revision_id, door_height_mm=1000),
            _door(revision_id, door_height_mm=4000),
            _door(revision_id, points=[[0.1, 0.5], [0.2, 0.5], [0.3, 0.5]]),  # три точки
            _door(revision_id, points=[[0.1, 0.5], [0.1, 0.5]]),  # нулевая длина
            _door(revision_id, apartment_no="1"),
            _room(revision_id, kind="window"),
            _room(revision_id, page_index=-1),
        ]
        for body in bad:
            response = await api.post(url, json=body)
            assert response.status_code == 422, (body, response.text)
        assert (await api.post(url, json=_room(revision_id, points=BOW_TIE))).json()["detail"][
            "code"
        ] == "GEOMETRY_INVALID"
        assert await db_session.scalar(select(func.count()).select_from(CadZone)) == 0

        # Правка тоже проверяется целиком.
        room = (await api.post(url, json=_room(revision_id))).json()
        for patch in ({"points": BOW_TIE}, {"apartment_no": None}, {"kind": "door"}):
            response = await api.patch(f"/api/v1/cad/zones/{room['id']}", json=patch)
            assert response.status_code == 422, (patch, response.text)


def _parking(revision_id: str, **patch: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "revision_id": revision_id,
        "page_index": 0,
        "kind": "parking_space",
        "parking_type": "permanent",
        "points": RECT,
    }
    body.update(patch)
    return body


async def test_parking_space_crud_and_validation(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], tmp_path: Path
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        url = f"/api/v1/projects/{project_id}/cad/zones"

        created = await api.post(url, json=_parking(revision_id, name="М/м 12"))
        assert created.status_code == 201, created.text
        space = created.json()
        assert (space["kind"], space["parking_type"], space["name"]) == (
            "parking_space",
            "permanent",
            "М/м 12",
        )
        assert space["apartment_no"] is None and space["area_m2"] is not None

        bad: list[dict[str, Any]] = [
            _parking(revision_id, parking_type=None),  # место без типа
            _parking(revision_id, parking_type="electric"),  # тип вне списка
            _parking(revision_id, apartment_no="1"),  # номер квартиры месту не задаётся
            _room(revision_id, parking_type="guest"),  # тип не у места
            _door(revision_id, parking_type="guest"),
            _parking(revision_id, points=BOW_TIE),
        ]
        for body in bad:
            response = await api.post(url, json=body)
            assert response.status_code == 422, (body, response.text)

        zone_url = f"/api/v1/cad/zones/{space['id']}"
        changed = await api.patch(zone_url, json={"parking_type": "mgn_m4"})
        assert changed.status_code == 200 and changed.json()["parking_type"] == "mgn_m4"
        assert (await api.patch(zone_url, json={"parking_type": None})).status_code == 422
        assert (await api.patch(zone_url, json={"kind": "room_mop"})).status_code == 200
        reverted = (await api.get(f"{url}?revision_id={revision_id}")).json()[0]
        assert reverted["kind"] == "room_mop" and reverted["parking_type"] is None
        # Обратная смена: тип обязателен.
        assert (await api.patch(zone_url, json={"kind": "parking_space"})).status_code == 422
        back = await api.patch(zone_url, json={"kind": "parking_space", "parking_type": "large"})
        assert back.status_code == 200 and back.json()["parking_type"] == "large"


async def test_flag_off_closes_every_zone_route(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], tmp_path: Path
) -> None:
    async with build_api(make_context(), settings=cad_settings(tmp_path)) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        zone = (
            await api.post(f"/api/v1/projects/{project_id}/cad/zones", json=_room(revision_id))
        ).json()
    async with build_api(make_context(), settings=cad_settings(tmp_path, flag=False)) as api:
        url = f"/api/v1/projects/{project_id}/cad/zones"
        calls = [
            await api.get(f"{url}?revision_id={revision_id}"),
            await api.post(url, json=_room(revision_id)),
            await api.patch(f"/api/v1/cad/zones/{zone['id']}", json={"name": "x"}),
            await api.delete(f"/api/v1/cad/zones/{zone['id']}"),
        ]
        for response in calls:
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
    assert await db_session.scalar(select(func.count()).select_from(CadZone)) == 1


async def test_foreign_workspace_and_wrong_revision_get_404(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
    tmp_path: Path,
) -> None:
    settings = cad_settings(tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload_calibrated(api, db_session, BROKEN_PDF)
        url = f"/api/v1/projects/{project_id}/cad/zones"
        zone = (await api.post(url, json=_room(revision_id))).json()
        # Ревизия другого проекта своего пространства.
        _, other_revision = await _upload(api, b"%PDF-1.7\n" + b"1" * 512, "Другой.pdf")
        assert (await api.get(f"{url}?revision_id={other_revision}")).status_code == 404
        assert (await api.post(url, json=_room(other_revision))).status_code == 404
        assert (await api.get(f"{url}?revision_id={uuid.uuid4()}")).status_code == 404

    stranger = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(stranger, settings=settings) as foreign:
        assert (await foreign.get(f"{url}?revision_id={revision_id}")).status_code == 404
        assert (await foreign.post(url, json=_room(revision_id))).status_code == 404
        zone_url = f"/api/v1/cad/zones/{zone['id']}"
        assert (await foreign.patch(zone_url, json={"name": "чужая"})).status_code == 404
        assert (await foreign.delete(zone_url)).status_code == 404
    stored = (await db_session.scalars(select(CadZone))).one()
    assert stored.name is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Сан. узел", "bath"),
        ("Сан.узел", "bath"),
        ("С.у.", "bath"),
        ("С/У", "bath"),
        ("СУ", "bath"),
        ("СУ-2", "bath"),
        ("Санитарный узел", "bath"),
        ("Санузел", "bath"),
        ("Сушильная", "apt_other"),
        ("Комната", "living"),
        ("Кухня", "kitchen"),
    ],
)
def test_bath_is_recognised_in_short_names(name: str, expected: str) -> None:
    from app.services.cad_zones import derive_room_type

    assert derive_room_type("room_apartment", name) == expected
