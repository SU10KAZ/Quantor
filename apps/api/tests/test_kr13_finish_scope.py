"""КР13-07e: физический контакт и решение об отделке в пределах выбранного вида."""

import json
import uuid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import CadSheetLevelsRead, WallsDocument
from app.contracts.cad_finishes import CadFinishSheetRead
from app.contracts.cad_floor3d import WallsFloorExtras
from app.contracts.cad_zones import CadZoneRead
from app.domain import JobStatus
from app.models import DocQuestionAnswer, Job
from app.services import cad as cad_service
from app.services import cad_constructions, cad_finishes, cad_partitions
from app.services.cad_finish_edges import EdgeIndex, EdgeOpening
from tests.conftest import FakeObjectStorage, make_context
from tests.doc_questions_support import make_project
from tests.test_cad_apartment_finishing import _finishing_answer
from tests.test_cad_constructions_api import (
    _ready_sheet,
    _run_walls_worker,
    _url,
    walls_settings,
    walls_tools,
)
from tests.test_cad_finish_edges import ROOM, door, norm, rect, room_walls, room_zone, walls_input
from tests.test_cad_finish_edges_api import STUB, walls_document
from tests.test_cad_finish_edges_api import rect as shell
from tests.test_cad_finishes import (
    PAINT,
    PRIMER,
    SCREED,
    _body,
    _sheet_url,
    _template,
    _templates_url,
    _zones_url,
)
from tests.test_cad_mep import FOLDER, _parent
from tests.test_cad_zones import _room

__all__ = ["walls_tools"]


def _sheet(
    openings: list[EdgeOpening], reveals: bool = True, zones: list[CadZoneRead] | None = None
) -> CadFinishSheetRead:
    template = _template(
        room_types=["living"],
        floor=[SCREED],
        walls=[
            PRIMER,
            {**PRIMER, "work": "Монолит", "bases": ["monolith"]},
            {**PRIMER, "work": "Кладка", "bases": ["masonry"]},
            {**PRIMER, "work": "ГКЛ", "bases": ["gkl"]},
        ],
        ceiling=[PAINT],
    ).model_copy(update={"walls_include_reveals": reveals})
    return cad_finishes.build_finish_sheet(
        revision_id=uuid.uuid4(),
        page_index=0,
        zones=zones or [room_zone()],
        templates=[template],
        levels_wall_height_mm=2800,
        walls=walls_input(openings=openings),
    )


@pytest.mark.parametrize("start", range(4))
@pytest.mark.parametrize("reverse", [True, False])
def test_one_physical_door_per_side(start: int, reverse: bool) -> None:
    points = list(door().lintel)
    if reverse:
        points.reverse()
    ring = points[start:] + points[:start]
    twin = replace(door("copy"), lintel=[*ring, ring[0], ring[0]])
    other = room_zone().model_copy(
        update={"points": [norm(x, y) for x, y in rect(-950, 0, -200, 5000)]}
    )
    for openings in ([door(), twin], [twin, door()], [door(), door()]):
        result = _sheet(openings, zones=[room_zone(), other])
        first = result.zones[0]
        assert first.walls_breakdown.door_m == pytest.approx(0.9)
        assert first.wall_area_m2 == pytest.approx(42.822)
        assert first.layers[1].area_m2 == pytest.approx(43.332)
        for row in result.zones:
            assert row.walls_breakdown.reveal_m == pytest.approx(5.1)
            assert row.walls_breakdown.reveal_area_m2 == pytest.approx(0.51)
        assert not any(t.incomplete for t in result.totals)


@pytest.mark.parametrize("reveals", [False, True])
@pytest.mark.parametrize(
    "twin",
    [
        replace(door("copy"), opening_height_mm=2300),
        replace(door("copy"), host_id="different"),
        replace(door("copy"), host_id="different", host_base="monolith"),
        replace(door("copy"), kind="gap"),
        replace(door("copy"), thickness_mm=180),
        replace(door(), lintel=rect(-200, 2900, 0, 3800)),
        replace(door(), width_mm=950),
    ],
)
def test_ambiguous_contact_is_not_a_choice_by_input_order(twin: EdgeOpening, reveals: bool) -> None:
    original = replace(door(), opening_height_mm=2100) if twin.opening_height_mm else door()
    for openings in ([original, twin], [twin, original]):
        result = _sheet(openings, reveals)
        (row,) = result.zones
        detail = row.walls_breakdown
        assert detail.linked and detail.door_over_area_m2 is row.wall_area_m2 is None
        assert detail.reveal_area_m2 is detail.reveal_m is None
        if twin.kind == "gap":
            assert detail.door_m is detail.gap_m is None
        for total in result.totals:
            affected = (
                total.surface == "walls"
                and total.work != "ГКЛ"
                and (total.work != "Монолит" or twin.host_base == "monolith")
            )
            assert total.incomplete == affected
            assert total.unknown_zone_count == int(affected)
            assert (total.area_m2 is None) == (total.material_qty is None) == affected


def test_two_adjacent_doors_and_distinct_resolved_heights() -> None:
    shifted = replace(door("shifted"), lintel=[(x + 0.001, y) for x, y in door().lintel])
    assert len(EdgeIndex(room_walls(), [door(), shifted]).openings) == 2
    adjacent = replace(door("second"), lintel=rect(-200, 1900, 0, 2800))
    for items in ([door(), adjacent], [adjacent, door()]):
        row = _sheet(items).zones[0]
        assert row.walls_breakdown.door_m == pytest.approx(1.8)
        assert row.walls_breakdown.reveal_m == pytest.approx(10.2)
    originals = [door(), door("second")]
    edges = EdgeIndex(room_walls(), originals).link_ring(ROOM)
    calc = cad_finishes._calc_walls(
        edges, 2760, {o.id: o for o in originals}, {"d1": 2100, "second": 2300}
    )
    assert calc.wall_area is calc.reveal_m is None


def test_ambiguous_corner_does_not_remove_wall_without_a_door_span() -> None:
    corner = room_zone().model_copy(
        update={"points": [norm(x, y) for x, y in [(77, 1000), (600, 1500), (600, 500)]]}
    )
    openings = [door(), replace(door("copy"), host_id="different")]
    for reveals in (False, True):
        sheet = _sheet(openings, reveals, [corner])
        (row,) = sheet.zones
        assert row.walls_breakdown.door_m == 0
        assert row.walls_breakdown.reveal_m is None
        assert row.wall_area_m2 is not None
        assert (row.layers[1].area_m2 is None) == reveals


def test_same_id_preserves_both_lintels_from_document() -> None:
    raw = walls_document()
    first = raw["openings"][0]
    raw["openings"].append({**first, "lintel": rect(-200, -3800, 0, -2900)})
    sheet = cad_finishes._SheetWalls(
        WallsDocument.model_validate(raw), WallsFloorExtras.model_validate(raw)
    )
    linked = cad_finishes._edge_input(sheet, {}, None)
    assert linked is not None
    index = EdgeIndex(*linked)
    assert len(index.openings) == 2
    assert all(o.ambiguous_bases == {"masonry"} for o in index.openings.values())


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("collision", [False, True])
def test_review_does_not_transfer_marker_to_other_host(reverse: bool, collision: bool) -> None:
    raw = walls_document()
    for wall in raw["constructions"][2:]:
        wall["thickness_nominal_mm"] = 100
    first = raw["openings"][0]
    raw["openings"].append(
        {
            **first,
            "id": first["id"] if collision else "door00000002",
            "host_id": "monolith0002",
            "adjacent_ids": ["monolith0002"],
            "center": [2450, 100],
            "lintel": rect(2000, 0, 2900, 200),
        }
    )
    if reverse:
        raw["openings"].reverse()
    doc = WallsDocument.model_validate(raw)
    sheet = cad_finishes._SheetWalls(doc, WallsFloorExtras.model_validate(raw))
    levels = cad_constructions.effective_levels(
        doc.heights,
        CadSheetLevelsRead(floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None),
    )
    parts = cad_constructions.PartitionContext(
        [
            cad_constructions.PartitionZone("room_apartment", "1", shell(0, -5000, 4000, 0)),
            cad_constructions.PartitionZone("room_apartment", "1", shell(-3000, -5000, -200, 0)),
        ],
        height=cad_constructions.PartitionHeight(100, "manual", uuid.uuid4()),
    )
    linked = cad_finishes._reviewed_edges(sheet, {}, None, levels, parts)
    assert linked is not None
    _, contacts = linked
    assert len(contacts) == 2
    assert sum(o.gap_source == "marker" for o in contacts) == (0 if collision else 1)
    # Перенос обоих контуров в синтетический кадр ROOM без изменения их оснований.
    mapped = [replace(o, lintel=[(x, -y) for x, y in o.lintel]) for o in contacts]
    for reveals in (False, True):
        result = _sheet(mapped, reveals)
        row = result.zones[0]
        detail = row.walls_breakdown
        assert detail.linked
        if collision:
            assert detail.door_m is detail.gap_m is None
            assert detail.door_over_area_m2 is row.wall_area_m2 is None
            assert detail.reveal_area_m2 is detail.reveal_m is None
            for total in result.totals:
                affected = total.surface == "walls" and total.work != "ГКЛ"
                assert total.incomplete == affected
                assert (total.material_qty is None) == affected
        else:
            assert detail.gap_m == detail.door_m == pytest.approx(0.9)
            assert detail.reveal_m == pytest.approx(5.1)
            assert detail.door_over_area_m2 == pytest.approx(0.594)
            assert not any(t.incomplete for t in result.totals)


@pytest.mark.parametrize(
    ("mode", "corps", "section", "applies"),
    [
        ("ready", "1", "2", True),
        ("ready", "2", "2", False),
        ("ready", "1", "3", False),
        ("ready", "1", None, False),
        ("ready", None, None, False),
        ("no_frame", "1", "2", True),
        ("no_frame", "2", "2", False),
        ("no_walls", None, None, False),
    ],
)
async def test_selected_view_finishing(
    mode: str,
    corps: str | None,
    section: str | None,
    applies: bool,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = walls_document()
    if corps:
        raw["heights"]["title"] = {"corps": corps, "section": section}
    (walls_tools / "run_walls.py").write_text(STUB, encoding="utf-8")
    (walls_tools / "doc.json").write_text(json.dumps(raw), encoding="utf-8")
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        if mode == "no_walls":
            project, revision, _, _ = await _parent(api, db_session, fake_storage)
        else:
            project, revision, _, _ = await _ready_sheet(api, db_session, fake_storage, settings)
        if mode == "no_frame":
            monkeypatch.setattr(cad_finishes, "_sheet_frame", AsyncMock(return_value=None))
        spy = AsyncMock(wraps=cad_partitions.apartment_finishing)
        monkeypatch.setattr(cad_partitions, "apartment_finishing", spy)
        await _finishing_answer(db_session, await make_project(api), code="without_finish")
        template = await api.post(
            _templates_url(project), json=_body(room_types=["living", "corridor"])
        )
        assert template.is_success, template.text
        url = await _zones_url(project)
        room = await api.post(url, json=_room(revision, room_type="living"))
        mop = await api.post(
            url, json=_room(revision, kind="room_mop", apartment_no=None, room_type="corridor")
        )
        assert room.is_success and mop.is_success, (room.text, mop.text)
        room_id, mop_id = uuid.UUID(room.json()["id"]), uuid.UUID(mop.json()["id"])

        async def check(skip: bool) -> None:
            spy.reset_mock()
            response = await api.get(_sheet_url(project, revision))
            assert response.is_success, response.text
            spy.assert_awaited_once()
            result = CadFinishSheetRead.model_validate_json(response.content)
            rows = {r.zone_id: r for r in result.zones}
            assert rows[mop_id].layers
            assert bool(rows[room_id].layers) != skip
            warnings = {w.code: w.zone_ids for w in result.warnings}
            assert warnings.get("apartment_without_finish", []) == ([room_id] if skip else [])

        await check(False)
        local_id = await _finishing_answer(db_session, project, code="without_finish", section="2")
        local = await db_session.get(DocQuestionAnswer, local_id)
        assert local is not None
        local.scope_building = "1"
        local.scope_section = None
        await db_session.commit()
        await check(corps == "1")
        local.scope_section = "2"
        await db_session.commit()
        await check(applies)
        local.value = {**(local.value or {}), "code": "with_finish"}
        await db_session.commit()
        await check(False)
        await _finishing_answer(db_session, project, code="without_finish")
        # Конфликт или неполный заголовок — не исключаем. Чужая область отфильтрована.
        await check(corps == "2" or section == "3")
        await db_session.delete(local)
        await db_session.commit()
        await check(True)


@pytest.mark.parametrize("first_corps", ["1", "2"])
async def test_page_scope_before_filtering_ready_views(
    first_corps: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    (walls_tools / "run_walls.py").write_text(STUB, encoding="utf-8")
    settings = walls_settings(walls_tools, tmp_path)

    def document(corps: str) -> None:
        raw = walls_document()
        raw["heights"].update(title={"corps": corps}, floor_height_mm=3000 + 100 * int(corps))
        (walls_tools / "doc.json").write_text(json.dumps(raw), encoding="utf-8")

    document(first_corps)
    async with build_api(make_context(), settings=settings) as api:
        project, revision, job_id, _ = await _ready_sheet(api, db_session, fake_storage, settings)
        parent = await db_session.get(Job, uuid.UUID(job_id))
        assert parent is not None
        original = deepcopy(parent.payload)
        result = original["cad_result"]
        (page,) = result["pages"]
        (first,) = page["views"]
        url = await _zones_url(project)
        for kind, room_type, number in (
            ("room_apartment", "living", "1"),
            ("room_mop", "corridor", None),
        ):
            created = await api.post(
                url, json=_room(revision, kind=kind, room_type=room_type, apartment_no=number)
            )
            assert created.is_success, created.text
        for room_type, height in (("living", None), ("corridor", 2550)):
            response = await api.post(
                _templates_url(project),
                json=_body(room_type, room_types=[room_type], wall_height_mm=height),
            )
            assert response.is_success, response.text
        local_id = await _finishing_answer(db_session, project, code="without_finish")
        local = await db_session.get(DocQuestionAnswer, local_id)
        assert local is not None
        local.scope_building = "1"
        await db_session.commit()

        async def check(*, single: bool = False, skip: bool = False, framed: bool = True) -> None:
            response = await api.get(_sheet_url(project, revision))
            assert response.is_success, response.text
            sheet = CadFinishSheetRead.model_validate_json(response.content)
            rows = {r.kind: r for r in sheet.zones}
            room, mop = rows["room_apartment"], rows["room_mop"]
            warnings = {w.code: w.zone_ids for w in sheet.warnings}
            assert bool(room.layers) != skip
            assert warnings.get("apartment_without_finish", []) == ([room.zone_id] if skip else [])
            assert mop.layers and mop.wall_height_mm == 2550
            assert room.floor_area_m2 == room.ceiling_area_m2 is not None
            if single:
                assert room.walls_breakdown.linked == mop.walls_breakdown.linked == framed
                assert room.wall_height_mm is not None
                if not framed:
                    assert set(warnings["edges_unlinked"]) == {room.zone_id, mop.zone_id}
                    assert mop.perimeter_m is not None
                    assert mop.wall_area_m2 == pytest.approx(mop.perimeter_m * 2.55)
                return
            assert not room.walls_breakdown.linked and not mop.walls_breakdown.linked
            assert room.wall_height_mm is room.wall_area_m2 is None
            assert set(warnings["edges_unlinked"]) == {room.zone_id, mop.zone_id}
            assert mop.perimeter_m is not None
            assert mop.wall_area_m2 == pytest.approx(mop.perimeter_m * 2.55)
            if not skip:
                assert warnings["wall_height_missing"] == [room.zone_id]
                assert room.layers[0].area_m2 == room.floor_area_m2
                assert room.layers[-1].area_m2 == room.ceiling_area_m2

        await check(single=True, skip=first_corps == "1")
        parent.payload = {
            **original,
            "cad_result": {
                **result,
                "artifacts": [a for a in result["artifacts"] if a["name"].endswith(".dxf")],
            },
        }
        await db_session.commit()
        await check(single=True, framed=False, skip=first_corps == "1")
        parent.payload = {**original, "cad_result": {**result, "pages": [page, page]}}
        await db_session.commit()
        await check()
        folder = cad_service.view_folder(0, 2)
        second = {**first, "view": 2, "dxf": f"{folder}/plan_candidates.dxf"}
        artifacts = deepcopy(result["artifacts"])

        async def select_views(*views: object) -> None:
            parent.payload = {
                **original,
                "cad_result": {
                    **result,
                    "pages": [{**page, "views": list(views)}],
                    "artifacts": list(artifacts),
                },
            }
            await db_session.commit()

        for extra in (first, None, {**second, "dxf": None}):
            await select_views(first, extra)
            await check()
        await select_views()
        await check()
        for artifact in result["artifacts"]:
            name = artifact["name"].replace(FOLDER, folder)
            key = cad_service.artifact_storage_key(uuid.UUID(revision), parent.id, 1, name)
            data = fake_storage.objects[artifact["key"]]
            await fake_storage.put_bytes(key, data, content_type="application/octet-stream")
            artifacts.append({**artifact, "name": name, "key": key})
        await select_views(first, second)
        await check()  # DXF есть, стен второго вида ещё нет.
        document("2" if first_corps == "1" else "1")
        queued = await api.post(_url(project, job_id, "walls", view=2))
        assert queued.status_code == 202, queued.text
        job = await _run_walls_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert job.status is JobStatus.SUCCEEDED
        await check()
        await select_views(second, first)
        await check()
        await db_session.delete(local)
        await db_session.commit()
        await check()
        common_id = await _finishing_answer(db_session, project, code="without_finish")
        await check(skip=True)
        common = await db_session.get(DocQuestionAnswer, common_id)
        assert common is not None
        await db_session.delete(common)
        await db_session.commit()
        await check()

        # Новый результат другой ревизии не мешает. Свой неполный результат
        # не разрешает искать прежний единственный вид с готовыми стенами.
        multiple = deepcopy(parent.payload)
        parent.payload = original
        newer = Job(
            project_id=parent.project_id,
            workspace_id=parent.workspace_id,
            job_type=parent.job_type,
            status=JobStatus.SUCCEEDED,
            attempt=1,
            created_at=parent.created_at + timedelta(seconds=1),
            payload={**multiple, "revision_id": str(uuid.uuid4())},
        )
        db_session.add(newer)
        await db_session.commit()
        await check(single=True)
        newer.payload = multiple
        await db_session.commit()
        await check()
        newer.payload = {**multiple, "params": {}}
        await db_session.commit()
        await check()
        newer.payload = {**original, "cad_result": {**result, "pages": []}}
        await db_session.commit()
        await check()
        newer.payload = {
            **original,
            "params": {**original["params"], "pages": [1]},
            "cad_result": {**result, "pages": [{**page, "index": 1}]},
        }
        await db_session.commit()
        await check(single=True)
