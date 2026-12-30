"""Снимок модели здания: картинка для главной (ADR-0077).

Снимок делает браузер со своей сцены «Здания»; сервер хранит один файл на проект в объектном
хранилище. Это только иллюстрация: ни в расчёт, ни в итоги обмера, ни в выпуск базы она не входит,
величины из неё не читаются.
"""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Final

from app.errors import DomainError, ErrorCode
from app.models import Project
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError
from app.storage.keys import building_snapshot_key

MAX_SNAPSHOT_BYTES: Final = 1024 * 1024
MEDIA_TYPES: Final = ("image/webp", "image/png")
_PNG: Final = b"\x89PNG\r\n\x1a\n"


@dataclass(frozen=True, slots=True)
class BuildingSnapshot:
    data: bytes
    media_type: str

    @property
    def etag(self) -> str:
        return f'"{hashlib.sha256(self.data).hexdigest()}"'


def media_type_of(data: bytes) -> str | None:
    """Формат по сигнатуре: заголовку клиента не верим."""
    if data.startswith(_PNG):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _too_large() -> DomainError:
    return DomainError(
        ErrorCode.UPLOAD_TOO_LARGE, f"Снимок модели больше {MAX_SNAPSHOT_BYTES} байт"
    )


async def receive(
    chunks: AsyncIterator[bytes], *, declared_type: str, declared_size: int | None
) -> BuildingSnapshot:
    """Тело запроса потоком: превышение предела обрывает чтение, а не копится в памяти."""
    if declared_type not in MEDIA_TYPES:
        raise DomainError(ErrorCode.UNSUPPORTED_FILE_TYPE, "Снимок - только WebP или PNG")
    if declared_size is not None and declared_size > MAX_SNAPSHOT_BYTES:
        raise _too_large()
    buffer = bytearray()
    async for chunk in chunks:
        buffer.extend(chunk)
        if len(buffer) > MAX_SNAPSHOT_BYTES:
            raise _too_large()
    if not buffer:
        raise DomainError(ErrorCode.EMPTY_FILE)
    data = bytes(buffer)
    actual = media_type_of(data)
    if actual is None:
        raise DomainError(ErrorCode.UNSUPPORTED_FILE_TYPE, "Снимок - только WebP или PNG")
    if actual != declared_type:
        raise DomainError(ErrorCode.MIME_MISMATCH, "Содержимое снимка не того формата")
    return BuildingSnapshot(data, actual)


async def write(
    storage: ObjectStorage, project: Project, snapshot: BuildingSnapshot, *, kr: bool = False
) -> None:
    try:
        await storage.put_bytes(
            building_snapshot_key(project.id, kr=kr),
            snapshot.data,
            content_type=snapshot.media_type,
            metadata={"project-id": str(project.id)},
        )
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error


async def read(storage: ObjectStorage, project: Project, *, kr: bool = False) -> BuildingSnapshot:
    buffer = bytearray()
    try:
        async for chunk in storage.iter_stream(building_snapshot_key(project.id, kr=kr)):
            buffer.extend(chunk)
    except ObjectNotFoundError as error:
        raise DomainError(ErrorCode.BUILDING_SNAPSHOT_NOT_FOUND) from error
    except StorageUnavailableError as error:
        raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from error
    data = bytes(buffer)
    media_type = media_type_of(data)
    if media_type is None:
        raise DomainError(ErrorCode.BUILDING_SNAPSHOT_NOT_FOUND)
    return BuildingSnapshot(data, media_type)
