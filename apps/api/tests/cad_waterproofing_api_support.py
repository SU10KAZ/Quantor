"""Лист с помещениями за настоящими маршрутами: движок подменён заглушкой (ADR-0072)."""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import (
    CadWetRoomDecision,
    Job,
)
from app.services.cad_finishes import FinishFrame
from app.services.cad_roof_geometry import mm_to_norm
from tests.cad_waterproofing_support import (
    BATH,
    LAUNDRY,
    MEMBRANE,
    block,
    rect,
    room,
)
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_constructions_api import (
    STUB,
    _ready_sheet,
    _url,
    walls_settings,
)
from tests.test_cad_mep import FOLDER
from tests.test_cad_roof import _rerun

# Кадр заглушки родителя: лист А3, начало 10;20 pt, 35,2778 мм на точку.
FRAME = FinishFrame(1190.55, 841.89, (10.0, 20.0), 35.2778)
WET_STUB = STUB.replace(
    "out = pathlib.Path(args.out)\n",
    'extra = here / "extra.json"\n'
    "if extra.exists():\n"
    '    doc["rooms"] = json.loads(extra.read_text(encoding="utf-8"))\n'
    "out = pathlib.Path(args.out)\n",
)
assert WET_STUB != STUB
DOUBTFUL = room(
    "r009", (19000, -4000, 21000, -1000), "С/У", status="check", reasons=["area_mismatch"]
)


@dataclass
class Wet:
    """Лист с помещениями: запись - по отпечатку ведомости, которую только что прочитали."""

    api: AsyncClient
    session: AsyncSession
    storage: FakeObjectStorage
    settings: Settings
    tools: Path
    project_id: str
    job_id: str

    @property
    def url(self) -> str:
        return _url(self.project_id, self.job_id, "wet-rooms")

    @property
    def templates(self) -> str:
        return f"/api/v1/projects/{self.project_id}/cad/waterproofing-templates"

    async def read(self) -> dict[str, Any]:
        response = await self.api.get(self.url)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def sha(self) -> str:
        return str((await self.read())["walls_sha256"])

    async def template(self, **extra: Any) -> str:
        response = await self.api.post(self.templates, json=MEMBRANE | extra)
        assert response.status_code == 201, response.text
        return str(response.json()["id"])

    async def decide(self, *items: dict[str, Any]) -> Response:
        body = {"walls_sha256": await self.sha(), "decisions": list(items)}
        return await self.api.put(f"{self.url}/decisions", json=body)

    async def delete(self, tail: str) -> Response:
        return await self.api.delete(
            f"{self.url}/{tail}", params={"walls_sha256": await self.sha()}
        )

    async def draw(self, box: tuple[float, float, float, float], **extra: Any) -> Response:
        points = [mm_to_norm((x, y), FRAME) for x, y in rect(*box)]
        body = {
            "walls_sha256": await self.sha(),
            "mark": "т-0",
            "name": "С/У",
            "contour": [[point.x, point.y] for point in points],
            "edges": [{"index": 0, "kind": "door"}],
            "room_class": "bathroom",
            "owner": "apartment",
        }
        return await self.api.post(f"{self.url}/manual", json=body | extra)

    async def engine(self, rooms: Any) -> None:
        """Новый прогон конструкций с другим блоком помещений."""
        set_rooms(self.tools, rooms)
        await _rerun(
            self.api, self.session, self.storage, self.settings, self.project_id, self.job_id
        )

    async def page(self, bbox: list[float] | None, views: Sequence[int] = (1,)) -> None:
        """Виды страницы в итоге преобразования и границы первого вида, мм."""
        self.session.expire_all()
        job = await self.session.get(Job, uuid.UUID(self.job_id))
        assert job is not None
        payload = copy.deepcopy(job.payload)
        result = payload["cad_result"]
        (page,) = result["pages"]
        page["views"] = [page["views"][0] | {"view": view} for view in views]
        name = f"{FOLDER}/preview.json"
        key = next(item["key"] for item in result["artifacts"] if item["name"] == name)
        body = json.dumps({} if bbox is None else {"bbox": bbox}).encode()
        await self.storage.put_bytes(key, body, content_type="application/json")
        await self.session.execute(update(Job).where(Job.id == job.id).values(payload=payload))
        await self.session.commit()

    async def rows(self) -> list[CadWetRoomDecision]:
        self.session.expire_all()
        return list(await self.session.scalars(select(CadWetRoomDecision)))


EXCLUDED = {"decision": "excluded"}


def set_rooms(tools: Path, rooms: Any) -> None:
    extra = tools / "extra.json"
    if rooms is None:
        extra.unlink(missing_ok=True)
    else:
        extra.write_text(json.dumps(rooms, ensure_ascii=False), encoding="utf-8")


def accept(room_id: str, template_id: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"room_id": room_id, "decision": "accepted", "template_id": template_id, **extra}


def codes(sheet: dict[str, Any]) -> set[str]:
    return {warning["code"] for warning in sheet["warnings"]}


def error(response: Response) -> tuple[int, str]:
    return response.status_code, str(response.json()["detail"]["code"])


@pytest.fixture
async def wet(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    walls_tools: Path,
    tmp_path: Path,
) -> AsyncIterator[Wet]:
    settings = walls_settings(walls_tools, tmp_path)
    (walls_tools / "run_walls.py").write_text(WET_STUB, encoding="utf-8")
    set_rooms(walls_tools, block(BATH, LAUNDRY, DOUBTFUL))
    async with build_api(make_context(), settings=settings) as api:
        project_id, _rev, job_id, _walls = await _ready_sheet(
            api, db_session, fake_storage, settings
        )
        yield Wet(api, db_session, fake_storage, settings, walls_tools, project_id, job_id)
