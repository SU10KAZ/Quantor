"""Построение ключей объектов.

Имя файла в ключ не попадает: пользовательские имена содержат кириллицу, пробелы, точки и
скобки, а иногда и то, что нельзя класть в путь. Ключ строится из UUID, а имя хранится
метаданными объекта и колонкой в базе (ADR-0002).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Final

# Расширение оставляем в ключе: оно помогает при разборе бакета руками и не несёт риска.
_EXTENSION_RE: Final = re.compile(r"^[a-z0-9]{1,12}$")
_MAX_METADATA_FILENAME = 200


def extension_of(filename: str) -> str:
    """Безопасное расширение файла в нижнем регистре или пустая строка."""
    _, _, tail = filename.rpartition(".")
    candidate = tail.lower()
    return candidate if candidate and _EXTENSION_RE.match(candidate) else ""


def revision_key(revision_id: uuid.UUID, filename: str) -> str:
    """Ключ исходного файла ревизии."""
    extension = extension_of(filename)
    suffix = f".{extension}" if extension else ""
    return f"revisions/{revision_id}/source{suffix}"


def artifact_key(revision_id: uuid.UUID, artifact_id: uuid.UUID, filename: str) -> str:
    """Ключ артефакта распознавания внутри ревизии."""
    extension = extension_of(filename)
    suffix = f".{extension}" if extension else ""
    return f"revisions/{revision_id}/artifacts/{artifact_id}{suffix}"


def model_part_key(project_id: uuid.UUID, version_id: uuid.UUID, path: str) -> str:
    """Ключ части пакета модели (ADR-0053); путь уже проверен `model_package.part_path_ok`."""
    return f"models/{project_id}/{version_id}/{path}"


def model_ifc_key(project_id: uuid.UUID, job_id: uuid.UUID, attempt: int) -> str:
    """Ключ выгрузки модели «Здания» в IFC (ADR-0071): файл на попытку задания, прежние целы."""
    return f"models/{project_id}/ifc-export/{job_id}/attempt-{attempt}/model.ifc"


def model_ifc_report_key(project_id: uuid.UUID, job_id: uuid.UUID, attempt: int) -> str:
    """Отчёт относится к конкретной попытке выгрузки IFC."""
    return f"models/{project_id}/ifc-export/{job_id}/attempt-{attempt}/verification-report.html"


def cad_mask_ifc_key(project_id: uuid.UUID, job_id: uuid.UUID, attempt: int) -> str:
    """Ключ черновой выгрузки тома по маскам КР: отдельно от выгрузки принятой модели."""
    return f"models/{project_id}/ifc-masks/{job_id}/attempt-{attempt}/model-preliminary.ifc"


def cad_mask_ifc_report_key(project_id: uuid.UUID, job_id: uuid.UUID, attempt: int) -> str:
    """Отчёт относится к конкретной попытке черновой выгрузки тома."""
    return f"models/{project_id}/ifc-masks/{job_id}/attempt-{attempt}/verification-report.html"


def building_snapshot_key(project_id: uuid.UUID, *, kr: bool = False) -> str:
    """Вкладки до перехода на единое здание не могут перезаписать снимок КР."""
    if kr:
        return f"models/{project_id}/building-snapshot-kr-v1"
    return f"models/{project_id}/building-snapshot"


def display_filename(filename: str) -> str:
    """Имя для показа и для заголовка скачивания.

    Убирает управляющие символы и разделители пути, но сохраняет кириллицу и пробелы:
    пользователь должен получить файл под тем же именем, под которым его загрузил.
    """
    normalized = unicodedata.normalize("NFC", filename).strip()
    normalized = normalized.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    cleaned = "".join(ch for ch in normalized if unicodedata.category(ch)[0] != "C")
    cleaned = cleaned.strip(" .")
    return cleaned[:_MAX_METADATA_FILENAME] or "file"
