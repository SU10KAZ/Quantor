"""3D томов КР на сетке здания: место вида по осям выпуска базы, без сетки — по виду тома."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_project_context import CadProjectCoordinationContext
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.contracts.tender_exchange import ObjectBaseCoordination
from app.models import Project, Sheet, TenderBaseRelease, Workspace
from app.services import cad_sheet_building
from app.services import projects as projects_service
from app.services.cad_mask_import import publish
from app.services.cad_sheet_building import assemble
from tests.conftest import DEV_WORKSPACE_ID, FakeObjectStorage, make_context
from tests.test_cad_monolith_api import FLAG_OFF, FLAG_ON, _seed_revision
from tests.test_cad_monolith_refresh import _auto_volume, _settings
from tests.test_cad_monolith_worker import monolith_tools
from tests.test_cad_sheet_building import (
    PLACED,
    SQUARE,
    X_MARKS,
    Point,
    _assemble,
    _axes,
    _close,
    _element,
    _moved,
    _page,
    _plan,
    _points,
)
from tests.test_cad_slab_preview import _snapshot

__all__ = ["monolith_tools"]

RELEASE = uuid.UUID(int=7)


def _axis(label: str, x: int | None, y: int | None = None, spread: int = 0) -> dict[str, Any]:
    vertical = x is not None
    return {
        "label": label,
        "orient": "vertical" if vertical else "horizontal",
        "point_mm": [x or 0, y or 0],
        "direction": [0.0, 1.0] if vertical else [1.0, 0.0],
        "views": 3,
        "spread_mm": spread,
    }


def _group(
    key: str, dx: int = 0, dy: int = 0, *extra: dict[str, Any], suffix: str = ""
) -> dict[str, Any]:
    """Оси листов этих тестов на объекте: 1 pt = 100 мм, Y вверх, начало сдвинуто."""
    axes = [_axis(f"{i}{suffix}", 10_000 * i + dx) for i in range(1, 4)]
    axes += [_axis(f"{n}{suffix}", None, y + dy) for n, y in (("А", -30_000), ("Б", -20_000))]
    return {
        "group_key": key,
        "group_label": f"Корп. {key}",
        "axes": [*axes, *extra],
        "storeys": [],
    }


def _document(*groups: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": "quantor.object_base.coordination.v1",
        "units": "mm",
        "frame": "building_mm",
        "groups": list(groups),
        "doubts": [],
    }


def _grid(*groups: dict[str, Any]) -> CadProjectCoordinationContext:
    return CadProjectCoordinationContext(
        source="base_release",
        release_id=RELEASE,
        release_number=4,
        coordination=ObjectBaseCoordination.model_validate(_document(*groups)),
    )


def _at(dx: float, dy: float) -> list[Point]:
    return [(x + dx, y + dy) for x, y in PLACED]


def test_views_stand_on_the_building_grid() -> None:
    model = _assemble(_page(1, axes=_axes()), _moved(50, 70), grid=_grid(_group("1", 500_000)))
    _close(_points(model, "1"), _at(500, 0))
    _close(_points(model, "2"), _at(500, 0))
    assert {v.frame for v in model.views} == {f.frame for f in model.floors} == {"building"}
    assert [(v.common_axes, v.residual_mm, v.frame_note) for v in model.views] == [
        ((3, 2), 0, None)
    ] * 2
    assert (model.reference, model.grid_release_id) == (None, RELEASE)
    assert "выпуск базы №4" in model.note


def test_without_a_release_views_stand_on_the_volume() -> None:
    model = _assemble(_page(1, axes=_axes()), _moved(50, 70))
    _close(_points(model, "2"))
    assert {v.frame for v in model.views} == {f.frame for f in model.floors} == {"volume"}
    assert (model.reference, model.grid_release_id) == ("1", None)
    assert "нет действующего выпуска базы" in model.note


def test_turned_view_and_latin_marks_meet_the_grid() -> None:
    # Лист повёрнут на 90°, марка «А» латинская.
    ring = [(500 - y, x + 40) for x, y in SQUARE]
    axes = _axes({k: v + 40 for k, v in X_MARKS.items()}, {"A": 200.0, "Б": 300.0}, rotation_deg=90)
    model = _assemble(
        _page(1, axes=axes, elements=[_element("s1", "slab", ring)]), grid=_grid(_group("1"))
    )
    _close(_points(model, "1"))


def test_two_equal_groups_leave_the_view_out() -> None:
    model = _assemble(_page(1, axes=_axes()), grid=_grid(_group("1"), _group("2", 90_000)))
    assert (model.views_total, model.views_seated, model.floors) == (1, 0, [])
    assert model.excluded == {
        "1": ["Сетка здания: Место неоднозначно: 5 марок осей сходятся в двух местах"]
    }


def test_group_with_more_common_marks_wins() -> None:
    more = _group("2", 90_000, 0, _axis("4", 130_000))
    page = _page(1, axes=_axes(X_MARKS | {"4": 400.0}))
    model = _assemble(page, grid=_grid(_group("1"), more))
    _close(_points(model, "1"), _at(90, 0))


def test_view_off_the_grid_is_kept_apart() -> None:
    other = _axes({"11": 100.0, "12": 200.0, "13": 300.0}, {"Ш": 300.0, "Щ": 200.0})
    model = _assemble(
        _page(1, axes=_axes()),
        _page(2, axes=other),
        _page(3, axes=other),
        grid=_grid(_group("1", 500_000)),
    )
    frames = {v.view: v.frame for v in model.views}
    assert frames == {"1": "building", "2": "volume", "3": "volume"}
    assert {f.view: f.frame for f in model.floors} == frames
    assert model.reference == "2"
    _close(_points(model, "1"), _at(500, 0))
    _close(_points(model, "2"))
    notes = {v.view: v.frame_note for v in model.views}
    assert notes["1"] is None and "Сетка здания: Общих марок осей 0" in (notes["2"] or "")


def test_view_meets_the_grid_through_its_neighbour() -> None:
    # У листа 2 с сеткой общая одна марка, остальное он делит с листом 1.
    model = _assemble(
        _page(1, axes=_axes(X_MARKS | {"1/2": 250.0, "1/3": 350.0})),
        _page(2, axes=_axes({"1/2": 250.0, "1/3": 350.0}, {"Б": 200.0})),
        grid=_grid(_group("1", 500_000)),
    )
    _close(_points(model, "2"), _at(500, 0))
    assert (model.views[1].frame, model.views[1].frame_note) == (
        "building",
        "Посажен через марки видов 1",
    )


def test_axis_spread_between_floors_is_not_a_support() -> None:
    group = _group("1")
    group["axes"][0]["spread_mm"] = 51
    model = _assemble(_page(1, axes=_axes()), grid=_grid(group))
    assert model.views[0].common_axes == (2, 2)


def test_group_against_the_agreed_ones_is_not_used() -> None:
    """Группа 3 спорит с согласными 1 и 2 каждой общей осью: на объект она не поставлена."""
    lone = _group("3", 700_000, 9_000, _axis("8", 800_000), _axis("9", 900_000))
    far = _page(2, axes=_axes({"8": 100.0, "9": 1100.0}, {"А": 300.0, "Б": 200.0}))
    model = _assemble(_page(1, axes=_axes()), far, grid=_grid(_group("1"), _group("2", 20), lone))
    assert {v.view: v.frame for v in model.views} == {"1": "building", "2": "volume"}
    assert "не учтены группы: Корп. 3" in model.note


def test_slanted_second_grid_of_the_view_is_used() -> None:
    region = {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "axes": _axes({"101": 100.0, "102": 200.0}, {"Я": 300.0}, tilt_deg=30.0),
        "second_axes": [_axes()],
        "building_axes": {},
    }
    page = _page(1, elements=[_element("s1", "slab", view="1.1")])
    page["diagnostics"] = {
        "plan_views": {"views": [_plan(roi=1)]},
        "view_scales": {"1.1": {"confirmed": True, "mm_per_pt": 100.0}},
        "region_candidates": [region],
    }
    model = _assemble(page, grid=_grid(_group("1")))
    _close(_points(model, "1.1"))
    assert model.views[0].common_axes == (3, 2)


def test_torn_sheet_puts_each_part_in_its_place() -> None:
    """Между осями 3 и 5 вырезано 40 м: всё за разрывом стоит дальше."""
    beyond = [_axis(str(i), 10_000 * i + 40_000) for i in range(5, 8)]
    marks = X_MARKS | {"4": 400.0, "5": 500.0, "6": 600.0, "7": 700.0}
    near, far = SQUARE, [(x + 500, y) for x, y in SQUARE]
    both = [(x if x < 115 else 610, y) for x, y in SQUARE]
    page = _page(
        1,
        axes=_axes(marks),
        elements=[_element(k, "slab", r) for k, r in (("s1", near), ("s2", far), ("s3", both))],
        plan=_plan(plates={k: {"mm": 200, "top_mm": 0} for k in ("s1", "s2", "s3")}),
    )
    model = _assemble(page, grid=_grid(_group("1", 0, 0, _axis("4", 40_000), *beyond)))
    _close(_points(model, "1"))
    _close(model.shapes_m["1:s2"][0][0], _at(50 + 40, 0))
    assert list(model.shapes_m) == ["1:s1", "1:s2"]
    assert "к какой его части относится элемент" in model.excluded["1"][0]
    assert model.views[0].frame_note == "Лист с разрывом: часть у осей 5…7 сдвинута на 40000 мм"


def _url(project_id: object, revision_id: object) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/masks/sheets?revision_id={revision_id}"


async def test_route_is_closed_without_flag_login_and_workspace(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    project, revision = await _seed_revision(db_session)
    db_session.add_all([Sheet(revision_id=revision.id, page_index=i) for i in range(9)])
    await db_session.flush()
    url = _url(project.id, revision.id)
    async with build_api(with_provider=True) as client:
        assert (await client.get(url)).status_code == 401
    async with build_api(make_context(), settings=FLAG_OFF) as client:
        assert (await client.get(url)).status_code == 403
    async with build_api(make_context(), settings=FLAG_ON) as client:
        # Масок ещё нет; после снимка без сведений движка модели тоже нет.
        assert (await client.get(url)).status_code == 409
        await publish(
            db_session,
            fake_storage,
            FLAG_ON,
            project.id,
            revision.id,
            _snapshot(),
            None,
        )
        response = await client.get(url)
        assert response.status_code == 409
        assert "нет сведений об отметках" in response.text
    foreign = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(foreign, settings=FLAG_ON) as client:
        assert (await client.get(url)).status_code == 404


def _package(document: dict[str, Any]) -> bytes:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("coordination.json", json.dumps(document))
    return packed.getvalue()


def _release(
    storage: FakeObjectStorage, project_id: object, number: int, package: bytes | None = None
) -> TenderBaseRelease:
    key = f"projects/{project_id}/tender/base/{number}.zip"
    storage.objects[key] = package or _package(_document(_group("1")))
    return TenderBaseRelease(
        workspace_id=DEV_WORKSPACE_ID,
        project_id=project_id,
        number=number,
        views=[],
        package_key=key,
        package_sha256="b" * 64,
        manifest_sha256="c" * 64,
        size_bytes=10,
    )


async def test_route_reads_the_volume_and_the_grid_of_its_project(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, base, job = await _auto_volume(
            db_session, fake_storage, api, settings, monolith_tools
        )
        url = _url(project_id, job.payload["revision_id"])

        async def grid() -> str | None:
            response = await api.get(url)
            assert response.status_code == 200, response.text
            found: str | None = response.json()["grid_release_id"]
            return found

        body = (await api.get(url)).json()
        assert (body["revision_id"], body["job_id"]) == (job.payload["revision_id"], str(job.id))
        assert body["accepted"] is False and body["views_seated"] == 0
        assert (await api.get(_url(project_id, uuid.uuid4()))).status_code == 404

        # Приёмка листа доходит до сборки сразу, без пересборки масок.
        seen: list[set[int]] = []

        def spy(*args: Any, **kwargs: Any) -> CadSheetBuildingRead:
            seen.append(set(kwargs["approved"]))
            return assemble(*args, **kwargs)

        monkeypatch.setattr(cad_sheet_building, "assemble", spy)
        assert (await api.get(url)).status_code == 200
        sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        accept = {"mask_status": "approved", "expected_updated_at": sheet["updated_at"]}
        assert (await api.patch(f"{base}/sheets/1", json=accept)).status_code == 200
        assert (await api.get(url)).status_code == 200
        assert seen == [set(), {1}]

        # Чужой проект того же пространства: ни его сетки, ни своего тома под его именем.
        other: Project = await projects_service.create_project(
            db_session, workspace_id=DEV_WORKSPACE_ID, name="Другой объект"
        )
        db_session.add(_release(fake_storage, other.id, 1))
        await db_session.commit()
        assert await grid() is None
        assert (await api.get(_url(other.id, job.payload["revision_id"]))).status_code == 404

        first, second = (_release(fake_storage, uuid.UUID(project_id), n) for n in (1, 2))
        db_session.add_all([first, second])
        await db_session.commit()
        assert await grid() == str(second.id)
        # Выпуск неизменяем: второй раз пакет не качается.
        del fake_storage.objects[second.package_key]
        assert await grid() == str(second.id)
        second.revoked_at = datetime.now(UTC)
        await db_session.commit()
        assert await grid() == str(first.id)

        # Сетка не читается — том остаётся на опорном виде, а не отказывает.
        for number, package in ((3, _package({})), (4, b"not a zip"), (5, None)):
            broken = _release(fake_storage, uuid.UUID(project_id), number, package)
            if package is None:
                del fake_storage.objects[broken.package_key]
            db_session.add(broken)
            await db_session.commit()
            response = await api.get(url)
            assert response.status_code == 200, response.text
            assert response.json()["grid_release_id"] is None
            assert "Сетка выпуска базы не прочитана" in response.json()["note"]
