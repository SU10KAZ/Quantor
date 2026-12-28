"""Подземная гидроизоляция (ADR-0073) за маршрутами: запись, доступ, отпечаток, блокировка."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain import Role
from app.models import CadRoofDecision, CadRoofTemplate, CadUndergroundPart, Workspace
from app.services import cad_underground, cad_waterproofing_templates
from tests.cad_waterproofing_support import MEMBRANE
from tests.conftest import FakeObjectStorage, make_context
from tests.doc_questions_support import add_pdf, make_project
from tests.test_cad_qa import calibrate
from tests.test_cad_queue import queue_settings

# Лист А3 в 1:200: 84 на 59,4 м.
WIDTH, HEIGHT = 84.0, 59.4
CONTOUR = [[0.1, 0.1], [0.6, 0.1], [0.6, 0.5], [0.1, 0.5]]
SLAB_M2 = 0.5 * WIDTH * 0.4 * HEIGHT
EDGE = {"kind": "edge", "height_mm": 1000}


def error(response: Response) -> tuple[int, str]:
    return response.status_code, str(response.json()["detail"]["code"])


@dataclass
class Underground:
    """Проект с одним откалиброванным листом (страница 0) и вторым без масштаба (1)."""

    api: AsyncClient
    session: AsyncSession
    project_id: str
    revision_id: str

    @property
    def url(self) -> str:
        return f"/api/v1/projects/{self.project_id}/cad/underground"

    async def read(self) -> dict[str, Any]:
        response = await self.api.get(self.url)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def body(self, params: dict[str, Any], points: Any = None, **extra: Any) -> dict[str, Any]:
        """Принятая часть на откалиброванном листе; отпечаток подставляет `send`."""
        values: dict[str, Any] = {
            "name": "Участок",
            "source_note": "разрез 1-1",
            "decision": "accepted",
            "params": params,
        }
        if params["kind"] != "slope":
            values["sheet"] = {"revision_id": self.revision_id, "page_index": 0}
            values["points"] = points or CONTOUR
        return values | extra

    async def send(self, method: str, tail: str, body: dict[str, Any]) -> Response:
        seen = {"seen_sha256": (await self.read())["sha256"]}
        return await self.api.request(method, f"{self.url}/{tail}", json=seen | body)

    async def add(self, params: dict[str, Any], points: Any = None, **extra: Any) -> Any:
        response = await self.send("post", "parts", self.body(params, points, **extra))
        assert response.status_code == 201, response.text
        return response.json()["parts"][-1]

    async def template(self, **extra: Any) -> str:
        body = MEMBRANE | {"scope": "underground", "room_classes": [], "owners": []} | extra
        path = f"/api/v1/projects/{self.project_id}/cad/waterproofing-templates"
        response = await self.api.post(path, json=body)
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def rows(self) -> list[CadUndergroundPart]:
        self.session.expire_all()
        return list(await self.session.scalars(select(CadUndergroundPart)))


@pytest.fixture
async def site(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> AsyncIterator[Underground]:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        revision = await add_pdf(db_session, fake_storage, project_id, "Подземная часть.pdf")
        revision_id = str(revision.id)
        await calibrate(db_session, revision_id)
        await calibrate(db_session, revision_id, pages=(1,), make_default=False)
        yield Underground(api, db_session, project_id, revision_id)


# --------------------------------------------------------------------------- запись


async def test_part_lives_from_creation_to_deletion(site: Underground) -> None:
    empty = await site.read()
    assert empty["parts"] == [] and empty["totals"]["accepted"] is None
    assert empty["settings"] == {
        "zero_abs_mm": None,
        "raise_mm": None,
        "slab_top_mm": None,
        "joints": [],
    }

    slab = await site.add({"kind": "slab"}, template_id=await site.template())
    assert slab["area_m2"] == pytest.approx(SLAB_M2, rel=1e-5)
    assert slab["template_name"] == MEMBRANE["name"] and slab["counted"]

    body = site.body(EDGE, CONTOUR[:2], name="Край", source_note="узел 2", assumption=True)
    response = await site.send("put", f"parts/{slab['id']}", body)
    assert response.status_code == 200, response.text
    (edge,) = response.json()["parts"]
    assert (edge["id"], edge["kind"], edge["name"]) == (slab["id"], "edge", "Край")
    assert edge["area_m2"] == pytest.approx(42, rel=1e-5)
    # Замена - целиком: состава в запросе нет, значит его сняли.
    assert edge["template_id"] is None
    assert response.json()["totals"]["assumption"]["parts"] == 1
    assert response.json() == await site.read()

    sha = response.json()["sha256"]
    gone = await site.api.delete(f"{site.url}/parts/{edge['id']}", params={"seen_sha256": sha})
    assert gone.status_code == 200 and gone.json()["parts"] == []
    assert await site.rows() == []


async def test_settings_give_heights_to_the_walls(site: Underground) -> None:
    ground = [{"at_mm": 0, "elevation_mm": 99_500}]
    wall = await site.add({"kind": "wall", "location": "facade", "ground": ground}, CONTOUR[:2])
    assert wall["area_m2"] is None
    assert set(wall["reasons"]) == {"zero_missing", "raise_missing", "bottom_missing"}
    values = {"zero_abs_mm": 100_000, "raise_mm": 300, "slab_top_mm": -4000}
    for raised, height in ((300, 3.8), (0, 3.5)):
        response = await site.send("put", "settings", values | {"raise_mm": raised})
        assert response.status_code == 200, response.text
        (wall,) = response.json()["parts"]
        assert wall["area_m2"] == pytest.approx(42 * height, rel=1e-5)
        assert response.json()["settings"]["raise_mm"] == raised
    # Настройки пишутся целиком: чего нет в запросе, того нет.
    cleared = (await site.send("put", "settings", {"zero_abs_mm": 100_000})).json()
    assert cleared["settings"]["raise_mm"] is None and cleared["totals"]["left_out"] == 1


async def test_joint_is_kept_and_cuts(site: Underground) -> None:
    await site.add({"kind": "slab"})
    side = {"revision_id": site.revision_id, "line": [[0.4, 0.1], [0.4, 0.9]]}
    joint: dict[str, Any] = {"mode": "cut"}
    joint |= {"first": side | {"page_index": 0}, "second": side | {"page_index": 1}}
    joint["keep"] = [0.2, 0.2]
    response = await site.send("put", "settings", {"joints": [joint]})
    assert response.status_code == 200, response.text
    assert response.json()["settings"]["joints"] == [joint]
    (slab,) = response.json()["parts"]
    assert slab["area_m2"] == pytest.approx(SLAB_M2 * 0.6, rel=1e-5)
    # У второго листа нет действующей калибровки: сверить отрезок стыка не с чем.
    assert "joint_broken" in {item["code"] for item in response.json()["warnings"]}
    foreign = joint | {"second": side | {"page_index": 9}}
    assert error(await site.send("put", "settings", {"joints": [foreign]})) == (404, "NOT_FOUND")


async def test_decisions_are_all_or_nothing(site: Underground) -> None:
    first = await site.add({"kind": "slab"}, decision=None)
    second = await site.add(EDGE, CONTOUR[:2], decision=None)
    ids = [first["id"], second["id"]]
    lost = {"part_ids": [*ids, str(uuid.uuid4())], "decision": "accepted"}
    assert error(await site.send("put", "parts/decisions", lost)) == (404, "NOT_FOUND")
    assert [row.decision for row in await site.rows()] == [None, None]
    for decision, counted in (("accepted", 2), ("excluded", 0), (None, 0)):
        body = {"part_ids": ids, "decision": decision}
        response = await site.send("put", "parts/decisions", body)
        assert response.status_code == 200, response.text
        assert [item["decision"] for item in response.json()["parts"]] == [decision] * 2
        assert sum(item["counted"] for item in response.json()["parts"]) == counted


async def test_new_calibration_is_confirmed_by_a_decision(site: Underground) -> None:
    slab = await site.add({"kind": "slab"})
    before = (await site.read())["sha256"]
    await calibrate(site.session, site.revision_id, known_mm="20999.9792")
    changed = await site.read()
    assert changed["sha256"] != before
    assert changed["parts"][0]["reasons"] == ["calibration_changed"]
    assert changed["totals"]["accepted"] is None
    body = {"part_ids": [slab["id"]], "decision": "accepted"}
    confirmed = (await site.send("put", "parts/decisions", body)).json()
    assert confirmed["parts"][0]["counted"]
    assert confirmed["totals"]["accepted"]["area_m2"] == pytest.approx(SLAB_M2 / 4, rel=1e-5)


async def test_calibration_between_the_view_and_the_save_is_refused(site: Underground) -> None:
    """Лист новой части в ведомости ещё не участвует, но масштаб, который видел человек, - тоже."""
    seen = (await site.read())["sha256"]
    await calibrate(site.session, site.revision_id, known_mm="20999.9792")
    body = site.body({"kind": "slab"}) | {"seen_sha256": seen}
    refused = await site.api.post(f"{site.url}/parts", json=body)
    assert error(refused) == (409, "CAD_UNDERGROUND_OUTDATED")
    assert (await site.add({"kind": "slab"}))["counted"]


async def test_ledger_is_built_once_and_off_the_event_loop(
    site: Underground, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = cad_underground.build_underground
    threads: list[threading.Thread] = []

    def logged(**values: Any) -> Any:
        threads.append(threading.current_thread())
        return build(**values)

    monkeypatch.setattr(cad_underground, "build_underground", logged)
    seen = (await site.read())["sha256"]
    threads.clear()
    body = site.body({"kind": "slab"}) | {"seen_sha256": seen}
    assert (await site.api.post(f"{site.url}/parts", json=body)).status_code == 201
    assert len(threads) == 1 and threads[0] is not threading.main_thread()


async def test_long_deck_step_can_be_read_and_deleted(site: Underground) -> None:
    """Участок длиннее километра раньше ронял чтение ведомости, а с ним и удаление."""
    await calibrate(site.session, site.revision_id, known_mm="2000000")
    params = {"kind": "deck_step", "height_start_mm": 0, "height_end_mm": 1000}
    step = await site.add(params, CONTOUR[:2])
    assert step["length_m"] == pytest.approx(2000, rel=1e-5)
    sha = (await site.read())["sha256"]
    path = f"{site.url}/parts/{step['id']}"
    assert (await site.api.delete(path, params={"seen_sha256": sha})).json()["parts"] == []


async def test_point_limit_of_the_project(
    site: Underground, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.services.cad_underground_write.MAX_PROJECT_POINTS", 5)
    slab = await site.add({"kind": "slab"})
    over = await site.send("post", "parts", site.body(EDGE, CONTOUR[:2]))
    assert error(over) == (422, "VALIDATION_FAILED")
    # Заменяемая часть в сумму не входит.
    replaced = await site.send("put", f"parts/{slab['id']}", site.body({"kind": "slab"}))
    assert replaced.status_code == 200


async def test_wrong_input_is_refused_and_nothing_is_saved(site: Underground) -> None:
    crossed = [[0.1, 0.1], [0.6, 0.5], [0.6, 0.1], [0.1, 0.5]]
    foreign_sheet = {"revision_id": site.revision_id, "page_index": 9}
    rooms = MEMBRANE | {"name": "Для санузлов"}
    path = f"/api/v1/projects/{site.project_id}/cad/waterproofing-templates"
    for_rooms = (await site.api.post(path, json=rooms)).json()["id"]
    # Скосы со сторон в 1 м сходятся на глубине 0,5 м.
    row = {"shape": "rect", "length_mm": 1000, "width_mm": 1000, "depth_mm": 600}
    row |= {"angle_deg": 45, "count": 1}
    for body, expected in (
        (site.body({"kind": "slab"}, crossed), (422, "GEOMETRY_INVALID")),
        (site.body(EDGE, [[0.1, 0.1], [0.1, 0.1]]), (422, "VALIDATION_FAILED")),
        (site.body({"kind": "slope", "rows": [row]}), (422, "VALIDATION_FAILED")),
        (site.body(EDGE, CONTOUR[:2], sheet=foreign_sheet), (404, "NOT_FOUND")),
        (site.body(EDGE, CONTOUR[:2], template_id=str(uuid.uuid4())), (404, "NOT_FOUND")),
        (site.body(EDGE, CONTOUR[:2], template_id=for_rooms), (422, "VALIDATION_FAILED")),
    ):
        assert error(await site.send("post", "parts", body)) == expected
    assert (await site.send("put", f"parts/{uuid.uuid4()}", site.body(EDGE))).status_code == 404
    assert await site.rows() == []


async def test_uncalibrated_sheet_keeps_the_part_without_an_area(site: Underground) -> None:
    sheet = {"revision_id": site.revision_id, "page_index": 1}
    edge = await site.add(EDGE, CONTOUR[:2], sheet=sheet)
    assert edge["area_m2"] is None and edge["reasons"] == ["calibration_missing"]


async def test_part_limit(site: Underground, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.cad_underground_write.MAX_PARTS", 1)
    part = await site.add({"kind": "slab"})
    over = await site.send("post", "parts", site.body(EDGE))
    assert error(over) == (422, "VALIDATION_FAILED")
    replaced = await site.send("put", f"parts/{part['id']}", site.body({"kind": "slab"}))
    assert replaced.status_code == 200


async def test_roof_upstand_and_ready_rows(site: Underground) -> None:
    """Завод принятого кровельного состава и вход сборки объёмов."""
    template_id = await site.template(upstand_mm=None)
    await site.add({"kind": "slab"}, template_id=template_id)
    await site.add({"kind": "yard_wall"}, CONTOUR[:2])
    project = uuid.UUID(site.project_id)
    layers = [{"work": "Ковёр", "upstand_mm": 300}]
    roof = CadRoofTemplate(project_id=project, name="Кровля 1", layers=layers)
    site.session.add(roof)
    await site.session.flush()
    place = {"revision_id": uuid.UUID(site.revision_id), "page_index": 0, "view": 0}
    place |= {"x_norm": 0.5, "y_norm": 0.5, "area_mm2": 10, "source": "facets"}
    decision = CadRoofDecision(
        project_id=project, template_id=roof.id, decision="excluded", **place
    )
    site.session.add(decision)
    await site.session.commit()
    assert "roof_upstand" not in {item["code"] for item in (await site.read())["warnings"]}
    decision.decision = "accepted"
    await site.session.commit()
    names = {item["code"]: item["names"] for item in (await site.read())["warnings"]}
    assert names["roof_upstand"] == ["Кровля 1"]

    loaded = await cad_underground.load_underground(site.session, project_id=project)
    (row,) = loaded.rows
    assert row.kind == "slab" and row.area_m2 == pytest.approx(SLAB_M2, rel=1e-5)
    assert row.incomplete and loaded.ledger.incomplete


# --------------------------------------------------------------------------- доступ


async def test_routes_are_closed_by_flag_role_and_workspace(
    site: Underground, build_api: Callable[..., AsyncClient], second_workspace: Workspace
) -> None:
    second_id = second_workspace.id
    part = await site.add({"kind": "slab"})
    seen = {"seen_sha256": (await site.read())["sha256"]}
    item = f"{site.url}/parts/{part['id']}"
    decisions = seen | {"part_ids": [part["id"]], "decision": "excluded"}
    calls: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", site.url, None),
        ("put", f"{site.url}/settings", seen | {"raise_mm": 100}),
        ("post", f"{site.url}/parts", seen | site.body(EDGE)),
        ("put", f"{site.url}/parts/decisions", decisions),
        ("put", item, seen | site.body(EDGE)),
        ("delete", f"{item}?seen_sha256={seen['seen_sha256']}", None),
    ]
    async with build_api(make_context(), settings=queue_settings(flag=False)) as closed:
        for method, path, body in calls:
            response = await closed.request(method, path, json=body)
            assert error(response) == (403, "FEATURE_DISABLED"), path

    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=queue_settings()) as reader:
        for method, path, body in calls:
            response = await reader.request(method, path, json=body)
            assert response.status_code == (200 if method == "get" else 403), path

    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=queue_settings()) as foreign:
        for method, path, body in calls:
            assert (await foreign.request(method, path, json=body)).status_code == 404, path

    assert (await site.read())["sha256"] == seen["seen_sha256"]


async def test_nothing_of_another_project_can_be_used(site: Underground) -> None:
    part = await site.add({"kind": "slab"})
    other = Underground(site.api, site.session, await make_project(site.api), site.revision_id)
    # Лист, часть и состав - чужие.
    assert error(await other.send("post", "parts", other.body(EDGE))) == (404, "NOT_FOUND")
    rows = [{"shape": "strip", "length_mm": 1000, "depth_mm": 100, "angle_deg": 45, "count": 1}]
    slope = other.body({"kind": "slope", "rows": rows})
    assert (await other.send("post", "parts", slope)).status_code == 201
    mine = slope | {"template_id": await site.template()}
    assert error(await other.send("post", "parts", mine)) == (404, "NOT_FOUND")
    assert error(await other.send("put", f"parts/{part['id']}", slope)) == (404, "NOT_FOUND")
    decision = {"part_ids": [part["id"]], "decision": "excluded"}
    assert error(await other.send("put", "parts/decisions", decision)) == (404, "NOT_FOUND")
    sha = (await other.read())["sha256"]
    path = f"{other.url}/parts/{part['id']}"
    assert (await site.api.delete(path, params={"seen_sha256": sha})).status_code == 404
    assert (await site.read())["parts"][0]["decision"] == "accepted"


# --------------------------------------------------------------------------- одновременная правка


async def test_stale_ledger_is_refused(site: Underground) -> None:
    part = await site.add({"kind": "slab"})
    old = {"seen_sha256": (await site.read())["sha256"]}
    assert (await site.send("put", "settings", {"raise_mm": 200})).status_code == 200
    item = f"{site.url}/parts/{part['id']}"
    for method, path, body in (
        ("put", f"{site.url}/settings", old | {"raise_mm": 100}),
        ("post", f"{site.url}/parts", old | site.body(EDGE)),
        (
            "put",
            f"{site.url}/parts/decisions",
            old | {"part_ids": [part["id"]], "decision": None},
        ),
        ("put", item, old | site.body(EDGE)),
        ("delete", f"{item}?seen_sha256={old['seen_sha256']}", None),
    ):
        response = await site.api.request(method, path, json=body)
        assert error(response) == (409, "CAD_UNDERGROUND_OUTDATED"), path
    current = await site.read()
    assert current["settings"]["raise_mm"] == 200 and current["parts"][0]["kind"] == "slab"


async def test_two_writers_do_not_overwrite_each_other(
    site: Underground, db_engine: AsyncEngine
) -> None:
    """Вторая запись ждёт первую и видит её: отпечаток уже другой."""
    body = {"seen_sha256": (await site.read())["sha256"], "raise_mm": 100}
    project = uuid.UUID(site.project_id)
    await site.session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as other:
        await cad_waterproofing_templates.lock_waterproofing(other, project)
        writing = asyncio.create_task(site.api.put(f"{site.url}/settings", json=body))
        try:
            done, _ = await asyncio.wait({writing}, timeout=1)
            assert not done, "запись не ждёт блокировку гидроизоляции"
            params = {"kind": "slope", "rows": []}
            other.add(
                CadUndergroundPart(
                    project_id=project,
                    kind="slope",
                    name="Чужая",
                    params=params,
                    source_note="",
                    assumption=False,
                )
            )
        finally:
            await other.commit()
            response = await asyncio.wait_for(writing, 5)
    assert error(response) == (409, "CAD_UNDERGROUND_OUTDATED")
    await site.session.rollback()
    assert (await site.read())["settings"]["raise_mm"] is None
