"""Снимок модели здания (ADR-0077): доступ, права, формат, предел, запись, 304 и замена."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import Role
from app.main import create_app
from app.models import Project, Workspace
from app.services.building_snapshot import MAX_SNAPSHOT_BYTES
from tests.conftest import FakeObjectStorage, clean_settings, make_context

WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8L-picture"
PNG = b"\x89PNG\r\n\x1a\n-picture"


def _url(project_id: uuid.UUID) -> str:
    return f"/api/v1/projects/{project_id}/cad/building3d/snapshot"


def _on(*, flag: bool = True) -> Settings:
    return clean_settings(feature_flags="cad.export=true" if flag else "")


def _type(media: str) -> dict[str, str]:
    return {"content-type": media}


async def _project(session: AsyncSession) -> uuid.UUID:
    project = Project(workspace_id=DEV_WORKSPACE_ID, name="Дом")
    session.add(project)
    await session.commit()
    return project.id


def test_routes_are_in_openapi_with_binary_body() -> None:
    paths = create_app(clean_settings()).openapi()["paths"]
    path = paths["/api/v1/projects/{project_id}/cad/building3d/snapshot"]
    assert set(path) == {"get", "put"}
    assert set(path["put"]["requestBody"]["content"]) == {"image/webp", "image/png"}


async def test_write_read_revalidate_and_replace(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project_id = await _project(db_session)
    async with build_api(make_context(), settings=_on()) as api:
        missing = await api.get(_url(project_id))
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "BUILDING_SNAPSHOT_NOT_FOUND"

        written = await api.put(_url(project_id), content=WEBP, headers=_type("image/webp"))
        assert written.status_code == 204
        first = await api.get(_url(project_id))
        assert first.status_code == 200 and first.content == WEBP
        assert first.headers["content-type"] == "image/webp"
        assert first.headers["x-content-type-options"] == "nosniff"
        assert first.headers["cache-control"] == "private, no-cache"
        etag = first.headers["etag"]

        same = await api.get(_url(project_id), headers={"if-none-match": etag})
        assert same.status_code == 304 and same.content == b""
        assert same.headers["etag"] == etag

        await api.put(_url(project_id), content=PNG, headers=_type("image/png"))
        replaced = await api.get(_url(project_id), headers={"if-none-match": etag})
        assert replaced.status_code == 200 and replaced.content == PNG
        assert replaced.headers["content-type"] == "image/png"
        assert replaced.headers["etag"] != etag
    # Один объект на проект: замена не копит файлы.
    assert list(fake_storage.objects) == [f"models/{project_id}/building-snapshot"]


async def test_only_images_up_to_the_limit_are_accepted(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project_id = await _project(db_session)

    async def endless() -> AsyncIterator[bytes]:
        yield WEBP
        for _ in range(3):
            yield b"0" * (MAX_SNAPSHOT_BYTES // 2)

    async with build_api(make_context(), settings=_on()) as api:
        for content, media, status, code in (
            (b"<svg/>", "image/svg+xml", 415, "UNSUPPORTED_FILE_TYPE"),
            (b"GIF89a", "image/webp", 415, "UNSUPPORTED_FILE_TYPE"),
            (PNG, "image/webp", 415, "MIME_MISMATCH"),
            (b"", "image/webp", 400, "EMPTY_FILE"),
            (WEBP + b"0" * MAX_SNAPSHOT_BYTES, "image/webp", 413, "UPLOAD_TOO_LARGE"),
        ):
            response = await api.put(_url(project_id), content=content, headers=_type(media))
            assert (response.status_code, response.json()["detail"]["code"]) == (status, code)
        # Без `Content-Length`: предел проверяется по ходу чтения.
        streamed = await api.put(_url(project_id), content=endless(), headers=_type("image/webp"))
        assert streamed.status_code == 413
    assert fake_storage.objects == {}


async def test_flag_rights_and_workspace_boundary(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    second_workspace: Workspace,
) -> None:
    second_id = second_workspace.id
    project_id = await _project(db_session)
    headers = _type("image/webp")
    async with build_api(make_context(), settings=_on(flag=False)) as closed:
        for response in (
            await closed.get(_url(project_id)),
            await closed.put(_url(project_id), content=WEBP, headers=headers),
        ):
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"

    viewer = make_context(Role.VIEWER, platform_admin=False)
    async with build_api(viewer, settings=_on()) as reader:
        refused = await reader.put(_url(project_id), content=WEBP, headers=headers)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "PERMISSION_DENIED"
        assert (await reader.get(_url(project_id))).status_code == 404

    async with build_api(make_context(), settings=_on()) as api:
        assert (await api.put(_url(project_id), content=WEBP, headers=headers)).status_code == 204
    stored = dict(fake_storage.objects)

    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=_on()) as foreign:
        read = await foreign.get(_url(project_id))
        assert read.status_code == 404 and read.json()["detail"]["code"] == "NOT_FOUND"
        written = await foreign.put(_url(project_id), content=PNG, headers=_type("image/png"))
        assert written.status_code == 404
    assert fake_storage.objects == stored


async def test_kr_snapshot_is_isolated_from_legacy_tabs(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project_id = await _project(db_session)
    url = _url(project_id)
    kr = {"X-Quantor-Snapshot": "kr-v1"}
    async with build_api(make_context(), settings=_on()) as api:
        assert (await api.put(url, content=PNG, headers=_type("image/png"))).status_code == 204
        assert (await api.get(url, headers=kr)).status_code == 404
        assert (
            await api.put(url, content=WEBP, headers={**kr, **_type("image/webp")})
        ).status_code == 204
        assert (await api.put(url, content=PNG, headers=_type("image/png"))).status_code == 204
        result = await api.get(url, headers=kr)
        assert result.content == WEBP
        assert "X-Quantor-Snapshot" in result.headers["vary"]
        assert (await api.get(url)).content == PNG
