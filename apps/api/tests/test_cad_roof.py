"""Кровля в пилоте CAD (ADR-0064): блок walls.json, ведомость, решения по участкам и ВОР.

Участки синтетические, в мм вида; кадр листа - из заглушки родителя (начало 10;20 pt,
35,2778 мм на точку).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, Response
from openpyxl import load_workbook
from pydantic import ValidationError
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.api.v1 import cad_vor_collect
from app.contracts.cad_constructions import WallsDocument
from app.contracts.cad_roof import (
    CadRoofDecisionWrite,
    CadRoofSheetRead,
    CadRoofTemplatePatch,
    CadRoofTemplateRead,
    CadRoofTemplateWrite,
    WallsRoof,
)
from app.core.config import Settings
from app.domain import DocumentKind, JobStatus, Role
from app.main import create_app
from app.models import CadRoofDecision, CadRoofTemplate, Document, Project, Workspace
from app.services import cad_building3d, cad_finishes, cad_roof, cad_roof_templates, vor_fill
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof import RoofSheetKey, build_roof_sheet
from app.services.cad_roof_geometry import (
    mm_to_norm,
    norm_to_mm,
    point_in_area,
    representative_point,
)
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_constructions_api import (
    STUB,
    _ready_sheet,
    _run_walls_worker,
    _url,
    walls_settings,
    walls_tools,
)
from tests.test_cad_vor_api import _upload
from tests.test_cad_vor_import import workbook_bytes

__all__ = ["walls_tools"]

NOW = datetime(2026, 12, 24, tzinfo=UTC)
FRAME = FinishFrame(1191.0, 842.0, (10.0, 20.0), 35.2778)
KEY = RoofSheetKey(uuid.uuid4(), uuid.uuid4(), 0, 1)

ROOF_STUB = STUB.replace(
    "out = pathlib.Path(args.out)\n",
    'extra = here / "extra.json"\n'
    "if extra.exists():\n"
    '    data = json.loads(extra.read_text(encoding="utf-8"))\n'
    '    if "roof" in data:\n'
    '        doc["roof"] = data["roof"]\n'
    '    if "title" in data:\n'
    '        doc["heights"]["title"] = data["title"]\n'
    "out = pathlib.Path(args.out)\n",
)
assert ROOF_STUB != STUB

LAYERS: list[dict[str, Any]] = [
    {"work": "Пароизоляция", "material": "плёнка"},
    {"work": "Утепление", "material": "XPS", "thickness_mm": 100, "coats": 2},
    {"work": "Разуклонка", "material": "керамзит", "thickness_mm": 50, "by_slope": True},
]


def rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def area(key: str, shell: list[list[float]], m2: float, **extra: Any) -> dict[str, Any]:
    return {
        "id": key,
        "area_mm2": round(m2 * 1_000_000),
        "perimeter_mm": 30000,
        "holes_perimeter_mm": 0,
        "shell": shell,
        "holes": [],
        "low_mm": None,
        "high_mm": None,
        "other_marks_mm": [],
        "slopes_permille": [15],
        "facets": 1,
        "evidence": "slope_label",
        **extra,
    }


R1 = area("r1", rect(1000, -6000, 11000, -1000), 50.0)
R2 = area("r2", rect(12000, -6000, 16000, -1000), 20.0, source="lines")
R3 = area("r3", rect(17000, -6000, 19000, -1000), 10.0)


def block(*areas: dict[str, Any], status: str = "ok", **extra: Any) -> dict[str, Any]:
    return {
        "status": status,
        "message": "тест",
        "source": "facets",
        "areas": list(areas),
        "rejected": [{"area_mm2": 999_000_000, "reason": "мала", "shell": rect(0, -1, 1, 0)}],
        "slopes_total": 3,
        "slopes_unplaced": 0,
        "area_mm2": sum(item["area_mm2"] for item in areas),
        **extra,
    }


def template(name: str = "Кровля 1", layers: Sequence[dict[str, Any]] = LAYERS) -> Any:
    return CadRoofTemplateRead.model_validate(
        {
            "id": uuid.uuid4(),
            "project_id": KEY.project_id,
            "name": name,
            "layers": list(layers),
            "created_at": NOW,
            "updated_at": NOW,
        }
    )


def decision(
    point: tuple[float, float],
    kind: str = "accepted",
    template_id: uuid.UUID | None = None,
    of: dict[str, Any] | None = None,
) -> CadRoofDecision:
    """`of` - участок, по которому принято решение (площадь и источник на тот момент)."""
    seen = R1 if of is None else of
    norm = mm_to_norm(point, FRAME)
    return CadRoofDecision(
        x_norm=norm.x,
        y_norm=norm.y,
        decision=kind,
        area_mm2=seen["area_mm2"],
        source=seen.get("source", "facets"),
        area_kind=seen.get("kind", "roof"),
        template_id=template_id,
    )


def sheet_of(
    roof: dict[str, Any] | None,
    decisions: Sequence[CadRoofDecision] = (),
    templates: Sequence[CadRoofTemplateRead] = (),
    *,
    view_kind: str | None = None,
    frame: FinishFrame | None = FRAME,
) -> CadRoofSheetRead:
    return build_roof_sheet(
        key=KEY,
        roof=None if roof is None else WallsRoof.model_validate(roof),
        view_kind=view_kind,
        frame=frame,
        decisions=decisions,
        templates=templates,
        walls_sha256="a" * 64,
    )


def codes(sheet: CadRoofSheetRead) -> dict[str, list[str]]:
    return {warning.code: warning.area_ids for warning in sheet.warnings}


# ------------------------------------------------------------------ геометрия и контракты


@pytest.mark.parametrize(
    ("shell", "holes"),
    [
        (rect(0, 0, 10, 10), []),
        # Г-образный контур: центр габарита вне участка.
        ([[0, 0], [10, 0], [10, 1], [1, 1], [1, 10], [0, 10]], []),
        # Кольцо: центр занят отверстием.
        (rect(0, 0, 10, 10), [rect(1, 1, 9, 9)]),
        ([[0, 0], [1000, 1000], [1000, 1001], [0, 1]], []),
    ],
)
def test_representative_point_is_inside(
    shell: list[list[float]], holes: list[list[list[float]]]
) -> None:
    ring = [(x, y) for x, y in shell]
    inner = [[(x, y) for x, y in hole] for hole in holes]
    point = representative_point(ring, inner)
    assert point is not None and point_in_area(point, ring, inner)


def test_degenerate_contour_has_no_point_and_frame_round_trips() -> None:
    assert representative_point([(0, 0), (5, 0), (9, 0)], []) is None
    back = norm_to_mm(mm_to_norm((1234.0, -5678.0), FRAME), FRAME)
    assert back == pytest.approx((1234.0, -5678.0))


def _document(**extra: Any) -> dict[str, Any]:
    return {
        "schema": "quantor.cad_walls.v1",
        "generator": "cad_walls.v1.32",
        "params_version": "v1",
        "params_sha256": "a" * 64,
        "dxf_sha256": "b" * 64,
        "units": "mm",
        "heights": {
            "floor_elevation_mm": None,
            "floor_height_mm": None,
            "elevation_status": "no_data",
            "height_status": "no_data",
            "evidence": None,
            "message": None,
            "slab_thickness_mm": None,
            "slab_status": "no_data",
            "door_height_mm": None,
            "door_height_status": "no_data",
        },
        "constructions": [],
        "openings": [],
        "checks": {"warnings": []},
        **extra,
    }


def test_old_walls_json_has_no_roof() -> None:
    assert WallsDocument.model_validate(_document()).roof is None


@pytest.mark.parametrize(
    "broken",
    [
        "не объект",
        {"status": "новый"},
        {"status": "ok", "areas": [{"id": "r1"}]},
        {"status": "ok", "areas": [area("r1", [[0, 0]], 1.0)]},
        {"status": "ok", "areas": [R1, R1]},
    ],
)
def test_broken_roof_block_does_not_break_the_document(broken: object) -> None:
    roof = WallsDocument.model_validate(_document(roof=broken)).roof
    assert roof is not None and roof.status == "missing" and roof.areas == []
    assert roof.message is not None and "не читается" in roof.message


def test_write_contracts() -> None:
    with pytest.raises(ValidationError):
        CadRoofDecisionWrite(decision="excluded", template_id=uuid.uuid4(), walls_sha256="a")
    with pytest.raises(ValidationError):
        CadRoofDecisionWrite.model_validate({"decision": "accepted"})
    for refused in (
        {"decision": "excluded", "low_thickness_mm": 70},
        {"decision": "accepted", "low_thickness_mm": 0},
        {"decision": "accepted", "low_thickness_mm": 1000.1},
    ):
        with pytest.raises(ValidationError):
            CadRoofDecisionWrite.model_validate(refused | {"walls_sha256": "a"})
    for bad in (
        {"name": "x", "layers": []},
        {"name": "x", "layers": [{"work": " "}]},
        {"name": "x", "layers": [{"work": "a", "coats": 0}]},
        {"name": "x", "layers": [{"work": "a", "thickness_mm": 0}]},
        {"name": "x", "layers": [{"work": "a", "лишнее": 1}]},
        {"name": "x", "layers": [{"work": "a", "by_slope": True, "coats": 2}]},
        {"name": "x", "layers": [{"work": "a", "by_slope": True, "upstand_mm": 300}]},
        {"name": "x", "layers": [{"work": "a", "thickness_max_mm": 200}]},
        {
            "name": "x",
            "layers": [{"work": "a", "by_slope": True, "thickness_mm": 50, "thickness_max_mm": 49}],
        },
        {"name": "x", "layers": [{"work": "a", "by_slope": True}, {"work": "b", "by_slope": True}]},
        {"name": "x", "layers": [{"work": "a", "upstand_mm": 0}]},
        {"name": "x", "layers": [{"work": "a", "upstand_mm": 1500.1}]},
    ):
        with pytest.raises(ValidationError):
            CadRoofTemplateWrite.model_validate(bad)
        with pytest.raises(ValidationError):
            CadRoofTemplatePatch.model_validate(bad)
    CadRoofTemplateWrite.model_validate(
        {
            "name": "x",
            "layers": [
                {"work": "a", "by_slope": True, "thickness_mm": 50, "thickness_max_mm": 50},
                {"work": "b", "upstand_mm": 1500, "coats": 2},
            ],
        }
    )
    for field in ("name", "layers"):
        with pytest.raises(ValidationError):
            CadRoofTemplatePatch.model_validate({field: None})


# ------------------------------------------------------------------ ведомость


def test_old_file_is_not_computed_not_zero() -> None:
    sheet = sheet_of(None, [decision((2000, -2000))])
    assert sheet.status is None and sheet.areas == []
    assert sheet.accepted_m2 is None and sheet.unreviewed_m2 is None
    assert set(codes(sheet)) == {"roof_not_computed", "decision_lost"}


@pytest.mark.parametrize("status", ["not_roof", "missing"])
def test_sheet_that_is_not_a_roof_has_no_sums(status: str) -> None:
    sheet = sheet_of(block(status=status))
    assert sheet.status == status and sheet.areas == [] and sheet.accepted_m2 is None
    assert set(codes(sheet)) == ({"roof_not_computed"} if status == "missing" else set())


def test_layers_have_exact_area_and_volume() -> None:
    state = template()
    sheet = sheet_of(block(R1), [decision((2000, -2000), template_id=state.id)], [state])
    (row,) = sheet.areas
    assert row.decision == "accepted" and row.template_name == "Кровля 1"
    assert [(p.area_m2, p.volume_m3) for p in row.layers] == [
        (50.0, None),
        (100.0, pytest.approx(10.0)),  # 50 м² x 0,1 м x 2 слоя
        (50.0, None),  # по уклону объём не определён
    ]
    assert row.perimeter_m == 30.0 and sheet.accepted_m2 == 50.0
    assert sheet.unreviewed_m2 == 0.0 and sheet.excluded_m2 == 0.0
    assert set(codes(sheet)) == {"parapets_not_included"}


def test_sums_split_by_decision_and_lines_are_not_accepted_by_themselves() -> None:
    sheet = sheet_of(
        block(R1, R2, R3, status="partial"),
        [decision((2000, -2000)), decision((18000, -2000), "excluded", of=R3)],
        view_kind="roof_exit",
    )
    assert (sheet.accepted_m2, sheet.unreviewed_m2, sheet.excluded_m2) == (50.0, 20.0, 10.0)
    assert sheet.no_template_m2 == 50.0
    total = sum(row.area_m2 for row in sheet.areas)
    assert total == 80.0  # отброшенный движком участок не входит никуда
    assert codes(sheet) == {
        "roof_partial": [],
        "no_template": ["r1"],
        "lines_unreviewed": ["r2"],
        "roof_exit_sheet": [],
        "parapets_not_included": ["r1", "r2"],  # исключённый участок в объёмы не входит
    }


def test_two_decisions_on_one_area_are_a_conflict_and_not_accepted() -> None:
    sheet = sheet_of(block(R1), [decision((2000, -2000)), decision((9000, -3000))])
    (row,) = sheet.areas
    assert row.conflict and row.decision is None and row.layers == []
    assert sheet.accepted_m2 == 0.0 and sheet.unreviewed_m2 == 50.0
    assert codes(sheet)["decision_conflict"] == ["r1"]


def test_decision_outside_every_area_or_without_frame_is_lost() -> None:
    sheet = sheet_of(block(R1), [decision((18000, -2000))])
    assert sheet.lost_decisions == 1 and "decision_lost" in codes(sheet)
    sheet = sheet_of(block(R1), [decision((2000, -2000))], frame=None)
    assert sheet.lost_decisions == 1 and sheet.accepted_m2 == 0.0


def test_point_in_a_hole_does_not_belong_to_the_outer_area() -> None:
    ring = area("r1", rect(1000, -9000, 11000, -1000), 60.0, holes=[rect(3000, -6000, 8000, -3000)])
    inner = area("r2", rect(3000, -6000, 8000, -3000), 15.0)
    sheet = sheet_of(block(ring, inner), [decision((5000, -4000), "excluded", of=inner)])
    assert {row.id: row.decision for row in sheet.areas} == {"r1": None, "r2": "excluded"}


@pytest.mark.parametrize(
    ("status", "view_kind", "expected"),
    [
        (None, None, False),
        (None, "floor", False),
        (None, "roof", True),
        (None, "roof_exit", True),
        ("ok", None, True),
        ("partial", None, True),
        ("missing", None, True),
        ("not_roof", None, False),
        ("not_roof", "roof", False),
    ],
)
def test_roof_sheet_sign(status: str | None, view_kind: str | None, expected: bool) -> None:
    roof = None if status is None else block(status=status)
    assert sheet_of(roof, view_kind=view_kind).is_roof_sheet is expected


# ------------------------------------------------------------------ ВОР


def roof_objects(sheet: CadRoofSheetRead, floors: int = 1) -> vor_fill.RoofObjects:
    source = vor_fill.SheetSource(
        "Кровля · лист 1", uuid.uuid4(), 0, 1, floors=floors, revision_id=uuid.uuid4()
    )
    return vor_fill.RoofObjects(source, sheet)


def test_vor_objects_come_from_accepted_areas_and_floors_do_not_multiply() -> None:
    state = template()
    sheet = sheet_of(
        block(R1, R2, R3),
        [
            decision((2000, -2000), template_id=state.id),
            decision((18000, -2000), "excluded", of=R3),
        ],
        [state],
    )
    objects = vor_fill.build_objects([], [], [roof_objects(sheet, floors=4)])
    values = {
        obj.title: ({q.unit: q.value for q in obj.quantities}, obj.incomplete) for obj in objects
    }
    assert values == {
        # R2 не проверен: неполны все слои кровли, а не только слой без объёма.
        "Кровля: Пароизоляция, плёнка": ({"m2": 50.0}, True),
        "Кровля: Утепление, XPS, 100 мм": ({"m2": 100.0, "m3": 10.0}, True),
        "Кровля: Разуклонка, керамзит, 50 мм, по уклону": ({"m2": 50.0}, True),
    }
    assert {obj.kind for obj in objects} == {"roof"}
    keys = {obj.group_key for obj in objects}
    assert vor_fill.roof_key("Утепление", "XPS", 100) in keys
    assert all(vor_fill.is_fill_key(key) and key.startswith("roof|") for key in keys)

    warnings = " ".join(vor_fill.roof_warnings([roof_objects(sheet)]))
    assert "парапеты" in warnings and "не проверена и в объёмы не входит: 20,00 м²" in warnings
    assert "roof" not in {
        u.kind
        for u in vor_fill.unavailable_kinds(
            objects, sheets_count=1, mop_zones_count=0, roof_areas_count=3
        )
    }
    assert "roof" in {
        u.kind
        for u in vor_fill.unavailable_kinds(
            [], sheets_count=1, mop_zones_count=0, roof_areas_count=3
        )
    }


# ------------------------------------------------------------------ API


def test_routes_are_in_openapi() -> None:
    paths = create_app(clean_settings()).openapi()["paths"]
    base = "/api/v1/projects/{project_id}/cad"
    view = f"{base}/{{job_id}}/views/{{page_index}}/{{view}}/roof"
    assert set(paths[f"{base}/roof-templates"]) == {"get", "post"}
    assert set(paths[f"{base}/roof-templates/{{template_id}}"]) == {"patch", "delete"}
    assert set(paths[view]) == {"get"}
    assert set(paths[f"{view}/areas/{{area_id}}"]) == {"put", "delete"}
    assert set(paths[f"{view}/lost-decisions"]) == {"delete"}


def _templates_url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/roof-templates"


def _set_engine(tools: Path, roof: dict[str, Any] | str | None, title: str | None = None) -> None:
    data: dict[str, Any] = {}
    if roof is not None:
        data["roof"] = roof
    if title is not None:
        data["title"] = {"floors": [], "text": "План", "kind": title, "marks_mm": []}
    (tools / "extra.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


async def _roof_sheet(
    api: AsyncClient,
    session: AsyncSession,
    storage: FakeObjectStorage,
    tools: Path,
    settings: Settings,
    roof: dict[str, Any] | str | None,
    title: str | None = None,
) -> tuple[str, str, str]:
    (tools / "run_walls.py").write_text(ROOF_STUB, encoding="utf-8")
    _set_engine(tools, roof, title)
    project_id, revision_id, job_id, _walls = await _ready_sheet(api, session, storage, settings)
    return project_id, revision_id, job_id


async def _rerun(
    api: AsyncClient,
    session: AsyncSession,
    storage: FakeObjectStorage,
    settings: Settings,
    project_id: str,
    job_id: str,
) -> None:
    queued = await api.post(_url(project_id, job_id, "walls"))
    assert queued.status_code == 202, queued.text
    job = await _run_walls_worker(session, storage, settings, queued.json()["job_id"])
    assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)


async def _sha(api: AsyncClient, url: str) -> str:
    response = await api.get(url)
    assert response.status_code == 200, response.text
    return str(response.json()["walls_sha256"])


async def _put(api: AsyncClient, url: str, area_id: str, body: dict[str, Any]) -> Response:
    """Решение по ведомости, которую только что прочитали."""
    seen = {"walls_sha256": await _sha(api, url)}
    return await api.put(f"{url}/areas/{area_id}", json=body | seen)


async def _delete(api: AsyncClient, url: str, path: str) -> Response:
    return await api.delete(f"{url}/{path}", params={"walls_sha256": await _sha(api, url)})


async def test_decisions_over_the_api_survive_a_new_run(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1, R2, R3)
        )
        url = _url(project_id, job_id, "roof")
        first = (await api.get(url)).json()
        assert first["revision_id"] == revision_id and first["unreviewed_m2"] == 80.0

        templates = _templates_url(project_id)
        created = await api.post(templates, json={"name": "Кровля 1", "layers": LAYERS})
        assert created.status_code == 201, created.text
        template_id = created.json()["id"]
        taken = await api.post(templates, json={"name": "Кровля 1", "layers": LAYERS})
        assert taken.json()["detail"]["code"] == "CAD_ROOF_TEMPLATE_NAME_TAKEN"
        patched = await api.patch(f"{templates}/{template_id}", json={"name": "Кровля А"})
        assert patched.json()["name"] == "Кровля А" and len(patched.json()["layers"]) == 3
        assert [t["name"] for t in (await api.get(templates)).json()] == ["Кровля А"]

        body = {"decision": "accepted", "template_id": template_id}
        unknown = await _put(api, url, "нет", body)
        assert unknown.status_code == 404
        foreign = await _put(
            api, url, "r1", {"decision": "accepted", "template_id": str(uuid.uuid4())}
        )
        assert foreign.status_code == 404
        # Повторная запись заменяет решение, а не создаёт конфликт.
        assert (await _put(api, url, "r1", {"decision": "excluded"})).status_code == 200
        assert (await _put(api, url, "r1", body)).status_code == 200
        saved = await _put(api, url, "r3", {"decision": "accepted"})
        assert saved.status_code == 200, saved.text
        assert (saved.json()["accepted_m2"], saved.json()["no_template_m2"]) == (60.0, 10.0)
        assert len((await db_session.scalars(select(CadRoofDecision))).all()) == 2

        # Новый прогон: контур сдвинут, id другие - решения находят участки по точке.
        moved = area("r7", rect(1300, -6200, 11300, -1200), 51.0)
        _set_engine(walls_tools, block(moved, R3 | {"id": "r8"}), title="roof_exit")
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        after = (await api.get(url)).json()
        assert {a["id"]: a["decision"] for a in after["areas"]} == {
            "r7": "accepted",
            "r8": "accepted",
        }
        assert after["accepted_m2"] == 61.0 and after["lost_decisions"] == 0
        assert "roof_exit_sheet" in {w["code"] for w in after["warnings"]}

        # Участки слились: два решения на один - конфликт; одно потеряно - участка нет.
        merged = area("r9", rect(1000, -6000, 19000, -1000), 90.0)
        _set_engine(walls_tools, block(merged))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        clash = (await api.get(url)).json()
        assert clash["areas"][0]["conflict"] and clash["accepted_m2"] == 0.0
        resolved = await _put(api, url, "r9", body)
        assert resolved.json()["accepted_m2"] == 90.0
        assert not resolved.json()["areas"][0]["conflict"]

        _set_engine(walls_tools, block(R3))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        lost = (await api.get(url)).json()
        assert lost["lost_decisions"] == 1
        assert "decision_lost" in {w["code"] for w in lost["warnings"]}

        _set_engine(walls_tools, block(merged))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        assert (await api.delete(f"{templates}/{template_id}")).status_code == 204
        bare = (await api.get(url)).json()
        assert bare["no_template_m2"] == 90.0 and bare["areas"][0]["layers"] == []
        assert bare["areas"][0]["template_id"] is None

        cleared = await _delete(api, url, "areas/r9")
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["areas"][0]["decision"] is None


async def _decisions(session: AsyncSession) -> list[tuple[float, float]]:
    rows = await session.execute(select(CadRoofDecision.x_norm, CadRoofDecision.y_norm))
    return sorted((x, y) for x, y in rows.all())


async def test_lost_decisions_are_removed_only_when_roof_is_computed(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1, R2, R3)
        )
        url = _url(project_id, job_id, "roof")
        for area_id in ("r1", "r2", "r3"):
            saved = await _put(api, url, area_id, {"decision": "accepted"})
            assert saved.status_code == 200, saved.text
        stored = await _decisions(db_session)
        assert len(stored) == 3

        # Кровля не посчитана: все решения выглядят потерянными, удалять их нельзя.
        ramp_only = block(R1 | {"kind": "ramp"}, status="missing")
        for roof in (None, block(status="missing"), ramp_only, block(status="not_roof")):
            _set_engine(walls_tools, roof)
            await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
            refused = await _delete(api, url, "lost-decisions")
            assert refused.status_code == 422, refused.text
            assert refused.json()["detail"]["code"] == "VALIDATION_FAILED"
            assert await _decisions(db_session) == stored

        # Слились r1 и r2 (конфликт), участка r3 больше нет.
        merged = area("r9", rect(1000, -6000, 16000, -1000), 75.0)
        _set_engine(walls_tools, block(merged, status="partial"))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)

        async def no_frame(*_args: object, **_kwargs: object) -> None:
            return None

        with monkeypatch.context() as patched:
            patched.setattr(cad_finishes, "_sheet_frame", no_frame)
            refused = await _delete(api, url, "lost-decisions")
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "CAD_CALIBRATION_REQUIRED"
        assert await _decisions(db_session) == stored
        assert (await api.get(url)).json()["lost_decisions"] == 1

        cleaned = await _delete(api, url, "lost-decisions")
        assert cleaned.status_code == 200, cleaned.text
        body = cleaned.json()
        assert body["lost_decisions"] == 0 and body["areas"][0]["conflict"]
        assert "decision_lost" not in {w["code"] for w in body["warnings"]}
        assert len(await _decisions(db_session)) == 2


async def test_broken_block_keeps_constructions_readable(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, "мусор"
        )
        constructions = await api.get(_url(project_id, job_id, "constructions"))
        assert constructions.status_code == 200, constructions.text
        roof = (await api.get(_url(project_id, job_id, "roof"))).json()
        assert roof["status"] == "missing" and roof["accepted_m2"] is None


async def test_roof_routes_are_closed_by_flag_role_and_workspace(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    # Постановка листа сбрасывает объекты сессии: id пространства берётся заранее.
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        state = (
            await api.post(_templates_url(project_id), json={"name": "А", "layers": LAYERS})
        ).json()
    templates = _templates_url(project_id)
    item = f"{templates}/{state['id']}"
    url = _url(project_id, job_id, "roof")
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", templates, None),
        ("post", templates, {"name": "Б", "layers": LAYERS}),
        ("patch", item, {"name": "В"}),
        ("delete", item, None),
        ("get", url, None),
        ("put", f"{url}/areas/r1", {"decision": "accepted", "walls_sha256": "a"}),
        ("delete", f"{url}/areas/r1?walls_sha256=a", None),
        ("delete", f"{url}/lost-decisions?walls_sha256=a", None),
    ]
    closed_settings = walls_settings(walls_tools, tmp_path, flag=False)
    async with build_api(make_context(), settings=closed_settings) as closed:
        for method, path, body in calls:
            response = await closed.request(method, path, json=body)
            assert response.status_code == 403, path
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED", path

    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=settings) as reader:
        for method, path, body in calls:
            expected = 200 if method == "get" else 403
            response = await reader.request(method, path, json=body)
            assert response.status_code == expected, path

    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as foreign:
        for method, path, body in calls:
            assert (await foreign.request(method, path, json=body)).status_code == 404, path

    stored = (await db_session.scalars(select(CadRoofTemplate))).one()
    assert stored.name == "А"
    assert (await db_session.scalars(select(CadRoofDecision))).all() == []


async def test_vor_fill_takes_accepted_roof_and_keeps_other_objects(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1, R2)
        )
        base = f"/api/v1/projects/{project_id}/vor/fill"
        before = (await api.get(base)).json()
        others = {o["group_key"]: o["quantities"] for o in before["objects"]}
        assert not any(o["kind"] == "roof" for o in before["objects"])
        assert "roof" in {u["kind"] for u in before["unavailable"]}

        state = (
            await api.post(_templates_url(project_id), json={"name": "А", "layers": LAYERS})
        ).json()
        url = _url(project_id, job_id, "roof")
        await _put(api, url, "r1", {"decision": "accepted", "template_id": state["id"]})
        filled = (await api.get(base)).json()
        roof = [o for o in filled["objects"] if o["kind"] == "roof"]
        assert len(roof) == 3
        assert {
            o["group_key"]: o["quantities"] for o in filled["objects"] if o["kind"] != "roof"
        } == others
        assert any("не проверена" in text for text in filled["warnings"])

        rows: list[list[object]] = [
            ["Ведомость"],
            ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
            [1, "Утеплитель кровли", "м3", 10],
        ]
        document = (await _upload(api, project_id, data=workbook_bytes({"Расчет": rows}))).json()
        items = (
            await api.get(f"/api/v1/projects/{project_id}/cad/vor/{document['id']}/items")
        ).json()["items"]
        key = next(o["group_key"] for o in roof if "Утепление" in o["title"])
        vor = f"/api/v1/projects/{project_id}/cad/vor"
        suggested = (await api.get(f"{vor}/suggest", params={"group_key": key})).json()
        assert [s["item"]["name"] for s in suggested] == ["Утеплитель кровли"]
        linked = await api.put(f"{vor}/links/{key}", json={"vor_item_ids": [items[0]["id"]]})
        assert linked.status_code == 200, linked.text
        (row,) = (await api.get(base)).json()["items"]
        assert (row["status"], row["quantor_quantity"]) == ("match", 10.0)
        # R2 не проверен: связанная строка помечена неполной и на экране, и в файле.
        assert row["incomplete"] is True
        exported = (await api.post(f"{base}/export")).json()
        file = await api.get(exported["download_url"])
        sheet = load_workbook(BytesIO(file.content))["Расчет"]
        assert str(sheet.cell(row=3, column=7).value).startswith(
            "неполно (часть величин не определена). "
        )

        # Лист без плана этажа входит в ВОР только своей кровлей.
        monkeypatch.setattr(cad_building3d, "plan_problem", lambda _doc, _kind: "не план этажа")
        only_roof = (await api.get(base)).json()
        assert {o["kind"] for o in only_roof["objects"]} == {"roof"}
        assert any("вошла только кровля" in text for text in only_roof["skipped_sheets"])
        monkeypatch.undo()

        # Повторный план кровлю не прибавляет, но и не теряет молча.
        async def repeats(*_args: object) -> cad_vor_collect._Repeats:
            return cad_vor_collect._Repeats({(uuid.UUID(_rev), 0, 1): "дубль плана."}, {}, {}, [])

        monkeypatch.setattr(cad_vor_collect, "_repeated_plans", repeats)
        repeated = (await api.get(base)).json()
        assert repeated["objects"] == []
        assert any("Принятая кровля" in text for text in repeated["skipped_sheets"])


# ------------------------------------------------------------------ устаревшее решение


@pytest.mark.parametrize(
    ("seen_m2", "seen_source", "outdated"),
    [
        (50.0, "facets", False),
        (49.1, "facets", False),  # +1,8 %
        (51.0, "facets", False),  # -1,96 %
        (48.9, "facets", True),  # +2,25 %
        (52.0, "facets", True),  # -3,8 %
        (50.0, "lines", True),
    ],
)
@pytest.mark.parametrize("kind", ["accepted", "excluded"])
def test_decision_does_not_survive_a_changed_contour(
    seen_m2: float, seen_source: str, outdated: bool, kind: str
) -> None:
    state = template()
    template_id = state.id if kind == "accepted" else None
    seen = area("r1", rect(1000, -6000, 11000, -1000), seen_m2, source=seen_source)
    sheet = sheet_of(block(R1), [decision((2000, -2000), kind, template_id, of=seen)], [state])
    (row,) = sheet.areas
    if not outdated:
        assert (row.decision, row.outdated_m2, row.previous_template_id) == (kind, None, None)
        assert "decision_outdated" not in codes(sheet)
        return
    assert row.decision is None and row.layers == [] and row.template_id is None
    assert (row.outdated_m2, row.previous_template_id) == (seen_m2, template_id)
    assert codes(sheet)["decision_outdated"] == ["r1"]
    assert (sheet.accepted_m2, sheet.excluded_m2, sheet.unreviewed_m2) == (0.0, 0.0, 50.0)


def test_outdated_lines_area_is_unreviewed_lines_again() -> None:
    seen = area("r2", rect(12000, -6000, 16000, -1000), 30.0, source="lines")
    sheet = sheet_of(block(R2), [decision((14000, -2000), of=seen)])
    assert codes(sheet)["lines_unreviewed"] == ["r2"]


async def test_new_run_outdates_decision_and_a_new_one_replaces_it(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        url = _url(project_id, job_id, "roof")
        state = (
            await api.post(_templates_url(project_id), json={"name": "А", "layers": LAYERS})
        ).json()
        body = {"decision": "accepted", "template_id": state["id"]}
        assert (await _put(api, url, "r1", body)).status_code == 200

        # Площадь участка выросла: прежнее «принят» на новый контур не переносится.
        grown = area("r1", rect(1000, -7000, 11000, -1000), 60.0)
        _set_engine(walls_tools, block(grown))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        after = (await api.get(url)).json()
        (row,) = after["areas"]
        assert (row["decision"], row["outdated_m2"]) == (None, 50.0)
        assert row["previous_template_id"] == state["id"]
        assert (after["accepted_m2"], after["unreviewed_m2"]) == (0.0, 60.0)
        assert "decision_outdated" in {w["code"] for w in after["warnings"]}

        again = (await _put(api, url, "r1", body)).json()
        assert again["accepted_m2"] == 60.0 and again["areas"][0]["outdated_m2"] is None
        stored = (await db_session.scalars(select(CadRoofDecision))).all()
        assert [(d.area_mm2, d.source) for d in stored] == [(60_000_000, "facets")]

        # Тот же контур, но теперь по линиям.
        _set_engine(walls_tools, block(grown | {"source": "lines"}))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        (row,) = (await api.get(url)).json()["areas"]
        assert (row["decision"], row["outdated_m2"]) == (None, 60.0)
        assert (await _delete(api, url, "areas/r1")).status_code == 200
        assert (await db_session.scalars(select(CadRoofDecision))).all() == []


async def test_write_by_an_old_fingerprint_is_refused(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1, R3)
        )
        url = _url(project_id, job_id, "roof")
        assert (await _put(api, url, "r1", {"decision": "accepted"})).status_code == 200
        old = await _sha(api, url)
        stored = await _decisions(db_session)

        _set_engine(walls_tools, block(R3))
        await _rerun(api, db_session, fake_storage, settings, project_id, job_id)
        assert await _sha(api, url) != old
        accept = {"decision": "excluded", "walls_sha256": old}
        seen = {"walls_sha256": old}
        for response in (
            await api.put(f"{url}/areas/r3", json=accept),
            # Участка уже нет: всё равно «обновился», а не «не найден».
            await api.put(f"{url}/areas/r1", json=accept),
            await api.delete(f"{url}/areas/r3", params=seen),
            await api.delete(f"{url}/lost-decisions", params=seen),
        ):
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "CAD_ROOF_OUTDATED"
        assert await _decisions(db_session) == stored
        # Без отпечатка запись не принимается вовсе.
        assert (await api.delete(f"{url}/areas/r3")).status_code == 422
        assert (await api.delete(f"{url}/lost-decisions")).status_code == 422


# ------------------------------------------------------------------ блокировка


async def test_storage_is_not_read_under_the_roof_lock(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1, R3)
        )
        url = _url(project_id, job_id, "roof")
        seen = {"walls_sha256": await _sha(api, url)}

        events: list[str] = []
        read, lock = fake_storage.iter_stream, cad_roof_templates.lock_roof

        def logged_read(key: str, **kwargs: Any) -> Any:
            events.append("storage")
            return read(key, **kwargs)

        async def logged_lock(session: AsyncSession, project: uuid.UUID) -> None:
            events.append("lock")
            await lock(session, project)

        monkeypatch.setattr(fake_storage, "iter_stream", logged_read)
        monkeypatch.setattr(cad_roof_templates, "lock_roof", logged_lock)
        for method, path, body in (
            ("put", f"{url}/areas/r1", {"decision": "accepted", **seen}),
            ("delete", f"{url}/areas/r1?walls_sha256={seen['walls_sha256']}", None),
            ("delete", f"{url}/lost-decisions?walls_sha256={seen['walls_sha256']}", None),
        ):
            events.clear()
            response = await api.request(method, path, json=body)
            assert response.status_code == 200, response.text
            assert "storage" in events, path
            assert events[events.index("lock") :] == ["lock"], (path, events)


async def test_decision_does_not_hold_the_project_row(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Пока пишется решение, проект правят и на него ссылаются новые строки."""
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        url = _url(project_id, job_id, "roof")
        body = {"decision": "accepted", "walls_sha256": await _sha(api, url)}
        await db_session.commit()

        locked, release = asyncio.Event(), asyncio.Event()
        load = cad_roof.load_decisions

        async def paused(session: AsyncSession, key: RoofSheetKey) -> list[CadRoofDecision]:
            if not locked.is_set():
                locked.set()
                await release.wait()
            return await load(session, key)

        monkeypatch.setattr(cad_roof, "load_decisions", paused)
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        writing = asyncio.create_task(api.put(f"{url}/areas/r1", json=body))
        try:
            await asyncio.wait_for(locked.wait(), 5)
            async with factory() as other:
                await other.execute(text("set local lock_timeout = '2s'"))
                await other.execute(
                    update(Project).where(Project.id == uuid.UUID(project_id)).values(name="Новое")
                )
                other.add(
                    Document(
                        project_id=uuid.UUID(project_id),
                        display_name="АР.pdf",
                        document_kind=DocumentKind.PDF,
                    )
                )
                await other.commit()
        finally:
            release.set()
            response = await asyncio.wait_for(writing, 5)
        assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "action", ["create", "rename", "layers", "delete", "decide", "clear", "lost"]
)
async def test_roof_writes_wait_for_each_other(
    action: str,
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        url = _url(project_id, job_id, "roof")
        templates = _templates_url(project_id)
        state = (await api.post(templates, json={"name": "А", "layers": LAYERS})).json()
        item = f"{templates}/{state['id']}"
        sha = await _sha(api, url)
        await db_session.commit()
        calls: dict[str, tuple[str, str, dict[str, Any] | None]] = {
            "create": ("post", templates, {"name": "Б", "layers": LAYERS}),
            "rename": ("patch", item, {"name": "В"}),
            "layers": ("patch", item, {"layers": LAYERS[:1]}),
            "delete": ("delete", item, None),
            "decide": ("put", f"{url}/areas/r1", {"decision": "excluded", "walls_sha256": sha}),
            "clear": ("delete", f"{url}/areas/r1?walls_sha256={sha}", None),
            "lost": ("delete", f"{url}/lost-decisions?walls_sha256={sha}", None),
        }
        method, path, body = calls[action]
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as other:
            await cad_roof_templates.lock_roof(other, uuid.UUID(project_id))
            writing = asyncio.create_task(api.request(method, path, json=body))
            try:
                done, _ = await asyncio.wait({writing}, timeout=1)
                assert not done, "запись не ждёт блокировку кровли"
            finally:
                await other.commit()
                response = await asyncio.wait_for(writing, 5)
        assert response.status_code in (200, 201, 204), response.text


async def test_template_deleted_while_the_decision_waits_is_not_found(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        url = _url(project_id, job_id, "roof")
        state = (
            await api.post(_templates_url(project_id), json={"name": "А", "layers": LAYERS})
        ).json()
        body = {
            "decision": "accepted",
            "template_id": state["id"],
            "walls_sha256": await _sha(api, url),
        }
        await db_session.commit()
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as other:
            await cad_roof_templates.lock_roof(other, uuid.UUID(project_id))
            writing = asyncio.create_task(api.put(f"{url}/areas/r1", json=body))
            try:
                done, _ = await asyncio.wait({writing}, timeout=1)
                assert not done
                row = await other.get(CadRoofTemplate, uuid.UUID(state["id"]))
                assert row is not None
                await other.delete(row)
            finally:
                await other.commit()
                response = await asyncio.wait_for(writing, 5)
        assert response.status_code == 404, response.text
        await db_session.rollback()
        assert (await db_session.scalars(select(CadRoofDecision))).all() == []


@pytest.mark.parametrize("method", ["patch", "delete"])
async def test_template_deleted_while_its_change_waits_is_not_found(
    method: str,
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, _job = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(R1)
        )
        templates = _templates_url(project_id)
        state = (await api.post(templates, json={"name": "А", "layers": LAYERS})).json()
        body = {"layers": LAYERS[:1]} if method == "patch" else None
        await db_session.commit()
        factory = async_sessionmaker(db_engine, expire_on_commit=False)
        async with factory() as other:
            await cad_roof_templates.lock_roof(other, uuid.UUID(project_id))
            writing = asyncio.create_task(
                api.request(method, f"{templates}/{state['id']}", json=body)
            )
            try:
                done, _ = await asyncio.wait({writing}, timeout=1)
                assert not done
                row = await other.get(CadRoofTemplate, uuid.UUID(state["id"]))
                assert row is not None
                await other.delete(row)
            finally:
                await other.commit()
                response = await asyncio.wait_for(writing, 5)
        assert response.status_code == 404, response.text
        await db_session.rollback()


# ------------------------------------------------------------------ неполнота и повтор плана


def _accepted(area_json: dict[str, Any], state: Any, point: tuple[float, float]) -> CadRoofDecision:
    return decision(point, template_id=state.id, of=area_json)


@pytest.mark.parametrize(
    "trouble",
    ["unreviewed", "no_template", "conflict", "lost", "outdated", "partial", "missing", "old"],
)
def test_any_trouble_on_a_roof_sheet_marks_all_roof_objects(trouble: str) -> None:
    state = template("А", LAYERS[:1])
    good = sheet_of(block(R1), [_accepted(R1, state, (2000, -2000))], [state])
    (clean,) = vor_fill.build_objects([], [], [roof_objects(good)])
    assert clean.incomplete is False

    bare = sheet_of(block(R3), [decision((18000, -2000), of=R3)])
    other = {
        "unreviewed": sheet_of(block(R3)),
        "no_template": bare,
        "conflict": sheet_of(
            block(R3), [decision((18000, -2000), of=R3), decision((18500, -3000), of=R3)]
        ),
        "lost": sheet_of(block(status="ok"), [decision((2000, -2000))]),
        "outdated": sheet_of(block(R3), [decision((18000, -2000), "excluded", of=R1)]),
        "partial": sheet_of(block(status="partial")),
        "missing": sheet_of(block(status="missing")),
        "old": sheet_of(None),
    }[trouble]
    (marked,) = vor_fill.build_objects([], [], [roof_objects(good), roof_objects(other)])
    assert marked.incomplete is True
    assert [(q.unit, q.value) for q in marked.quantities] == [("m2", 50.0)]


def test_by_slope_layer_is_not_added_to_the_flat_one() -> None:
    flat = {"work": "Стяжка", "thickness_mm": 50}
    state = template("А", [flat, flat | {"by_slope": True}])
    sheet = sheet_of(block(R1), [_accepted(R1, state, (2000, -2000))], [state])
    objects = vor_fill.build_objects([], [], [roof_objects(sheet)])
    assert [(o.title, [(q.unit, q.value) for q in o.quantities]) for o in objects] == [
        ("Кровля: Стяжка, 50 мм", [("m2", 50.0), ("m3", 2.5)]),
        ("Кровля: Стяжка, 50 мм, по уклону", [("m2", 50.0)]),
    ]
    assert objects[0].group_key == vor_fill.roof_key("Стяжка", None, 50)
    assert objects[1].group_key != objects[0].group_key


@pytest.mark.parametrize(
    ("m2", "marks", "repeated"),
    [
        (50.0, (99000, 99200), True),
        (50.4, (99000, 99200), True),
        (51.0, (99000, 99200), False),
        (50.0, (99000, 99300), False),
        (50.0, (None, None), False),
    ],
)
def test_the_same_area_accepted_on_two_sheets_is_reported(
    m2: float, marks: tuple[int | None, int | None], repeated: bool
) -> None:
    def roof(label: str, size: float, low: int | None, high: int | None) -> vor_fill.RoofObjects:
        item = area("r1", rect(1000, -6000, 11000, -1000), size, low_mm=low, high_mm=high)
        sheet = sheet_of(block(item), [decision((2000, -2000), of=item)])
        source = vor_fill.SheetSource(label, uuid.uuid4(), 0, 1, revision_id=uuid.uuid4())
        return vor_fill.RoofObjects(source, sheet)

    first_marks = (None, None) if marks == (None, None) else (99000, 99200)
    roofs = [roof("лист 1", 50.0, *first_marks), roof("лист 2", m2, *marks)]
    text_found = [w for w in vor_fill.roof_warnings(roofs) if "дважды" in w]
    expected = "Кровля: возможно, один участок принят дважды — листы лист 1 и лист 2: 50,00 м²."
    assert text_found == ([expected] if repeated else [])
    # Два одинаковых участка одного листа повтором плана не считаются.
    assert not any("дважды" in w for w in vor_fill.roof_warnings(roofs[:1]))


# ------------------------------------------------------------------ Э3: уклон, завод, рампы

SLOPE = {"work": "Разуклонка", "thickness_mm": 50, "by_slope": True}
CONFLICT_MARKS = "подписанный уклон не сходится с отметками, объём посчитан по отметкам"
CONFLICT_LABELS = "подписи уклона противоречат друг другу"
CONFLICT_ANY = "подписанный уклон не сходится с поверхностью кровли"
CARPET = {"work": "Ковёр", "thickness_mm": 5, "coats": 2, "upstand_mm": 300}
RISE = {
    "status": "ok",
    "reason": None,
    "volume_mm3": 8_000_000_000,
    "mean_mm": 80.0,
    "max_mm": 160,
    "residual_mm": 3,
    "drains": 2,
}
# 100 м² в плане, граница 40 м.
BIG = area("b1", rect(1000, -11000, 11000, -1000), 100.0, perimeter_mm=40000)
# Рампа 40 м² в плане, 41 м² по наклонной поверхности, граница 28 м и отверстие 2 м.
RAMP = area(
    "p1",
    rect(12000, -11000, 16000, -1000),
    40.0,
    kind="ramp",
    slope_area_mm2=41_000_000,
    perimeter_mm=28000,
    holes_perimeter_mm=2000,
    slopes_permille=[150],
)
IN_BIG = (2000.0, -2000.0)
IN_RAMP = (13000.0, -2000.0)


def layers_of(item: dict[str, Any], *layers: dict[str, Any]) -> CadRoofSheetRead:
    """Ведомость одного принятого участка с этим составом."""
    state = template("А", layers)
    point = IN_RAMP if item.get("kind") == "ramp" else IN_BIG
    return sheet_of(block(item), [_accepted(item, state, point)], [state])


def test_slope_layer_is_the_least_thickness_plus_the_rise() -> None:
    sheet = layers_of(BIG | {"rise": RISE}, SLOPE)
    (row,) = sheet.areas
    (layer,) = row.layers
    # 100 м² x 0,05 м + 8 м³
    assert (layer.area_m2, layer.volume_m3) == (100.0, pytest.approx(13.0))
    assert layer.volume_reason is None and layer.upstand_area_m2 is None
    assert row.rise is not None
    assert (row.rise.volume_m3, row.rise.mean_mm, row.rise.max_mm) == (8.0, 80.0, 160)
    (obj,) = vor_fill.build_objects([], [], [roof_objects(sheet)])
    assert {q.unit: q.value for q in obj.quantities} == {"m2": 100.0, "m3": 13.0}
    assert not obj.incomplete and obj.note is None


@pytest.mark.parametrize(
    ("rise", "layer", "reason"),
    [
        (RISE | {"status": "partial", "volume_mm3": None}, SLOPE, "rise_missing"),
        ({"status": "missing", "reason": "undetermined"}, SLOPE, "rise_missing"),
        (RISE | {"volume_mm3": None}, SLOPE, "rise_missing"),
        ("мусор", SLOPE, "rise_missing"),  # битый подъём не роняет площадь участка
        (None, SLOPE, "rise_not_computed"),
        (RISE, SLOPE | {"thickness_mm": None}, "no_thickness"),
        # Состав, сохранённый до запрета, читается; объём не определён.
        (RISE, SLOPE | {"coats": 2}, "slope_coats"),
        (RISE, {"work": "Плёнка"}, "no_thickness"),
    ],
)
def test_undefined_volume_has_a_reason_and_is_not_zero(
    rise: object, layer: dict[str, Any], reason: str
) -> None:
    sheet = layers_of(BIG | {"rise": rise}, layer)
    (part,) = sheet.areas[0].layers
    assert part.volume_m3 is None and part.volume_reason == reason
    assert sheet.accepted_m2 == 100.0
    (obj,) = vor_fill.build_objects([], [], [roof_objects(sheet)])
    assert [q.unit for q in obj.quantities] == ["m2"]
    assert obj.incomplete is bool(layer.get("by_slope"))


@pytest.mark.parametrize("reason", ["residual,step", "новая причина", None])
def test_assumed_rise_is_counted_and_named(reason: str | None) -> None:
    assumed = BIG | {"rise": RISE | {"status": "partial", "reason": reason}}
    sheet = layers_of(assumed, SLOPE, {"work": "Плёнка"})
    (row,) = sheet.areas
    assert row.rise is not None and row.rise.reason == reason
    assert (row.layers[0].volume_m3, row.layers[0].volume_reason) == (pytest.approx(13.0), None)
    assert codes(sheet)["rise_assumed"] == ["b1"]

    sure = layers_of(BIG | {"rise": RISE}, SLOPE)
    assert "rise_assumed" not in codes(sure)
    objects = {
        o.title: o
        for o in vor_fill.build_objects(
            [], [], [roof_objects(sheet), roof_objects(sheet), roof_objects(sure)]
        )
    }
    slope = objects["Кровля: Разуклонка, 50 мм, по уклону"]
    assert {q.unit: q.value for q in slope.quantities} == {"m2": 300.0, "m3": 39.0}
    assert not slope.incomplete
    # Два листа по участку с допущением; лист с надёжным подъёмом не считается.
    assert slope.note == "подъём с допущением: 2 участка"
    assert objects["Кровля: Плёнка"].note is None
    assert slope.group_key == vor_fill.roof_key("Разуклонка", None, 50, True)


def test_assumed_rise_warning_skips_excluded_areas_and_undefined_numbers() -> None:
    assumed = BIG | {"rise": RISE | {"status": "partial", "reason": "step"}}
    assert codes(sheet_of(block(assumed)))["rise_assumed"] == ["b1"]
    excluded = sheet_of(block(assumed), [decision(IN_BIG, "excluded", of=BIG)])
    assert "rise_assumed" not in codes(excluded)
    for rise in (RISE | {"status": "partial", "volume_mm3": None}, {"status": "missing"}):
        assert "rise_assumed" not in codes(sheet_of(block(BIG | {"rise": rise})))
    # Состав без слоя по уклону: подъём в объём не входит, пояснения нет.
    (obj,) = vor_fill.build_objects([], [], [roof_objects(layers_of(assumed, {"work": "Плёнка"}))])
    assert obj.note is None


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (1, "1 участок"),
        (3, "3 участка"),
        (5, "5 участков"),
        (11, "11 участков"),
        (12, "12 участков"),
        (21, "21 участок"),
    ],
)
def test_areas_count_in_words(count: int, expected: str) -> None:
    assert vor_fill._areas_count(count) == expected


def _v135_area(number: int, x0: float, rise: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """Участок со всеми ключами записи движка v1.35: 10 x 10 м."""
    return {
        "id": f"r{number}",
        "area_mm2": 100_000_000,
        "perimeter_mm": 40000,
        "holes_perimeter_mm": 0,
        "shell": rect(x0, -11000, x0 + 10000, -1000),
        "holes": [],
        "low_mm": 3000,
        "high_mm": 3160,
        "other_marks_mm": [],
        "evidence": "slope_label",
        "slopes_permille": [15, 20],
        "facets": 4,
        "source": "facets",
        "kind": "roof",
        "rise": {
            "status": "ok",
            "reason": None,
            "volume_mm3": 8_000_000_000,
            "mean_mm": 80.0,
            "max_mm": 160,
            "residual_mm": 4,
            "drains": 1,
            "label_conflicts": 0,
            "basis": "marks",
        }
        | rise,
        "slope_area_mm2": 100_000_000,
        **extra,
    }


NO_NUMBERS = {"volume_mm3": None, "mean_mm": None, "max_mm": None, "residual_mm": None}


def test_roof_block_in_the_form_of_the_engine_v135() -> None:
    """Раздел 47.2 контракта движка: надёжный, с допущением, не определённый подъём и рампа."""
    ramp_rise = {"status": "missing", "reason": "ramp", "drains": 0, "basis": None} | NO_NUMBERS
    raw: dict[str, Any] = {
        "status": "partial",
        "message": "подписей уклона вне найденных участков: 1 из 9 — часть кровли, возможно, нет",
        "source": "facets",
        "areas": [
            _v135_area(1, 0, {}),
            _v135_area(
                2,
                10500,
                {
                    "status": "partial",
                    "reason": "residual,assumed_levels",
                    "residual_mm": 45,
                    "label_conflicts": 2,
                    "basis": "mixed",
                },
            ),
            _v135_area(
                3,
                21000,
                {"status": "missing", "reason": "undetermined", "basis": "labels"} | NO_NUMBERS,
            ),
            _v135_area(
                4,
                31500,
                ramp_rise,
                kind="ramp",
                slopes_permille=[150],
                slope_area_mm2=101_118_742,
            ),
        ],
        "rejected": [{"area_mm2": 900_000, "reason": "ramp", "shell": rect(0, 0, 900, 1000)}],
        "slopes_total": 9,
        "slopes_unplaced": 1,
        "slopes_outside_view": 0,
        "area_mm2": 300_000_000,
        "ramps_area_mm2": 100_000_000,
    }
    roof = WallsDocument.model_validate(_document(roof=raw)).roof
    assert roof is not None and (roof.status, roof.message) == ("partial", raw["message"])
    # Ничего из блока не теряется молча.
    assert roof.model_dump(mode="json", exclude={"areas": True}) == {
        key: value for key, value in raw.items() if key != "areas"
    }
    for area_read, source in zip(roof.areas, raw["areas"], strict=True):
        assert area_read.model_dump(mode="json") == source

    state = template("А", [SLOPE])
    points = [(x + 5000.0, -5000.0) for x in (0, 10500, 21000, 31500)]
    rows = [_accepted(a, state, p) for a, p in zip(raw["areas"], points, strict=True)]
    sheet = sheet_of(raw, rows, [state])
    assert [(a.layers[0].volume_m3, a.layers[0].volume_reason) for a in sheet.areas] == [
        (pytest.approx(13.0), None),
        (pytest.approx(13.0), None),
        (None, "rise_missing"),
        (None, "ramp"),
    ]
    assert codes(sheet) == {
        "roof_partial": [],
        "parapets_not_included": ["r1", "r2", "r3", "r4"],
        "rise_assumed": ["r2"],
        "slope_labels_conflict": ["r2"],
    }
    assert sheet.accepted_m2 == 300.0
    assert sheet.ramps is not None and sheet.ramps.accepted_m2 == pytest.approx(101.118742)
    objects = {o.title: o for o in vor_fill.build_objects([], [], [roof_objects(sheet)])}
    slope = objects["Кровля: Разуклонка, 50 мм, по уклону"]
    assert {q.unit: q.value for q in slope.quantities} == {"m2": 300.0, "m3": 26.0}
    assert slope.incomplete and slope.note == "подъём с допущением: 1 участок"


def test_sheet_of_ramps_only_is_computed() -> None:
    """Лист из одних рамп движок отдаёт как `ok` с нулевой площадью кровли."""
    state = template("А", [{"work": "Стяжка"}])
    raw = block(RAMP, area_mm2=0, ramps_area_mm2=40_000_000)
    sheet = sheet_of(raw, [_accepted(RAMP, state, IN_RAMP)], [state])
    assert (sheet.accepted_m2, sheet.unreviewed_m2) == (0.0, 0.0)
    assert set(codes(sheet)) == {"parapets_not_included"}
    objects = roof_objects(sheet)
    assert not vor_fill.roof_incomplete([objects])
    (row,) = vor_fill.build_objects([], [], [objects])
    assert (row.title, row.incomplete) == ("Рампа: Стяжка", False)
    assert "не посчитана" not in " ".join(vor_fill.roof_warnings([objects]))


def test_ramps_stay_when_the_roof_of_the_sheet_is_missing() -> None:
    """Кровля на листе есть, но не посчитана: рампы считаются, строки неполны."""
    state = template("А", [{"work": "Стяжка"}])
    raw = block(RAMP, status="missing", area_mm2=0, ramps_area_mm2=40_000_000)
    sheet = sheet_of(raw, [_accepted(RAMP, state, IN_RAMP)], [state])
    assert sheet.accepted_m2 is None and sheet.ramps is not None
    assert (sheet.ramps.accepted_m2, sheet.lost_decisions) == (41.0, 0)
    assert "roof_not_computed" in codes(sheet)
    assert vor_fill.roof_incomplete([roof_objects(sheet)])
    assert sheet_of(block(R1, status="missing")).areas == []


@pytest.mark.parametrize(("limit", "over"), [(209, True), (210, False), (None, False)])
def test_thickness_over_the_limit_is_a_warning_and_the_volume_is_kept(
    limit: int | None, over: bool
) -> None:
    # Наибольшая толщина: 50 + 160 = 210 мм.
    sheet = layers_of(BIG | {"rise": RISE}, SLOPE | {"thickness_max_mm": limit})
    assert codes(sheet).get("slope_over_limit") == (["b1"] if over else None)
    assert sheet.areas[0].layers[0].volume_m3 == pytest.approx(13.0)
    text_found = [w for w in vor_fill.roof_warnings([roof_objects(sheet)]) if "предела" in w]
    assert len(text_found) == int(over)


def test_upstand_goes_to_the_same_row_and_is_named() -> None:
    sheet = layers_of(BIG, CARPET, {"work": "Плёнка"})
    carpet, film = sheet.areas[0].layers
    # План: 100 x 2 = 200 м², 1 м³. Завод: 40 м x 0,3 м x 2 = 24 м², x 0,005 = 0,12 м³.
    assert (carpet.area_m2, carpet.volume_m3) == (200.0, pytest.approx(1.0))
    assert carpet.upstand_area_m2 == pytest.approx(24.0)
    assert carpet.upstand_volume_m3 == pytest.approx(0.12)
    assert film.upstand_area_m2 is None and film.upstand_volume_m3 is None
    assert "parapets_not_included" not in codes(sheet)

    objects = {o.title: o for o in vor_fill.build_objects([], [], [roof_objects(sheet)] * 2)}
    row = objects["Кровля: Ковёр, 5 мм"]
    assert {q.unit: q.value for q in row.quantities} == {"m2": 448.0, "m3": 2.24}
    assert row.note == "в т. ч. завод 300 мм — из состава, по всей границе участка: 48,00 м²"
    assert objects["Кровля: Плёнка"].note is None
    # Высота завода ключ не меняет: связь со строкой ВОР остаётся.
    assert row.group_key == vor_fill.roof_key("Ковёр", None, 5)
    warnings = " ".join(vor_fill.roof_warnings([roof_objects(sheet)]))
    assert "по всей границе участка" in warnings and "не задан" not in warnings


def test_upstand_without_thickness_has_area_only() -> None:
    (part,) = layers_of(BIG, {"work": "Плёнка", "upstand_mm": 150}).areas[0].layers
    assert part.upstand_area_m2 == pytest.approx(6.0)  # 40 м x 0,15 м
    assert part.upstand_volume_m3 is None and part.volume_m3 is None


def test_ramp_is_counted_by_the_slope_and_apart_from_the_roof() -> None:
    state = template("А", [{"work": "Стяжка", "thickness_mm": 100}, CARPET])
    sheet = sheet_of(
        block(BIG, RAMP, ramps_area_mm2=40_000_000),
        [_accepted(BIG, state, IN_BIG), _accepted(RAMP, state, IN_RAMP)],
        [state],
    )
    assert (sheet.accepted_m2, sheet.unreviewed_m2) == (100.0, 0.0)
    assert sheet.ramps is not None and sheet.ramps.accepted_m2 == 41.0
    ramp = sheet.areas[1]
    assert (ramp.kind, ramp.area_m2, ramp.slope_area_m2) == ("ramp", 40.0, 41.0)
    assert ramp.layers[0].volume_m3 == pytest.approx(4.1)
    # (28 + 2) м x 0,3 м x 2 слоя
    assert ramp.layers[1].upstand_area_m2 == pytest.approx(18.0)
    objects = {
        o.title: {q.unit: q.value for q in o.quantities}
        for o in vor_fill.build_objects([], [], [roof_objects(sheet)])
    }
    assert objects == {
        "Кровля: Стяжка, 100 мм": {"m2": 100.0, "m3": 10.0},
        "Кровля: Ковёр, 5 мм": {"m2": 224.0, "m3": 1.12},
        "Рампа: Стяжка, 100 мм": {"m2": 41.0, "m3": 4.1},
        "Рампа: Ковёр, 5 мм": {"m2": 100.0, "m3": 0.5},
    }


def test_sheet_with_a_ramp_only_is_not_empty() -> None:
    unreviewed = sheet_of(block(RAMP))
    assert unreviewed.accepted_m2 == 0.0 and unreviewed.unreviewed_m2 == 0.0
    assert unreviewed.ramps is not None and unreviewed.ramps.unreviewed_m2 == 41.0
    assert vor_fill.roof_incomplete([roof_objects(unreviewed)])
    assert "Рампы не проверены и в объёмы не входят: 41,00 м²." in vor_fill.roof_warnings(
        [roof_objects(unreviewed)]
    )
    accepted = layers_of(RAMP, {"work": "Стяжка"})
    assert roof_objects(accepted).accepted_m2 == 41.0
    assert not vor_fill.roof_incomplete([roof_objects(accepted)])
    bare = sheet_of(block(RAMP), [decision(IN_RAMP, of=RAMP)])
    assert codes(bare)["no_template"] == ["p1"]
    assert vor_fill.roof_incomplete([roof_objects(bare)])


@pytest.mark.parametrize(
    ("extra", "basis", "conflict"),
    [
        ({}, None, None),
        ({"basis": "labels", "label_conflicts": 0}, "labels", None),
        ({"basis": "marks", "label_conflicts": 2}, "marks", CONFLICT_MARKS),
        ({"basis": "mixed", "label_conflicts": 1}, "mixed", CONFLICT_MARKS),
        ({"basis": "labels", "label_conflicts": 1}, "labels", CONFLICT_LABELS),
        ({"label_conflicts": 1}, None, CONFLICT_ANY),
    ],
)
def test_basis_and_label_conflicts_keep_the_volume(
    extra: dict[str, Any], basis: str | None, conflict: str | None
) -> None:
    sheet = layers_of(BIG | {"rise": RISE | extra}, SLOPE)
    (row,) = sheet.areas
    assert row.rise is not None and row.rise.basis == basis
    assert codes(sheet).get("slope_labels_conflict") == (["b1"] if conflict else None)
    assert row.layers[0].volume_m3 == pytest.approx(13.0)
    found = [w for w in vor_fill.roof_warnings([roof_objects(sheet)]) if "подпис" in w]
    assert found == ([f"Кровля: {conflict}. Листы: Кровля · лист 1."] if conflict else [])
    excluded = sheet_of(block(BIG | {"rise": RISE | extra}), [decision(IN_BIG, "excluded", of=BIG)])
    assert "slope_labels_conflict" not in codes(excluded)


def test_conflict_text_of_a_sheet_with_different_bases_is_neutral() -> None:
    def disputed(item: dict[str, Any], basis: str) -> dict[str, Any]:
        return item | {"rise": RISE | {"basis": basis, "label_conflicts": 1}}

    mixed = sheet_of(block(disputed(R1, "marks"), disputed(R3, "labels")))
    marks = sheet_of(block(disputed(R1, "marks"), disputed(R3, "mixed")))
    found = [
        w
        for w in vor_fill.roof_warnings([roof_objects(s) for s in (mixed, marks, marks)])
        if "подпис" in w
    ]
    label = "Кровля · лист 1"
    assert found == [
        f"Кровля: {CONFLICT_ANY}. Листы: {label}.",
        f"Кровля: {CONFLICT_MARKS}. Листы: {label}; {label}.",
    ]


def test_two_slope_layers_of_a_stored_template_are_not_counted_twice() -> None:
    limited = SLOPE | {"thickness_max_mm": 60}
    sheet = _low(BIG | {"rise": RISE}, 70, limited, SLOPE | {"work": "Керамзит"})
    (row,) = sheet.areas
    assert [(p.volume_m3, p.volume_reason) for p in row.layers] == [(None, "slope_layers")] * 2
    assert [(p.thickness_mm, p.thickness_by_area) for p in row.layers] == [(50, False)] * 2
    assert "slope_over_limit" not in codes(sheet)
    objects = vor_fill.build_objects([], [], [roof_objects(sheet)])
    assert [[q.unit for q in o.quantities] for o in objects] == [["m2"], ["m2"]]
    assert all(o.incomplete and o.note is None for o in objects)


def test_roof_that_became_a_ramp_needs_a_new_decision() -> None:
    state = template("А", [SLOPE])
    ramp = BIG | {"kind": "ramp"}
    became_ramp = sheet_of(block(ramp), [_accepted(BIG, state, IN_BIG)], [state])
    became_roof = sheet_of(block(BIG), [_accepted(ramp, state, IN_BIG)], [state])
    for sheet in (became_ramp, became_roof):
        (row,) = sheet.areas
        assert (row.decision, row.outdated_m2) == (None, 100.0)
        assert row.previous_template_id == state.id
        assert codes(sheet)["decision_outdated"] == ["b1"]
    assert became_ramp.ramps is not None and became_ramp.ramps.unreviewed_m2 == 100.0


def test_slope_layer_on_a_ramp_is_not_defined() -> None:
    sheet = layers_of(RAMP | {"rise": {"status": "missing", "reason": "ramp"}}, SLOPE)
    (part,) = sheet.areas[0].layers
    assert (part.area_m2, part.volume_m3, part.volume_reason) == (41.0, None, "ramp")


def _low(sheet_area: dict[str, Any], low: float, *layers: dict[str, Any]) -> CadRoofSheetRead:
    state = template("А", layers)
    row = _accepted(sheet_area, state, IN_BIG)
    row.low_thickness_mm = low
    return sheet_of(block(sheet_area), [row], [state])


def test_thickness_of_the_area_replaces_the_least_one_of_the_slope_layer() -> None:
    limited = SLOPE | {"thickness_max_mm": 220}
    flat = {"work": "Стяжка", "thickness_mm": 40}
    item = BIG | {"rise": RISE}
    usual = layers_of(item, limited, flat)
    sheet = _low(item, 70, limited, flat)
    (area_read,) = sheet.areas
    slope, even = area_read.layers
    # 100 м² x 0,07 м + 8 м³
    assert slope.volume_m3 == pytest.approx(15.0)
    assert (slope.thickness_mm, slope.template_thickness_mm) == (70, 50)
    assert slope.thickness_by_area and not even.thickness_by_area
    assert even.volume_m3 == pytest.approx(4.0)  # ровный слой не меняется
    # Предел 220 мм: 50 + 160 проходит, 70 + 160 - нет.
    assert "slope_over_limit" not in codes(usual) and codes(sheet)["slope_over_limit"] == ["b1"]

    objects = vor_fill.build_objects([], [], [roof_objects(usual), roof_objects(sheet)])
    row = next(o for o in objects if "Разуклонка" in o.title)
    # Строка та же, что без толщины по участку: 13 + 15 м³.
    assert row.group_key == vor_fill.roof_key("Разуклонка", None, 50, True)
    assert {q.unit: q.value for q in row.quantities} == {"m2": 200.0, "m3": 28.0}
    assert row.note == "на 100,00 м² наименьшая толщина 70 мм задана по участку"


def test_thickness_of_the_area_without_a_slope_layer_changes_nothing() -> None:
    sheet = _low(BIG, 70, {"work": "Стяжка", "thickness_mm": 40})
    assert sheet.areas[0].low_thickness_mm == 70
    assert sheet.areas[0].layers[0].volume_m3 == pytest.approx(4.0)
    (obj,) = vor_fill.build_objects([], [], [roof_objects(sheet)])
    assert obj.note is None


def test_outdated_decision_offers_its_thickness() -> None:
    row = decision(IN_BIG, of=BIG | {"area_mm2": 90_000_000})
    row.low_thickness_mm = 70
    (item,) = sheet_of(block(BIG), [row]).areas
    assert item.decision is None and item.low_thickness_mm is None
    assert item.previous_low_thickness_mm == 70


def test_ramp_decision_is_checked_by_the_plan_area() -> None:
    row = decision(IN_RAMP, of=RAMP)
    steeper = RAMP | {"slope_area_mm2": 45_000_000}
    assert sheet_of(block(steeper), [row]).areas[0].decision == "accepted"


def test_old_file_without_the_new_fields_counts_as_before() -> None:
    sheet = layers_of(BIG, {"work": "Утепление", "thickness_mm": 100, "coats": 2}, SLOPE)
    (row,) = sheet.areas
    assert (row.kind, row.slope_area_m2, row.rise, sheet.ramps) == ("roof", 100.0, None, None)
    assert [p.volume_m3 for p in row.layers] == [pytest.approx(20.0), None]
    assert codes(sheet) == {"parapets_not_included": ["b1"]}


def test_vor_keys_of_the_former_layers_are_unchanged() -> None:
    """Ключи посчитаны кодом этапа Э2: по ним уже сохранены связи со строками ВОР."""
    key = vor_fill.roof_key
    assert key("Утепление", "XPS", 100) == "roof|a7c09ccb1b"
    assert key("Пароизоляция", "плёнка", None) == "roof|623134aba0"
    assert key("Разуклонка", "керамзит", 50, True) == "roof|5aaf63123a"
    ramps = {key("Утепление", "XPS", 100, slope, True) for slope in (False, True)}
    assert len(ramps) == 2 and "roof|a7c09ccb1b" not in ramps
    assert all(vor_fill.is_fill_key(item) for item in ramps)


async def test_new_layer_fields_over_the_api_and_in_the_export(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id = await _roof_sheet(
            api, db_session, fake_storage, walls_tools, settings, block(BIG | {"rise": RISE})
        )
        templates = _templates_url(project_id)
        refused = await api.post(templates, json={"name": "А", "layers": [SLOPE | {"coats": 2}]})
        assert refused.status_code == 422
        assert "число слоёв должно быть 1" in refused.text
        twice = await api.post(templates, json={"name": "А", "layers": [SLOPE, SLOPE]})
        assert twice.status_code == 422 and "только один слой по уклону" in twice.text
        state = (
            await api.post(
                templates,
                json={"name": "А", "layers": [SLOPE | {"thickness_max_mm": 200}, CARPET]},
            )
        ).json()
        assert [layer["upstand_mm"] for layer in state["layers"]] == [None, 300.0]
        twice = await api.patch(f"{templates}/{state['id']}", json={"layers": [SLOPE, SLOPE]})
        assert twice.status_code == 422 and "только один слой по уклону" in twice.text

        # Состав, сохранённый до запрета, не роняет чтение.
        row = await db_session.get(CadRoofTemplate, uuid.UUID(state["id"]))
        assert row is not None
        db_session.add(
            CadRoofTemplate(project_id=row.project_id, name="Старый", layers=[SLOPE | {"coats": 2}])
        )
        await db_session.commit()
        assert [t["name"] for t in (await api.get(templates)).json()] == ["А", "Старый"]

        url = _url(project_id, job_id, "roof")
        body = {"decision": "accepted", "template_id": state["id"]}
        thicker = (await _put(api, url, "b1", body | {"low_thickness_mm": 70})).json()
        assert thicker["areas"][0]["low_thickness_mm"] == 70.0
        assert thicker["areas"][0]["layers"][0]["volume_m3"] == 15.0
        assert (await db_session.scalars(select(CadRoofDecision.area_kind))).all() == ["roof"]
        # Поля нет в запросе - толщина остаётся, `null` её снимает.
        kept = (await _put(api, url, "b1", body)).json()
        assert kept["areas"][0]["low_thickness_mm"] == 70.0
        saved = (await _put(api, url, "b1", body | {"low_thickness_mm": None})).json()
        assert saved["areas"][0]["low_thickness_mm"] is None
        assert [w["code"] for w in saved["warnings"]] == ["slope_over_limit"]
        assert [p["volume_m3"] for p in saved["areas"][0]["layers"]] == [13.0, 1.0]

        rows: list[list[object]] = [
            ["Ведомость"],
            ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
            [1, "Гидроизоляция кровли", "м2", 224],
        ]
        document = (await _upload(api, project_id, data=workbook_bytes({"Расчет": rows}))).json()
        items = (
            await api.get(f"/api/v1/projects/{project_id}/cad/vor/{document['id']}/items")
        ).json()["items"]
        base = f"/api/v1/projects/{project_id}/vor/fill"
        objects = {o["title"]: o for o in (await api.get(base)).json()["objects"]}
        key = objects["Кровля: Ковёр, 5 мм"]["group_key"]

        async def exported() -> list[str]:
            made = (await api.post(f"{base}/export")).json()
            file = await api.get(made["download_url"])
            sheet = load_workbook(BytesIO(file.content))["Расчет"]
            return [str(r[6].value) for r in sheet.iter_rows() if r[6].value is not None]

        note = "в т. ч. завод 300 мм — из состава, по всей границе участка: 24,00 м²"
        # Без связи — в блоке «нет в ВОР» (строки м³ и м², ADR-0081 п. 8),
        # со связью — в строке Заказчика.
        assert sum(note in text for text in await exported()) == 2
        linked = await api.put(
            f"/api/v1/projects/{project_id}/cad/vor/links/{key}",
            json={"vor_item_ids": [items[0]["id"]]},
        )
        assert linked.status_code == 200, linked.text
        (item,) = (await api.get(base)).json()["items"]
        assert (item["status"], item["quantor_quantity"], item["note"]) == ("match", 224.0, note)
        assert sum(note in text for text in await exported()) == 1
