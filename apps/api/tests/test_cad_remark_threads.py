"""Замечания CAD проекта: список, исполнитель, переписка, «Исправлено» и выгрузка (ADR-0066).

Мир тот же, что у переноса решений: успешный прогон из `test_cad_mep._parent`, новый прогон -
`test_cad_decisions_carry._new_convert` с настоящим переносом замечаний.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.auth.dev import DEV_USER_ID
from app.contracts.cad_remark_threads import CadRemarkActionWrite
from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import ApprovalStatus, JobStatus, JobType, Role
from app.errors import DomainError, ErrorCode
from app.models import (
    CadRemarkEvent,
    CadRemarkThread,
    Job,
    UserIdentity,
    Workspace,
    WorkspaceMembership,
)
from app.services import cad_decisions_carry, cad_mep, cad_remark_threads
from app.services import jobs as jobs_service
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_decisions_carry import _new_convert
from tests.test_cad_mep import (
    APPROVAL,
    PARENT_DXF,
    _parent,
    _remark,
    _sha,
    mep_settings,
    tools,  # noqa: F401  (фикстура)
)
from tests.test_performance import count_queries

SLOT = "attempt=1&page_index=0&view=1"


class World:
    """Проект с успешным прогоном CAD и действующие адреса."""

    def __init__(
        self, api: AsyncClient, session: AsyncSession, ids: tuple[str, str, str, str]
    ) -> None:
        self.api = api
        self.session = session
        self.project_id, self.revision_id, self.job_id, self.base = ids
        self.remarks = f"/api/v1/projects/{self.project_id}/cad/remarks"

    async def put(
        self, key: str, *, job_id: str | None = None, dxf: str | None = None, **patch: Any
    ) -> dict[str, Any]:
        body = _remark(dxf or _sha(PARENT_DXF))
        body.update(patch)
        response = await self.api.put(
            f"{self.base}/{job_id or self.job_id}/remarks/{key}?{SLOT}", json=body
        )
        assert response.status_code == 200, response.text
        saved: dict[str, Any] = response.json()
        return saved

    def action_url(self, key: str) -> str:
        return f"{self.remarks}/{self.revision_id}/{key}/actions"

    async def act(self, key: str, action: str, status: int = 200, **body: Any) -> dict[str, Any]:
        response = await self.api.post(self.action_url(key), json={"action": action, **body})
        assert response.status_code == status, (action, response.text)
        result: dict[str, Any] = response.json()
        return result

    async def listed(self) -> dict[str, Any]:
        response = await self.api.get(self.remarks)
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    async def items(self) -> dict[str, dict[str, Any]]:
        return {item["remark_key"]: item for item in (await self.listed())["items"]}

    async def events(self, key: str) -> list[dict[str, Any]]:
        response = await self.api.get(f"{self.remarks}/{self.revision_id}/{key}/events")
        assert response.status_code == 200, response.text
        result: list[dict[str, Any]] = response.json()
        return result

    async def next_run(self, storage: FakeObjectStorage, settings: Any, job_id: str) -> Job:
        """Новый успешный прогон той же ревизии с переносом открытых замечаний."""
        old = await self.session.get(Job, uuid.UUID(job_id))
        assert old is not None
        new = await _new_convert(self.session, storage, old, fingerprint=None)
        await cad_decisions_carry.carry_after_convert(self.session, new, settings)
        await self.session.commit()
        await self.session.refresh(new)
        return new

    async def approve(self, job_id: str) -> int:
        response = await self.api.post(f"{self.base}/{job_id}/views/0/1/approval", json=APPROVAL)
        return response.status_code


async def _world(api: AsyncClient, session: AsyncSession, storage: FakeObjectStorage) -> World:
    return World(api, session, await _parent(api, session, storage))


async def _member(
    session: AsyncSession,
    role: Role,
    name: str | None,
    *,
    user_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID = DEV_WORKSPACE_ID,
    active: bool = True,
    approval: ApprovalStatus = ApprovalStatus.APPROVED,
) -> uuid.UUID:
    if user_id is None:
        user = UserIdentity(
            issuer="idp.test",
            subject=str(uuid.uuid4()),
            email=f"{uuid.uuid4().hex[:8]}@example.com",
            display_name=name,
            is_active=active,
            approval_status=approval,
        )
        session.add(user)
        await session.flush()
        user_id = user.id
    session.add(WorkspaceMembership(workspace_id=workspace_id, user_id=user_id, role=role))
    await session.commit()
    return user_id


async def test_actions_transitions_and_history(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    await _member(db_session, Role.ENGINEER, None, user_id=DEV_USER_ID)
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")

        listed = await world.listed()
        assert listed["counts"] == {"open": 1, "fixed": 0, "closed": 0, "mine_open": 0}
        item = listed["items"][0]
        assert (item["remark_key"], item["status"], item["reviewer"]) == ("k1", "open", "Иванов")
        assert (item["page_index"], item["view"], item["attempt"]) == (0, 1, 1)
        assert item["job_id"] == world.job_id and item["revision_id"] == world.revision_id
        assert item["document"] and item["sheet_label"]
        assert item["bbox_pt"] == [10.0, 20.0, 110.0, 120.0]
        assert item["assignee"] is None and item["fixed_at"] is None and item["carried"] is False
        assert (item["comments_count"], item["last_event_at"]) == (0, None)
        assert await world.events("k1") == []

        answered = await world.act("k1", "comment", text="  Поправим  ")
        assert answered["comments_count"] == 1 and answered["last_event_at"] is not None
        await world.act("k1", "comment", 422)
        await world.act("k1", "comment", 422, text="   ")
        await world.act("k1", "comment", 422, text="я" * 4001)
        await world.act("k1", "comment", 422, text="x", author_name="Чужое имя")
        await world.act("k1", "fixed", 422, assignee_id=str(DEV_USER_ID))
        await world.act("k1", "assign", 422)
        await world.act("k1", "assign", 422, assignee_id=str(DEV_USER_ID), text="x")

        assigned = await world.act("k1", "assign", assignee_id=str(DEV_USER_ID))
        assert assigned["assignee"] == {"id": str(DEV_USER_ID), "name": "Разработчик"}
        await world.act("k1", "assign", assignee_id=str(DEV_USER_ID))  # повтор - без события
        assert (await world.listed())["counts"]["mine_open"] == 1

        # Вернуть и открыть у открытого без отметки нельзя.
        for action in ("returned", "reopen"):
            refused = await world.act("k1", action, 409)
            assert refused["detail"]["code"] == "CAD_REMARK_TRANSITION_INVALID"

        fixed = await world.act("k1", "fixed")
        assert fixed["status"] == "open" and fixed["fixed_at"] is not None
        assert fixed["fixed_by_name"] == "Проверяющий"
        await world.act("k1", "fixed", 409)
        assert (await world.listed())["counts"] == {
            "open": 0,
            "fixed": 1,
            "closed": 0,
            "mine_open": 0,
        }

        returned = await world.act("k1", "returned", text="Осталось")
        assert returned["fixed_at"] is None and returned["fixed_by_name"] is None
        await world.act("k1", "returned", 409)

        await world.act("k1", "fixed")
        closed = await world.act("k1", "close")
        assert closed["status"] == "resolved" and closed["fixed_at"] is None
        assert (await world.listed())["counts"]["closed"] == 1
        for action in ("close", "fixed", "returned"):
            await world.act("k1", action, 409)
        await world.act("k1", "comment", text="После закрытия можно")

        reopened = await world.act("k1", "reopen")
        assert reopened["status"] == "open" and reopened["fixed_at"] is None
        cleared = await world.act("k1", "assign", assignee_id=None)
        assert cleared["assignee"] is None

        events = await world.events("k1")
        assert [(event["kind"], event["text"]) for event in events] == [
            ("comment", "Поправим"),
            ("assigned", "Разработчик"),
            ("fixed", None),
            ("returned", "Осталось"),
            ("fixed", None),
            ("closed", None),
            ("comment", "После закрытия можно"),
            ("reopened", None),
            ("assigned", None),
        ]
        assert {event["author_name"] for event in events} == {"Проверяющий"}
        assert {event["author_id"] for event in events} == {str(DEV_USER_ID)}

        await world.act("нет", "comment", 404, text="x")
        missing = f"{world.remarks}/{world.revision_id}/no-such/events"
        assert (await api.get(missing)).status_code == 404


async def test_legacy_put_and_delete_keep_the_thread_consistent(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")
        await world.put("k1", comment="Правка без смены статуса")
        assert await world.events("k1") == []
        await world.act("k1", "fixed")

        await world.put("k1", status="resolved")
        item = (await world.items())["k1"]
        assert item["status"] == "resolved" and item["fixed_at"] is None
        await world.put("k1", status="open")
        item = (await world.items())["k1"]
        assert item["status"] == "open" and item["fixed_at"] is None
        assert [e["kind"] for e in await world.events("k1")] == ["fixed", "closed", "reopened"]

        removed = await api.delete(f"{world.base}/{world.job_id}/remarks/k1?{SLOT}")
        assert removed.status_code == 204
        assert await world.items() == {}
        assert len(await world.events("k1")) == 3


async def test_history_survives_carry_and_fixed_blocks_approval(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = mep_settings(tools, tmp_path)
    await _member(db_session, Role.ENGINEER, None, user_id=DEV_USER_ID)
    async with build_api(make_context(), settings=settings) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")
        await world.act("k1", "assign", assignee_id=str(DEV_USER_ID))
        await world.act("k1", "comment", text="Смотрю")
        before = await world.act("k1", "fixed")
        assert await world.approve(world.job_id) == 409

        new = await world.next_run(fake_storage, settings, world.job_id)
        items = (await world.listed())["items"]
        assert [item["remark_key"] for item in items] == ["k1"]
        item = items[0]
        assert item["job_id"] == str(new.id) and item["carried"] is True
        assert item["assignee"] == before["assignee"]
        assert item["fixed_at"] == before["fixed_at"] and item["comments_count"] == 1
        assert [e["kind"] for e in await world.events("k1")] == ["assigned", "comment", "fixed"]

        refused = await api.post(f"{world.base}/{new.id}/views/0/1/approval", json=APPROVAL)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "CAD_OPEN_REMARKS"
        await world.act("k1", "close")
        assert await world.approve(str(new.id)) == 201


async def test_old_runs_are_hidden_and_deleted_does_not_resurface(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = mep_settings(tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        world = await _world(api, db_session, fake_storage)
        for key in ("kept", "deleted", "closed-old", "closed-later"):
            await world.put(key)
        await world.act("closed-old", "close")

        second = await world.next_run(fake_storage, settings, world.job_id)
        items = await world.items()
        assert set(items) == {"kept", "deleted", "closed-old", "closed-later"}
        assert items["kept"]["job_id"] == str(second.id)
        # Закрытое не переносится: его последняя строка - на прежнем прогоне.
        assert items["closed-old"]["job_id"] == world.job_id

        url = f"{world.base}/{second.id}/remarks/deleted?{SLOT}"
        assert (await api.delete(url)).status_code == 204
        await world.act("closed-later", "close")
        third = await world.next_run(fake_storage, settings, str(second.id))

        items = await world.items()
        assert set(items) == {"kept", "closed-old", "closed-later"}
        assert items["kept"]["job_id"] == str(third.id)
        assert items["closed-later"]["job_id"] == str(second.id)
        assert items["closed-later"]["status"] == "resolved"
        await world.act("deleted", "comment", 404, text="x")

        # Открыть заново закрытое на прежнем прогоне нельзя: открытое там никто бы не увидел.
        refused = await world.act("closed-old", "reopen", 409)
        assert "прежнем расчёте" in refused["detail"]["message"]
        await world.act("closed-old", "comment", text="Ответить можно")
        assert (await world.items())["closed-old"]["status"] == "resolved"


async def test_route_remarks_stay_listed_while_routes_are_recomputed(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        route = await jobs_service.enqueue(
            db_session,
            job_type=JobType.CAD_MEP_ROUTE,
            workspace_id=DEV_WORKSPACE_ID,
            project_id=uuid.UUID(world.project_id),
            idempotency_key=f"route-test:{uuid.uuid4()}",
            payload={
                "revision_id": world.revision_id,
                "parent_job_id": world.job_id,
                "page_index": 0,
                "view": 1,
                "cad_result": {"attempt": 1, "artifacts": []},
            },
        )
        route_id = route.id

        async def state(status: JobStatus, attempt: int) -> None:
            await db_session.execute(
                update(Job).where(Job.id == route_id).values(status=status, attempt=attempt)
            )
            await db_session.commit()
            db_session.expire_all()

        await state(JobStatus.SUCCEEDED, 1)
        response = await api.put(f"{world.base}/{route_id}/remarks/r1?{SLOT}", json=_remark(None))
        assert response.status_code == 200, response.text
        assert (await world.items())["r1"]["job_id"] == str(route_id)

        job = await db_session.get(Job, route_id)
        assert job is not None
        await cad_mep._copy_open_remarks(
            db_session, job=job, from_attempt=1, to_attempt=2, page_index=0, view=1
        )
        for status, attempt in (
            (JobStatus.QUEUED, 1),
            (JobStatus.RUNNING, 2),
            (JobStatus.FAILED, 2),
        ):
            await state(status, attempt)
            assert (await world.items())["r1"]["attempt"] == 2, status


async def test_repeated_fixed_is_serialized_by_the_row_lock(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")
    await db_session.commit()
    factory = async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)
    actor = cad_remark_threads.Actor(DEV_USER_ID, "Проверяющий")

    async def fixed(session: AsyncSession) -> None:
        await cad_remark_threads.apply_action(
            session,
            workspace_id=DEV_WORKSPACE_ID,
            project_id=uuid.UUID(world.project_id),
            revision_id=uuid.UUID(world.revision_id),
            remark_key="k1",
            body=CadRemarkActionWrite(action="fixed"),
            actor=actor,
        )

    async with factory() as first, factory() as second:
        await fixed(first)
        repeat = asyncio.create_task(fixed(second))
        await asyncio.sleep(0.5)
        assert not repeat.done(), "повтор обязан ждать блокировку первого"
        await first.commit()
        with pytest.raises(DomainError) as refused:
            await repeat
        assert refused.value.code is ErrorCode.CAD_REMARK_TRANSITION_INVALID
        await second.rollback()

    assert await db_session.scalar(select(func.count()).select_from(CadRemarkThread)) == 1
    assert await db_session.scalar(select(func.count()).select_from(CadRemarkEvent)) == 1


async def test_rights_foreign_workspace_and_flag(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    settings = mep_settings(tools, tmp_path)
    # До `_world`: он сбрасывает объекты сессии, и ленивое чтение после него невозможно.
    second_id = second_workspace.id
    async with build_api(make_context(), settings=settings) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")
    events = f"{world.remarks}/{world.revision_id}/k1/events"
    reads = (world.remarks, f"{world.remarks}.xlsx", f"{world.remarks}/assignees", events)
    comment = {"action": "comment", "text": "x"}

    async with build_api(make_context(Role.VIEWER), settings=settings) as api:
        for url in reads:
            assert (await api.get(url)).status_code == 200, url
        assert (await api.post(world.action_url("k1"), json=comment)).status_code == 403
    for role in (Role.REVIEWER, Role.ENGINEER):
        async with build_api(make_context(role), settings=settings) as api:
            assert (await api.post(world.action_url("k1"), json=comment)).status_code == 200

    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=settings) as api:
        for url in reads:
            assert (await api.get(url)).status_code == 404, url
        assert (await api.post(world.action_url("k1"), json=comment)).status_code == 404

    async with build_api(make_context(), settings=mep_settings(tools, tmp_path, flag=False)) as api:
        for url in reads:
            response = await api.get(url)
            assert response.status_code == 403, url
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"


async def test_assignees_come_from_the_workspace_only(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    engineer = await _member(db_session, Role.ENGINEER, "Яковлев")
    reviewer = await _member(db_session, Role.REVIEWER, None)
    viewer = await _member(db_session, Role.VIEWER, "Читатель")
    disabled = await _member(db_session, Role.ENGINEER, "Уволен", active=False)
    pending = await _member(db_session, Role.ENGINEER, "Заявка", approval=ApprovalStatus.PENDING)
    foreign = await _member(db_session, Role.ENGINEER, "Сосед", workspace_id=second_workspace.id)
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k1")
        response = await api.get(f"{world.remarks}/assignees")
        assert response.json() == [
            {"id": str(reviewer), "name": "Без имени"},
            {"id": str(engineer), "name": "Яковлев"},
        ]
        assert "@" not in response.text
        for user_id in (viewer, disabled, pending, foreign, uuid.uuid4()):
            refused = await world.act("k1", "assign", 422, assignee_id=str(user_id))
            assert refused["detail"]["code"] == "CAD_REMARK_ASSIGNEE_INVALID"
        assert (await world.items())["k1"]["assignee"] is None


async def test_xlsx_is_readable_and_text_is_not_a_formula(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    await _member(db_session, Role.ENGINEER, None, user_id=DEV_USER_ID)
    formula = '=HYPERLINK("http://x";"y")'
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("a", comment=formula, reviewer="@Иванов")
        await world.put("b", comment="+1\u000b стена")
        await world.put("c", comment="-2")
        await world.act("a", "assign", assignee_id=str(DEV_USER_ID))
        await world.act("a", "comment", text="Первый")
        await world.act("a", "comment", text="=1+1")
        await world.act("b", "fixed")
        await world.act("c", "close")

        response = await api.get(f"{world.remarks}.xlsx")
        assert response.status_code == 200, response.text
        assert "cad-remarks.xlsx" in response.headers["content-disposition"]

    sheet = load_workbook(BytesIO(response.content))["Замечания"]
    rows = {row[5].value: row for row in sheet.iter_rows(min_row=2)}
    assert [cell.value for cell in sheet[1]] == [
        "№",
        "Документ",
        "Лист",
        "Вид",
        "Тип",
        "Замечание",
        "Статус",
        "Исполнитель",
        "Автор",
        "Создано (UTC)",
        "Обновлено (UTC)",
        "Последний ответ",
    ]
    first = rows[formula]
    assert first[5].data_type == "s" and first[11].value == "=1+1" and first[11].data_type == "s"
    assert first[4].value == "Трасса" and first[7].value == "Разработчик"
    assert first[8].value == "@Иванов" and first[8].data_type == "s"
    assert first[6].value == "Открыто" and first[9].is_date
    assert rows["+1 стена"][6].value == "Исправлено, сверьте"
    assert rows["-2"][6].value == "Закрыто"
    assert not any(cell.data_type == "f" for row in sheet.iter_rows() for cell in row)
    assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == "A1:L4"


async def test_query_count_does_not_grow_with_remarks(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    tools: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    async with build_api(make_context(), settings=mep_settings(tools, tmp_path)) as api:
        world = await _world(api, db_session, fake_storage)
        await world.put("k0")
        await world.act("k0", "comment", text="x")

        async def measure() -> tuple[int, int, int]:
            await world.listed()  # прогрев кэшей флагов
            with count_queries(db_engine) as listed:
                items = (await world.listed())["items"]
            with count_queries(db_engine) as exported:
                assert (await api.get(f"{world.remarks}.xlsx")).status_code == 200
            return len(items), len(listed), len(exported)

        one = await measure()
        for index in range(1, 12):
            await world.put(f"k{index}")
            await world.act(f"k{index}", "comment", text="x")
        many = await measure()
    assert one[0] == 1 and many[0] == 12
    assert many[1:] == one[1:], (one, many)
