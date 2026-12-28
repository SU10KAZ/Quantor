"""Состояние листов по этажам и счётчики списка проектов: те же листы, что в сводке CAD."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.contracts.cad_constructions import CadSheetFloorTitle
from app.domain import JobStatus, JobType
from app.models import Job, Project, SheetPassport, Workspace
from app.models.cad_monolith import CadMonolithSheet
from app.services.cad_floor_states import place_of
from tests.conftest import FakeObjectStorage, make_context
from tests.doc_questions_support import add_pdf, make_project
from tests.test_cad_queue import queue_settings
from tests.test_cad_summary import add_sheets, child_job, convert_job, summary_url
from tests.test_performance import count_queries

COUNTS_URL = "/api/v1/cad/project-counts"
COUNT_FIELDS = tuple(
    f"sheets_{name}" for name in ("total", "done", "review", "failed", "running", "idle")
)


def floors_url(project_id: str) -> str:
    return f"/api/v1/projects/{project_id}/cad/floors"


def passport(revision_id: uuid.UUID, project_id: str, page: int, **fields: Any) -> SheetPassport:
    return SheetPassport(
        revision_id=revision_id,
        project_id=uuid.UUID(project_id),
        page_index=page,
        file_name="том.pdf",
        **fields,
    )


def _levels(title: CadSheetFloorTitle | None, **fields: Any) -> list[tuple[int | None, str]]:
    row = SheetPassport(**fields) if fields else None
    return list(place_of(title, row).levels)


def test_floor_is_taken_from_the_title_then_from_the_passport() -> None:
    title = CadSheetFloorTitle(corps="2", floors=["5", "7"])
    # Перечисление этажей заголовка - не диапазон, паспорт его не расширяет.
    named = _levels(title, level_from_ordinal=5, level_to_ordinal=7)
    assert named == [(5, "5 этаж"), (7, "7 этаж")]
    # Диапазон паспорта раскрывается, нулевого этажа нет.
    ranged = _levels(None, level_from_ordinal=-1, level_to_ordinal=2)
    assert [floor for floor, _label in ranged] == [-1, 1, 2]


def test_level_without_a_number_keeps_its_name_and_nothing_is_guessed() -> None:
    assert _levels(CadSheetFloorTitle(kind="roof")) == [(None, "кровля")]
    assert _levels(None, level_from="Цоколь") == [(None, "цоколь")]
    assert _levels(CadSheetFloorTitle(kind="floor")) == []
    assert _levels(None) == []
    # Слишком широкий диапазон - ошибка разбора паспорта, а не сто этажей.
    assert _levels(None, level_from="1 этаж", level_from_ordinal=1, level_to_ordinal=100) == []


@pytest.mark.parametrize(
    ("corps", "building", "expected"),
    [("2", "2", ("2", "1")), (None, "2", ("2", "1")), ("3", "2", ("3", None))],
)
def test_section_of_another_building_is_not_borrowed(
    corps: str | None, building: str, expected: tuple[str | None, str | None]
) -> None:
    row = SheetPassport(building=building, section="1")
    group = place_of(CadSheetFloorTitle(corps=corps, floors=["1"]), row).group
    assert (group[2], group[3]) == expected


async def test_floors_repeat_the_summary_and_name_the_next_sheet(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        project_id = await make_project(api)
        pid = uuid.UUID(project_id)
        ar = await add_pdf(db_session, fake_storage, project_id, "АР План.pdf")
        add_sheets(db_session, ar.id, [f"План {n}" for n in range(1, 6)])
        converts = [
            convert_job(
                db_session,
                workspace_id=workspace_id,
                project_id=pid,
                revision_id=ar.id,
                pages=[page],
                status=status,
            )
            for page, status in enumerate(
                (JobStatus.SUCCEEDED, JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.QUEUED)
            )
        ]
        await db_session.flush()
        # Заголовок плана - из итога cad_walls: стр. 1 - этаж 10, стр. 2 - типовой лист 2-3.
        for page, floors in ((0, ["10"]), (1, ["2", "3"])):
            walls = child_job(
                db_session,
                parent=converts[page],
                job_type=JobType.CAD_WALLS,
                page_index=page,
                status=JobStatus.SUCCEEDED,
            )
            title = {"corps": "2", "section": None, "floors": floors, "kind": "floor"}
            walls.payload = {
                **walls.payload,
                "cad_result": {"attempt": 1, "floor_title": title},
            }
            child_job(
                db_session,
                parent=converts[page],
                job_type=JobType.CAD_ZONES,
                page_index=page,
                status=JobStatus.SUCCEEDED,
            )
        kr = await add_pdf(db_session, fake_storage, project_id, "КР Плиты.pdf")
        add_sheets(db_session, kr.id, ["1", "2"])
        for page, status in ((1, "approved"), (2, "ready")):
            db_session.add(
                CadMonolithSheet(
                    workspace_id=workspace_id,
                    project_id=pid,
                    revision_id=kr.id,
                    page_index=page,
                    sheet_kind="horizontal",
                    extraction_mode="vector_hatch",
                    mask_status=status,
                    polygons_storage_key="test/masks.json",
                    counts={"slabs": 1},
                    title=f"Схема {page}",
                )
            )
        level = {"building": "10", "level_from": "2 этаж", "level_to": "2 этаж"}
        db_session.add_all(
            [
                # Стр. 3 отказала, этаж известен из паспорта; у стр. 4 паспорт отклонён человеком.
                passport(ar.id, project_id, 2, building="2", level_from="кровля"),
                passport(ar.id, project_id, 3, building="2", status="rejected", level_from="1"),
                # Лист КР того же этажа другого корпуса: в CAD страницы с 0.
                passport(kr.id, project_id, 0, level_from_ordinal=2, level_to_ordinal=2, **level),
                passport(kr.id, project_id, 1, level_from_ordinal=2, level_to_ordinal=2, **level),
            ]
        )
        await db_session.commit()

        response = await api.get(floors_url(project_id))
        assert response.status_code == 200, response.text
        body = response.json()
        # «Корп. 2» раньше «Корп. 10»; этажи - снизу вверх, кровля сверху.
        assert [group["label"] for group in body["groups"]] == ["Корп. 2", "Корп. 10"]
        second, tenth = body["groups"]
        assert [(f["floor"], f["label"]) for f in second["floors"]] == [
            (2, "2 этаж"),
            (3, "3 этаж"),
            (10, "10 этаж"),
            (None, "кровля"),
        ]
        assert [f["sheets"][0]["page_index"] for f in second["floors"]] == [1, 1, 0, 2]
        assert second["floors"][3]["sheets_failed"] == 1
        (floor,) = tenth["floors"]
        assert (floor["sheets_total"], floor["sheets_done"], floor["sheets_review"]) == (2, 1, 1)
        assert [(s["state"], s["title"], s["section"]) for s in floor["sheets"]] == [
            ("done", "Схема 1", "kr"),
            ("review", "Схема 2", "kr"),
        ]
        assert [(s["page_index"], s["state"]) for s in body["unknown_floor"]] == [
            (3, "running"),
            (4, "idle"),
        ]
        # Лист этажей 2-3 в счётчиках проекта один: числа те же, что в сводке.
        summary = (await api.get(summary_url(project_id))).json()
        assert {key: body[key] for key in COUNT_FIELDS} == {
            key: summary[key] for key in COUNT_FIELDS
        }
        assert body["sheets_total"] == 7
        # Нижний этаж первого корпуса, хотя его страница и не первая в документе.
        following = body["next_review"]
        assert (following["revision_id"], following["page_index"]) == (str(ar.id), 1)
        assert following["sheet_id"] and following["document_id"] == str(ar.document_id)

        counts = await api.get(COUNTS_URL, params={"project_id": project_id})
        assert counts.json() == [
            {"project_id": project_id, **{key: summary[key] for key in COUNT_FIELDS}}
        ]


async def test_floors_and_counts_are_closed_by_flag_and_workspace(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    stranger = Project(workspace_id=second_workspace.id, name="Чужой")
    db_session.add(stranger)
    await db_session.commit()
    foreign = str(stranger.id)
    async with build_api(make_context(), settings=queue_settings()) as api:
        own = await make_project(api)
        assert (await api.get(floors_url(foreign))).status_code == 404
        empty = (await api.get(floors_url(own))).json()
        assert empty["groups"] == [] and empty["next_review"] is None
        # Чужой проект не выдаёт себя ни строкой, ни ошибкой; повтор в запросе - одна строка.
        counts = await api.get(COUNTS_URL, params={"project_id": [foreign, own, own]})
        assert counts.status_code == 200, counts.text
        assert [row["project_id"] for row in counts.json()] == [own]
        assert (await api.get(COUNTS_URL)).status_code == 422
        many = [str(uuid.uuid4()) for _ in range(51)]
        assert (await api.get(COUNTS_URL, params={"project_id": many})).status_code == 422
    async with build_api(make_context(), settings=queue_settings(flag=False)) as api:
        for url in (floors_url(own), f"{COUNTS_URL}?project_id={own}"):
            response = await api.get(url)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
    async with build_api() as api:
        for url in (floors_url(own), f"{COUNTS_URL}?project_id={own}"):
            assert (await api.get(url)).status_code == 401


async def test_query_count_does_not_grow_with_projects(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    workspace_id: uuid.UUID,
) -> None:
    async with build_api(make_context(), settings=queue_settings()) as api:
        projects: list[str] = []
        for index in range(6):
            project_id = await make_project(api)
            projects.append(project_id)
            for name in ("АР План.pdf", "КР План.pdf"):
                revision = await add_pdf(db_session, fake_storage, project_id, name)
                add_sheets(db_session, revision.id, ["План 1", "План 2"])
                job: Job = convert_job(
                    db_session,
                    workspace_id=workspace_id,
                    project_id=uuid.UUID(project_id),
                    revision_id=revision.id,
                    pages=[0],
                    status=JobStatus.FAILED if index % 2 else JobStatus.QUEUED,
                )
                db_session.add(
                    CadMonolithSheet(
                        workspace_id=workspace_id,
                        project_id=uuid.UUID(project_id),
                        revision_id=revision.id,
                        page_index=2,
                        sheet_kind="horizontal",
                        extraction_mode="vector_hatch",
                        mask_status="pending",
                    )
                )
                assert job.payload["revision_id"] == str(revision.id)
        await db_session.commit()

        async def measure(ids: list[str]) -> tuple[int, list[dict[str, Any]]]:
            await api.get(COUNTS_URL, params={"project_id": ids})  # прогрев кэша флагов
            with count_queries(db_engine) as statements:
                response = await api.get(COUNTS_URL, params={"project_id": ids})
            assert response.status_code == 200, response.text
            return len(statements), response.json()

        one, _rows = await measure(projects[:1])
        six, rows = await measure(projects)
        assert one == six, (one, six)
        assert six <= 14
        # Листы проектов не смешиваются.
        assert [row["project_id"] for row in rows] == projects
        assert [(r["sheets_total"], r["sheets_failed"], r["sheets_running"]) for r in rows] == [
            (4, 0, 2),
            (4, 2, 0),
        ] * 3
