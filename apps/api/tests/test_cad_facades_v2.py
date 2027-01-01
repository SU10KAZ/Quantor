"""Фасады v2 (ADR-0082). Синтетические файлы без запуска движка."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.cad_vor_collect import accepted_facades
from app.auth.context import AuthContext
from app.auth.resolver import get_auth_context
from app.cad_worker.facades_handler import _verified_output
from app.cad_worker.handler import CadError
from app.contracts.cad_facades import FACADES_SCHEMA, FacadesFile
from app.contracts.cad_facades_v2 import (
    FACADES_SCHEMA_V2,
    FacadeBindingManualRequest,
    FacadeLegendPatch,
)
from app.core.config import Settings, get_settings
from app.db.session import get_session
from app.domain import JobStatus, JobType
from app.main import create_app
from app.models import CadFacadeView, Document, DocumentRevision, Job, Project, Workspace
from app.services import cad_facades
from app.services.cad_facades_v2 import classify_facade_system
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_qa import BROKEN_PDF, _upload

_FLAGS = "cad.export=true,cad.facades_v2=true"
_BINDING = {
    "group_key": "section-a",
    "orientation_deg": 90,
    "axis_transform": {"scale": 1},
    "segments": [{"axis": "A"}],
    "covered_edge_ids": ["edge-1"],
    "depth_planes": [{"offset_mm": 20}],
    "storey_alignment": {"1": 0},
}


def _file(schema: str = FACADES_SCHEMA_V2, *, x: float = 0.1) -> dict[str, object]:
    return {
        "schema": schema,
        "generator_version": "cad_facades.v1.1",
        "source": {"pdf_sha256": "a" * 64, "pages": [0]},
        "views": [
            {
                "id": "f1",
                "page_index": 0,
                "title": "Фасад 1-2",
                "body": "vector",
                "bbox": [0, 0, 1, 1],
                "scale": {"status": "fitted", "mm_per_pt": 12},
                "cladding_zones": [
                    {
                        "element_id": "zone-1",
                        "element_kind": "cladding_zone",
                        "bbox": [x, 0.2, 0.6, 0.7],
                        "legend_key": "L1",
                        "source_kind": "matched_legend",
                    }
                ],
                "ground_line_points": [[0.1, 0.9], [0.9, 0.9]],
                "issues": [{"code": "check_depth", "message": "Проверить глубину"}],
            }
        ],
        "legend_items": [
            {
                "legend_key": "L1",
                "label": "Навесной вентилируемый фасад",
                "hatch_signature": {"angle": 45},
                "fill_rgb": [150, 160, 180],
            }
        ],
    }


@pytest.mark.parametrize("schema", [FACADES_SCHEMA, FACADES_SCHEMA_V2])
def test_worker_accepts_both_schemas_and_still_checks_pin(schema: str, tmp_path: Path) -> None:
    revision = DocumentRevision(source_sha256="a" * 64)
    path = tmp_path / "facades.json"
    path.write_text(json.dumps(_file(schema)), encoding="utf-8")
    _, doc = _verified_output(tmp_path, revision, [0], "cad_facades.v1.1")
    assert doc.schema_version == schema
    [view] = doc.views
    assert not any(
        (view.curtain_walls, view.balconies, view.doors, view.plinths, view.blind_areas, view.bands)
    )
    if schema == FACADES_SCHEMA:
        assert not (
            view.cladding_zones or view.issues or view.ground_line_points or doc.legend_items
        )
    else:
        assert view.cladding_zones[0].legend_key == doc.legend_items[0].legend_key
    with pytest.raises(CadError):
        _verified_output(tmp_path, revision, [0], "cad_facades.v0")
    with pytest.raises(ValidationError):
        FacadesFile.model_validate(_file("cad_facades.v3"))


def test_v2_merges_file_and_view_elements_and_checks_their_identity() -> None:
    raw = _file()
    item = {"view_id": "f1", "id": "d1", "kind": "entrance_door"}
    raw["elements_v2"] = [item]
    raw["issues_v2"] = [{"code": "review", "message": "Проверить дверь"}]
    document = FacadesFile.model_validate(raw)
    row = cad_facades._new_view(document.views[0], 0, uuid4(), uuid4(), uuid4(), uuid4(), document)
    read = cad_facades.view_read(row)
    assert [e.element_id for e in read.elements_v2] == ["zone-1", "d1"]
    assert [i.code for i in read.issues_v2] == ["check_depth", "review"]
    for patch in ({"view_id": "missing"}, {"id": "zone-1"}, {"source_kind": "manual_override"}):
        with pytest.raises(ValidationError):
            FacadesFile.model_validate({**raw, "elements_v2": [{**item, **patch}]})


def test_window_keys_and_legacy_windows() -> None:
    window = {
        "bbox": [0.1, 0.2, 0.4, 0.5],
        "source": "observed",
        "width_mm": 800,
        "height_mm": 1400,
        "z_bottom_mm": 900,
        "z_top_mm": 2300,
    }
    raw = _file()
    views = raw["views"]
    assert isinstance(views, list)
    views[0]["windows"] = [{**window, "id": "w1"}]
    doc = FacadesFile.model_validate(raw)
    assert doc.elements_for(doc.views[0])[-1].element_id == "w1"
    assert FacadesFile.model_validate_json(doc.model_dump_json()) == doc
    views[0]["windows"] = [{**window, "id": "zone-1"}]
    with pytest.raises(ValidationError):
        FacadesFile.model_validate(raw)
    views[0]["windows"] = [{**window, "id": 7}]
    legacy = FacadesFile.model_validate({**raw, "schema": FACADES_SCHEMA})
    row = cad_facades._new_view(legacy.views[0], 0, uuid4(), uuid4(), uuid4(), uuid4(), legacy)
    assert row.elements_v2 is None and row.issues_v2 is None
    assert row.window_count == 1 and row.windows[0]["height_mm"] == 1400
    assert "element_id" not in row.windows[0]


def test_binding_rejects_invalid_json_and_forged_decisions() -> None:
    for data in (
        {"segments": [{"name": "a\x00b"}]},
        {"binding_status": "linked"},
        {"group_key": ""},
    ):
        with pytest.raises(ValidationError):
            FacadeBindingManualRequest.model_validate({**_BINDING, **data})


@pytest.mark.parametrize(
    ("label", "system"),
    [
        ("НВФ с керамогранитом", "nvf"),
        ("Навесной вентилируемый фасад", "nvf"),
        ("СФТК со штукатуркой", "sftk"),
        ("Мокрый фасад", "sftk"),
        ("облицовочный КИРПИЧ", "brick"),
        ("Фиброцементные панели", "panel"),
        ("штукатурка", "stucco"),
        ("Металлические кассеты", "metal_cassette"),
        ("Фасадная кассета", "metal_cassette"),
        ("Натуральный камень", "stone"),
        ("Каменная вата", "unknown"),
        ("Цвет по образцу", "unknown"),
        ("", "unknown"),
    ],
)
def test_classify_facade_system(label: str, system: str) -> None:
    assert classify_facade_system(label) == system


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"system": None},
        {"material_label": " "},
        {"status": "invalid"},
        {"reveal_depth_mm": 0},
        {"finish_thickness_mm": -1},
        {"decided_by": str(uuid4())},
    ],
)
def test_legend_rejects_invalid_patch(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        FacadeLegendPatch.model_validate(bad)


def test_manual_edit_does_not_change_fingerprint_but_geometry_does() -> None:
    def row(x: float) -> CadFacadeView:
        document = FacadesFile.model_validate(_file(x=x))
        return cad_facades._new_view(
            document.views[0], 0, uuid4(), uuid4(), uuid4(), uuid4(), document
        )

    old, new = row(0.1), row(0.1)
    assert old.elements_v2 is not None
    fields = cad_facades.view_read(new).elements_v2[0].model_dump(mode="json")
    fields.update(system="brick", source_kind="manual_override")
    old.elements_v2["overrides"] = {"zone-1": fields}
    assert cad_facades._carry_decisions([old], [new]) == {old.id: new}
    assert cad_facades.view_read(new).elements_v2[0].system == "brick"
    assert not cad_facades._carry_decisions([old], [row(0.2)])
    moved = row(0.1)
    moved.corps = "B"
    assert not cad_facades._carry_decisions([old], [moved])
    assert not cad_facades._carry_decisions([old, new], [row(0.1)])
    assert not cad_facades._carry_decisions([old], [row(0.1), row(0.1)])


def _base(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/facades"


async def _check_access(api: AsyncClient, base: str, view: str, item: str, expected: int) -> None:
    for method, suffix, body in (
        ("GET", "legend", None),
        ("GET", "bindings", None),
        ("PATCH", f"legend/{item}", {"status": "accepted"}),
        ("PATCH", f"views/{view}/elements/zone-1", {"system": "panel"}),
        ("PUT", f"views/{view}/binding", _BINDING),
    ):
        response = await api.request(method, f"{base}/{suffix}", json=body)
        assert response.status_code == expected, (method, suffix, response.text)
        if expected == 403:
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


@pytest.mark.parametrize("flags", ["cad.export=true", "cad.facades_v2=true"])
async def test_each_flag_is_required_for_all_five_routes(flags: str) -> None:
    async def settings() -> Settings:
        return clean_settings(feature_flags=flags)

    async def user() -> AuthContext:
        return make_context()

    async def no_database() -> None:
        # Проверка флага использует статические настройки и завершается до запроса проекта.
        return None

    app = create_app(await settings())
    app.dependency_overrides.update(
        {
            get_settings: settings,
            get_auth_context: user,
            get_session: no_database,
        }
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as api:
        await _check_access(api, _base(str(uuid4())), str(uuid4()), str(uuid4()), 403)


async def _publish(
    session: AsyncSession,
    project: str,
    revision: str,
    *,
    x: float = 0.1,
    schema: str = FACADES_SCHEMA_V2,
) -> None:
    workspace_id = make_context().tenant
    job = Job(
        workspace_id=workspace_id,
        project_id=UUID(project),
        job_type=JobType.CAD_FACADES,
        status=JobStatus.SUCCEEDED,
        payload={"revision_id": revision},
    )
    session.add(job)
    await session.flush()
    count = await cad_facades.publish_views(
        session,
        job=job,
        workspace_id=workspace_id,
        project_id=UUID(project),
        revision_id=UUID(revision),
        document=FacadesFile.model_validate(_file(schema, x=x)),
    )
    assert count == 1
    await session.commit()


async def test_publish_patch_bind_and_carry_manual_decisions(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
) -> None:
    settings = clean_settings(feature_flags=_FLAGS)
    context = make_context()
    async with build_api(context, settings=settings) as api:
        project, revision = await _upload(api, BROKEN_PDF, "АР1.pdf")
        base = _base(project)
        url = f"{base}?revision_id={revision}"
        await _publish(db_session, project, revision)
        [view] = (await api.get(url)).json()["views"]
        assert view["issues_v2"][0]["code"] == "check_depth"
        assert view["ground_line_points"][1] == [0.9, 0.9]
        assert view["elements_v2"][0]["source_kind"] == "matched_legend"
        view_id = view["id"]
        [legend] = (await api.get(f"{base}/legend?revision_id={revision}")).json()
        assert legend["system"] == "nvf" and legend["status"] == "candidate"
        item_url = f"{base}/legend/{legend['id']}"
        assert (await api.patch(item_url, json={"finish_thickness_mm": 0})).status_code == 422
        patch = {
            "system": "brick",
            "material_label": "Кирпич",
            "finish_thickness_mm": 100,
            "reveal_depth_mm": 80,
            "status": "accepted",
        }
        changed = (await api.patch(item_url, json=patch)).json()
        assert all(changed[key] == value for key, value in patch.items())
        assert changed["source_kind"] == "manual_override"
        assert changed["decided_by"] == str(context.principal.user_id)
        assert changed["decided_at"]
        cleared = (await api.patch(item_url, json={"reveal_depth_mm": None})).json()
        assert cleared["reveal_depth_mm"] is None and cleared["finish_thickness_mm"] == 100

        view_url = f"{base}/views/{view_id}"
        element_patch = {
            "element_kind": "plinth",
            "system": "brick",
            "material_label": "Кирпич",
            "status": "accepted",
        }
        element = (await api.patch(f"{view_url}/elements/zone-1", json=element_patch)).json()
        assert all(element[key] == value for key, value in element_patch.items())
        assert element["source_kind"] == "manual_override"
        assert (
            await api.patch(f"{view_url}/elements/missing", json=element_patch)
        ).status_code == 404
        saved = (await api.put(f"{view_url}/binding", json=_BINDING)).json()
        assert saved["binding_status"] == "manual" and saved["facade_view_id"] == view_id
        assert saved["decided_by"] == element["decided_by"] == changed["decided_by"]
        again = (
            await api.put(f"{view_url}/binding", json={**_BINDING, "orientation_deg": 45})
        ).json()
        assert again["id"] == saved["id"] and again["orientation_deg"] == 45
        assert (await api.get(f"{base}/bindings")).json() == [again]
        result = await api.post(
            f"{base}/views/decide", json={"view_ids": [view_id], "decision": "accept"}
        )
        assert result.status_code == 200

        await _publish(db_session, project, revision)
        after = (await api.get(url)).json()
        [new] = after["views"]
        assert new["id"] != view_id and new["status"] == "accepted"
        assert new["elements_v2"] == [element]
        [carried] = after["legend_items"]
        assert carried["job_id"] == new["job_id"] != legend["job_id"]
        assert carried["status"] == "accepted" and carried["system"] == "brick"
        assert carried["decided_at"] == cleared["decided_at"]
        [binding] = after["bindings"]
        assert binding["facade_view_id"] == new["id"] and binding["orientation_deg"] == 45
        assert binding["decided_at"] == again["decided_at"]
        assert (await api.patch(item_url, json=patch)).status_code == 404

        await _publish(db_session, project, revision, x=0.25)
        moved = (await api.get(url)).json()
        assert moved["bindings"] == [] and moved["views"][0]["status"] == "candidate"
        assert moved["views"][0]["elements_v2"][0]["source_kind"] == "matched_legend"

    async with build_api(context, settings=clean_settings(feature_flags="cad.export=true")) as api:
        hidden = (await api.get(url)).json()
        assert "legend_items" not in hidden and "bindings" not in hidden
        assert "elements_v2" not in hidden["views"][0] and "issues_v2" not in hidden["views"][0]


async def test_tenant_and_project_isolation(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    settings = clean_settings(feature_flags=_FLAGS)
    async with build_api(make_context(), settings=settings) as api:
        project, revision = await _upload(api, BROKEN_PDF)
        await _publish(db_session, project, revision)
        base = _base(project)
        result = (await api.get(f"{base}?revision_id={revision}")).json()
        view, item = result["views"][0]["id"], result["legend_items"][0]["id"]
        other, _ = await _upload(api, BROKEN_PDF)
        foreign = _base(other)
        assert (await api.get(f"{foreign}/legend?revision_id={revision}")).status_code == 404
        assert (await api.get(f"{foreign}/bindings?revision_id={revision}")).status_code == 404
        assert (
            await api.patch(f"{foreign}/legend/{item}", json={"system": "brick"})
        ).status_code == 404
        path = f"{foreign}/views/{view}"
        assert (await api.put(f"{path}/binding", json=_BINDING)).status_code == 404
        response = await api.patch(f"{path}/elements/zone-1", json={"status": "rejected"})
        assert response.status_code == 404

    stranger = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(stranger, settings=settings) as api:
        await _check_access(api, base, view, item, 404)


@pytest.mark.parametrize("exclude", ["disabled", "superseded"])
async def test_project_ignores_archived_manual_facade_but_keeps_revision_history(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    exclude: str,
) -> None:
    async with build_api(make_context(), settings=clean_settings(feature_flags=_FLAGS)) as api:
        project_id, revision = await _upload(api, BROKEN_PDF, "АР1.pdf")
        project = await db_session.get(Project, UUID(project_id))
        old = await db_session.get(DocumentRevision, UUID(revision))
        assert project is not None and old is not None
        await _publish(db_session, project_id, revision)
        base = _base(project_id)
        [view] = (await api.get(base, params={"revision_id": revision})).json()["views"]
        decision = await api.post(
            f"{base}/views/decide", json={"view_ids": [view["id"]], "decision": "accept"}
        )
        assert decision.status_code == 200
        manual = await api.put(f"{base}/views/{view['id']}/binding", json=_BINDING)
        assert manual.status_code == 200
        assert (await api.get(f"{base}/bindings")).json() == [manual.json()]
        assert len(await accepted_facades(db_session, fake_storage, project)) == 1

        if exclude == "disabled":
            doc = await db_session.get(Document, old.document_id)
            assert doc is not None
            doc.include_in_calc_override = False
        else:
            db_session.add(
                DocumentRevision(
                    document_id=old.document_id,
                    source_filename="АР1.pdf",
                    source_mime="application/pdf",
                    source_size=1,
                    source_sha256="b" * 64,
                    storage_key=f"test/{uuid4()}",
                )
            )
        await db_session.commit()
        assert (await api.get(f"{base}/bindings")).json() == []
        assert (await api.get(f"{base}/takeoff")).json()["views"] == []
        # ВОР и IFC пользуются общим сборщиком.
        assert await accepted_facades(db_session, fake_storage, project) == []
        params = {"revision_id": revision}
        assert (await api.get(f"{base}/bindings", params=params)).json() == [manual.json()]
        [historical] = (await api.get(base, params=params)).json()["views"]
        assert historical["status"] == "accepted"
