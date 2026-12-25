"""КР13-13: один вид, настоящая ведомость через SQL/API, синтетический walls.json."""

import json
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_constructions import CadConstructionProps, CadSheetLevelsRead, WallsDocument
from app.contracts.cad_finishes import CadFinishSheetRead
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_constructions, cad_finishes, cad_zones
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import (
    _ready_sheet,
    _url,
    lift_answer,
    walls_settings,
    walls_tools,
)
from tests.test_cad_finish_edges_api import STUB, construction, normalized, rect, walls_document
from tests.test_cad_finishes import PRIMER, _body, _sheet_url, _templates_url, _zones_url
from tests.test_cad_zones import _door, _room

__all__ = ["walls_tools"]


def _fixture(mode: str) -> str:
    doc = walls_document()
    opening = doc["openings"][0]
    opening["direction"] = [0.0, 1.0]
    doc["heights"].update(
        floor_elevation_basis="clean_floor",
        floor_finish_mm=40,
        floor_finish_status="assumption",
        slab_top_elevation_mm=47700 if mode == "floor" else 47560,
    )
    if mode in ("solid", "nodata"):
        doc["constructions"][2:] = [construction("masonry0001", "masonry", rect(-200, -5000, 0, 0))]
        opening.update(status="no_data", adjacent_ids=["masonry0001"])
        if mode == "solid":
            del opening["lintel"]
    if mode.startswith("gap"):
        opening.update(kind="gap", id="gap000000001", status="no_data")
        if mode == "gap_own":
            opening.update(opening_height_mm=2350, opening_height_status="observed")
    if mode == "swap":
        opening.update(host_id="masonry0002")
    if mode.startswith("duplicate"):
        twin = {**opening, "id": "door00000002", "lintel": list(reversed(opening["lintel"]))}
        if mode == "duplicate_host":
            twin.update(host_id="masonry0002")
        elif mode == "duplicate_gap":
            twin.update(kind="gap", status="no_data")
        elif mode == "duplicate_height":
            opening.update(opening_height_mm=2100)
            twin.update(opening_height_mm=2300)
        doc["openings"].append(twin)
    if mode == "neighbour":
        opening["adjacent_ids"][1] = "absent000001"
    if mode == "missing":
        doc["heights"].update(door_height_mm=None, door_height_status="missing")
    if mode == "unknown":
        doc["heights"].update(floor_height_mm=None, height_status="missing")
    return json.dumps(doc)


def _assert_unresolved(sheet: CadFinishSheetRead, *, missing: bool) -> None:
    (row,) = sheet.zones
    details = row.walls_breakdown
    assert details.linked and details.door_over_area_m2 is None
    assert row.wall_area_m2 is None and details.reveal_area_m2 is None
    codes = {w.code for w in sheet.warnings}
    if missing:
        assert details.reveal_m is None and "door_height_missing" in codes
    else:
        assert details.reveal_m == pytest.approx(5.1)
        assert "door_height_missing" not in codes
    assert "gap_unknown_height" not in codes and "edges_unlinked" not in codes
    assert row.floor_area_m2 == row.ceiling_area_m2 == pytest.approx(20.0, abs=0.0001)
    assert sheet.by_room_type[0].incomplete and sheet.by_room_type[0].wall_area_m2 is None
    for total in sheet.totals:
        if total.surface == "walls" and total.work != "Монолит":
            assert total.area_m2 is None and total.material_qty is None
            assert total.incomplete and total.unknown_zone_count == 1
        else:
            assert total.area_m2 is not None and total.material_qty is not None
            assert not total.incomplete


def test_partition_pending_marker_and_explicit_height() -> None:
    raw = walls_document()
    for wall in raw["constructions"][2:]:
        wall["thickness_nominal_mm"] = 100
    doc = WallsDocument.model_validate(raw)
    sheet = cad_finishes._SheetWalls(doc, WallsFloorExtras.model_validate(raw))
    levels = cad_constructions.effective_levels(
        doc.heights,
        CadSheetLevelsRead(floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None),
    )
    zones = [
        cad_constructions.PartitionZone("room_apartment", "1", rect(0, -5000, 4000, 0)),
        cad_constructions.PartitionZone("room_apartment", "1", rect(-3000, -5000, -200, 0)),
    ]
    answer = cad_constructions.PartitionHeight(100, "manual", uuid.uuid4())
    context = cad_constructions.PartitionContext(zones, height=answer)
    for partition in (
        cad_constructions.PartitionContext(zones),
        cad_constructions.PartitionContext(zones[:1], height=answer),
    ):
        pending = cad_finishes._reviewed_edges(sheet, {}, None, levels, partition)
        assert pending is not None
        assert pending[1][0].kind == "door" and pending[1][0].pending
    marked = cad_finishes._reviewed_edges(sheet, {}, None, levels, context)
    assert marked is not None
    assert marked[1][0].kind == "gap" and marked[1][0].gap_source == "marker"
    manual = {
        item.id: (CadConstructionProps(height_override_mm=2700), True)
        for item in doc.constructions[2:]
    }
    fixed = cad_finishes._reviewed_edges(sheet, manual, None, levels, context)
    assert fixed is not None
    assert fixed[1][0].kind == "door" and not fixed[1][0].pending


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "duplicate",
        "duplicate_host",
        "duplicate_gap",
        "duplicate_height",
        "swap",
        "neighbour",
        "floor",
        "unknown",
        "missing",
        "solid",
        "nodata",
        "gap_answer",
        "gap_own",
        "gap_zone",
    ],
)
async def test_opening_decision_in_finish_sheet(
    mode: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> None:
    (walls_tools / "run_walls.py").write_text(STUB, encoding="utf-8")
    (walls_tools / "doc.json").write_text(_fixture(mode), encoding="utf-8")
    settings = walls_settings(walls_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project, revision, job, _ = await _ready_sheet(api, db_session, fake_storage, settings)
        page = await cad_zones.page_scales(
            db_session, revision_id=uuid.UUID(revision), page_indexes={0}
        )
        geom = page[0].geometry
        assert geom is not None
        width, height = float(geom.display_width_pt), float(geom.display_height_pt)
        ring = normalized([(0, 0), (4000, 0), (4000, -5000), (0, -5000)], width, height)
        room = _room(revision, name="Спальня", points=ring)
        if mode.startswith("gap"):
            room.update(kind="room_mop", apartment_no=None, room_type="lift_hall")
        zones_url = await _zones_url(project)
        created = await api.post(zones_url, json=room)
        assert created.status_code == 201, created.text
        template = await api.post(
            _templates_url(project),
            json=_body(
                room_types=[],
                walls_include_reveals=True,
                wall_layers=[
                    PRIMER,
                    {**PRIMER, "work": "Монолит", "bases": ["monolith"]},
                    {**PRIMER, "work": "Кладка", "bases": ["masonry"]},
                ],
            ),
        )
        tid = template.json()["id"]
        assigned = await api.patch(
            "/api/v1/cad/zones/" + created.json()["id"], json={"finish_template_id": tid}
        )
        assert assigned.is_success, assigned.text

        async def read() -> CadFinishSheetRead:
            response = await api.get(_sheet_url(project, revision))
            assert response.is_success, response.text
            result = CadFinishSheetRead.model_validate_json(response.content)
            assert result.zones[0].template_source == "explicit"
            return result

        async def local() -> None:
            points = normalized([(-240, -1950), (40, -950)], width, height)
            response = await api.post(
                zones_url, json=_door(revision, points=points, door_height_mm=2300)
            )
            assert response.is_success, response.text

        async def override(i: int) -> None:
            response = await api.put(
                _url(project, job, f"constructions/masonry000{i}/props"),
                json={
                    "props": {"height_override_mm": 2700, "purpose": "external"},
                    "accepted": True,
                },
            )
            assert response.is_success, response.text

        initial = await read()
        row = initial.zones[0]
        detail = row.walls_breakdown
        assert detail.linked
        if mode in ("solid", "nodata"):
            assert detail.door_m == detail.reveal_m == detail.reveal_area_m2 == 0
            assert row.wall_area_m2 == row.layers[1].area_m2 == pytest.approx(44.712)
        elif mode.startswith("gap"):
            assert ("gap_unknown_height" in {w.code for w in initial.warnings}) == (
                mode != "gap_own"
            )
            if mode == "gap_answer":
                db_session.add(lift_answer(project, 2400))
                await db_session.commit()
            elif mode == "gap_zone":
                await local()
            known = await read()
            assert "gap_unknown_height" not in {w.code for w in known.warnings}
            assert detail.gap_m == pytest.approx(0.9)
            assert detail.door_over_area_m2 == detail.reveal_m == 0
            # Известная высота разрыва добавляет стену над ним: 0,9 м x (2,76 - высота).
            opening_m = {"gap_own": 2.35, "gap_answer": 2.4, "gap_zone": 2.3}[mode]
            over = 0.9 * (2.76 - opening_m)
            assert detail.gap_over_area_m2 == pytest.approx(over if mode == "gap_own" else 0.0)
            assert row.wall_area_m2 == pytest.approx(42.228 + (over if mode == "gap_own" else 0.0))
            after = known.zones[0]
            assert after.walls_breakdown.gap_over_area_m2 == pytest.approx(over)
            assert after.wall_area_m2 == pytest.approx(42.228 + over)
        elif mode == "duplicate":
            assert detail.door_m == pytest.approx(0.9)
            assert detail.reveal_m == pytest.approx(5.1)
            assert detail.reveal_area_m2 == pytest.approx(0.51)
            assert row.wall_area_m2 == pytest.approx(42.822)
            assert row.layers[1].area_m2 == pytest.approx(43.332)
            assert not any(t.incomplete for t in initial.totals)
        elif mode.startswith("duplicate_"):
            assert detail.door_over_area_m2 is row.wall_area_m2 is None
            assert detail.reveal_m is detail.reveal_area_m2 is None
            assert not {"door_height_missing", "gap_unknown_height"} & {
                w.code for w in initial.warnings
            }
            for total in initial.totals:
                affected = total.surface == "walls" and total.work != "Монолит"
                assert total.incomplete == affected
                assert (total.area_m2 is None) == (total.material_qty is None) == affected
        elif mode == "unknown":
            assert detail.reveal_m == pytest.approx(5.1)
            assert row.wall_area_m2 is None and detail.door_over_area_m2 is None
            assert "wall_height_missing" in {w.code for w in initial.warnings}
        else:
            if mode in ("normal", "swap"):
                assert detail.door_over_area_m2 == pytest.approx(0.594)
                assert row.wall_area_m2 == pytest.approx(42.822)
                assert row.layers[1].area_m2 == pytest.approx(43.332)
                assert row.layers[1].material_qty == pytest.approx(17.3328)
                await override(1)
            _assert_unresolved(await read(), missing=mode == "missing")
            changed = await api.patch(
                _templates_url(project) + "/" + tid, json={"walls_include_reveals": False}
            )
            assert changed.is_success, changed.text
            _assert_unresolved(await read(), missing=mode == "missing")
            if mode in ("normal", "swap"):
                await override(2)
                assert (await read()).zones[0].wall_area_m2 == pytest.approx(42.822)
            await local()
            after = await read()
            if mode in ("normal", "swap", "missing"):
                assert after.zones[0].wall_area_m2 == pytest.approx(42.642)
                assert after.zones[0].walls_breakdown.reveal_m == pytest.approx(5.5)
                assert not any(t.incomplete for t in after.totals)
            else:
                assert after.zones[0].wall_area_m2 is None
        assert await read() == await read()
